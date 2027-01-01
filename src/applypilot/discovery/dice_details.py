"""Dice detail requests only for individually selected postings.

Search summaries are never upgraded to full descriptions by guessing.
Existing Dice listing URLs carry the GUID; never use Dice's internal id.
"""
import asyncio
import json
import logging
import re
import time
from urllib.parse import urlsplit
from applypilot.materials import posting_hash
from applypilot.discovery.public_ats import plain

GUID=re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
ENDPOINT="https://mcp.dice.com/mcp"
log=logging.getLogger(__name__)

def guid_for(job):
    if job.get("site")!="dice":
        return None
    try:
        p=urlsplit(job.get("url") or "")
        match=re.fullmatch(r"/job-detail/("+GUID.pattern+r")/?",p.path)
        if p.scheme=="https" and p.hostname in ("dice.com","www.dice.com") and not p.username and not p.password and p.port in (None,443) and match:
            return match.group(1).lower()
    except ValueError:
        pass
    return None

def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_dice_detail_requests (
        job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL, guid TEXT NOT NULL,
        status TEXT NOT NULL, requested_at REAL NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_dice_detail_events (
        job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL, message TEXT NOT NULL)""")

def state(conn,job):
    row=conn.execute("SELECT status,posting_sha256 FROM jobgetter_dice_detail_requests WHERE job_url=?",(job["url"],)).fetchone()
    return row[0] if row and row[1]==posting_hash(job) else None

def eligible(conn,job):
    from applypilot import availability
    from applypilot.apply import ledger
    from applypilot.operations_budget import day
    if not guid_for(job) or job.get("full_description") or job.get("fit_score") is not None or job.get("fit_basis_points") is not None or job.get("applied_at") or job.get("apply_status") is not None or job.get("tailored_resume_path") or job.get("archived_at") or job.get("jobgetter_state") in ("reject","duplicate","protected","closed"):
        return False
    if availability.inactive(conn,job) or ledger.find_conflict(conn,job):
        return False
    from applypilot import duplicates
    return not duplicates.blocked(conn,job)

def request(conn,url,expected):
    from applypilot.apply import workflow
    from applypilot import operations_review
    workflow.setup(conn)
    operations_review.initialize(conn)
    initialize(conn)
    job=workflow.job_for(conn,url)
    if expected!=posting_hash(job) or not eligible(conn,job):
        raise ValueError("Choose a current incomplete Dice posting")
    conn.execute("""INSERT INTO jobgetter_dice_detail_requests VALUES(?,?,?,?,?)
        ON CONFLICT(job_url) DO UPDATE SET posting_sha256=excluded.posting_sha256,guid=excluded.guid,
        status='queued',requested_at=excluded.requested_at
        WHERE jobgetter_dice_detail_requests.status<>'queued' OR
              jobgetter_dice_detail_requests.posting_sha256<>excluded.posting_sha256""",
        (url,expected,guid_for(job),"queued",time.time()))
    conn.execute("DELETE FROM jobgetter_dice_detail_events WHERE job_url=?",(url,))
    conn.commit()

def pending(conn):
    rows=conn.execute("""SELECT j.*,r.posting_sha256 AS request_hash,r.guid AS request_guid
        FROM jobgetter_dice_detail_requests r JOIN jobs j ON j.url=r.job_url
        WHERE r.status='queued' ORDER BY r.requested_at""").fetchall()
    result=[]
    for row in rows:
        job=dict(row)
        digest=job.pop("request_hash")
        guid=job.pop("request_guid")
        if digest==posting_hash(job) and guid==guid_for(job) and eligible(conn,job):
            result.append(job)
    return result

class DetailError(RuntimeError):
    def __init__(self,restricted=False):
        super().__init__("Dice detail request failed")
        self.restricted=restricted

def unpack_detail(result):
    if result.isError:
        # Do not log or store remote error bodies. Respect reported restrictions.
        message=" ".join(str(getattr(b,"text","")) for b in result.content).lower()
        raise DetailError(any(x in message for x in ("429","403","401","rate limit","forbidden","unauthorized","access denied")))
    payload=result.structuredContent
    if isinstance(payload,dict) and isinstance(payload.get("result"),dict):
        payload=payload["result"]
    if not isinstance(payload,dict) or "description" not in payload:
        for block in result.content:
            if getattr(block,"type",None)=="text":
                try:
                    parsed=json.loads(block.text)
                except ValueError:
                    continue
                if isinstance(parsed,dict) and isinstance(parsed.get("result"),dict):
                    parsed=parsed["result"]
                if isinstance(parsed,dict) and "description" in parsed:
                    payload=parsed
                    break
    if not isinstance(payload,dict) or not isinstance(payload.get("description"),str):
        raise DetailError()
    description=plain(payload["description"]).strip()
    if not 80<=len(description)<=60000:
        raise DetailError()
    return description

async def fetch_async(guid):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with asyncio.timeout(40):
        async with streamablehttp_client(ENDPOINT) as (read,write,_):
            async with ClientSession(read,write) as session:
                await session.initialize()
                return unpack_detail(await session.call_tool("get_job_details",{"job_id":guid}))

def fetch(guid):
    if not isinstance(guid,str) or not GUID.fullmatch(guid):
        raise ValueError("Invalid Dice GUID")
    return asyncio.run(fetch_async(guid))

def process(conn,limit,fetcher=None,stop_requested=lambda:False,progress=lambda:None,sleep=time.sleep,*,job_urls=None):
    """Process only selected jobs; each request consumes one enrichment attempt."""
    from applypilot.operations_budget import stamp
    from applypilot import operations_review
    from applypilot.apply import ledger
    from applypilot.discovery.registry import initialize as init_registry
    init_registry(conn)
    ledger.initialize(conn)
    operations_review.initialize(conn)
    initialize(conn)
    conn.commit()
    stats={"attempted":0,"enriched":0,"errors":0}
    fetcher=fetcher or fetch
    def protected(job):
        if job_urls is None:
            return False
        from applypilot import investigation as inv, duplicates
        return bool(inv.active_reason(conn,job,duplicates.automatic_groups(conn))
                    or job.get("cover_letter_path")
                    or conn.execute("SELECT 1 FROM jobgetter_materials WHERE job_url=?",(job["url"],)).fetchone()
                    or conn.execute("SELECT 1 FROM jobgetter_review_decisions WHERE job_url=?",(job["url"],)).fetchone())
    for job in pending(conn):
        if job_urls is not None and job["url"] not in job_urls:
            continue
        if stop_requested() or stats["attempted"]>=limit:
            break
        pause=conn.execute("SELECT until FROM discovery_provider_pause WHERE provider='dice'").fetchone()
        if pause and pause[0]>time.time():
            break
        current=conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone()
        if not current or posting_hash(dict(current))!=posting_hash(job) or not eligible(conn,dict(current)) or protected(dict(current)):
            continue
        stats["attempted"]+=1
        log.info("Dice detail: fetching %s",str(job.get("title") or "")[:120])
        try:
            description=fetcher(guid_for(job))
            if not isinstance(description,str) or not 80<=len(description.strip())<=60000:
                raise DetailError()
            conn.execute("BEGIN IMMEDIATE")
            current=conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone()
            if current and posting_hash(dict(current))==posting_hash(job) and eligible(conn,dict(current)) and not protected(dict(current)):
                conn.execute("""UPDATE jobs SET full_description=?,description=?,detail_scraped_at=?,detail_error=NULL
                    WHERE url=?""",(description.strip(),description.strip()[:500],stamp(),job["url"]))
                current=dict(conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone())
                digest=posting_hash(current)
                conn.execute("UPDATE jobgetter_dice_detail_requests SET status='fetched',posting_sha256=? WHERE job_url=?",(digest,job["url"]))
                conn.execute("""INSERT INTO jobgetter_rescore_requests VALUES(?,?,?) ON CONFLICT(job_url)
                    DO UPDATE SET posting_sha256=excluded.posting_sha256,requested_at=excluded.requested_at""",(job["url"],digest,stamp()))
                log.info("Dice detail: description saved; assessment queued")
                stats["enriched"]+=1
            else:
                conn.execute("UPDATE jobgetter_dice_detail_requests SET status='superseded' WHERE job_url=? AND posting_sha256=?",(job["url"],posting_hash(job)))
            conn.commit()
        except Exception as exc:
            conn.rollback()
            stats["errors"]+=1
            # A failed individual detail request does not imply a closed vacancy.
            # Retry only on another explicit selection; no unbounded retry loops.
            conn.execute("UPDATE jobgetter_dice_detail_requests SET status='failed' WHERE job_url=? AND posting_sha256=?",(job["url"],posting_hash(job)))
            restricted=getattr(exc,"restricted",False)
            # MCP transport may wrap HTTP status errors in exception groups.
            stack=[exc]
            while stack:
                e=stack.pop()
                stack.extend(getattr(e,"exceptions",()))
                response=getattr(e,"response",None)
                restricted=restricted or getattr(response,"status_code",None) in (401,403,429)
            reason="Provider access restricted or rate limited" if restricted else type(exc).__name__
            conn.execute("INSERT OR REPLACE INTO jobgetter_dice_detail_events VALUES(?,?,?)",(job["url"],posting_hash(job),reason))
            log.warning("Dice detail: request failed (%s)",reason)
            if restricted:
                conn.execute("""INSERT INTO discovery_provider_pause VALUES('dice',?) ON CONFLICT(provider)
                    DO UPDATE SET until=MAX(until,excluded.until)""",(time.time()+86400,))
            conn.commit()
        progress()
        if not stop_requested():
            sleep(1)
    return stats


def tracking(conn,min_score,enabled=True,enrichment_enabled=True,scoring_enabled=True,limit=100):
    """Keep explicitly selected jobs visible after the incomplete listing disappears."""
    from applypilot import availability
    from applypilot.operations_budget import day
    from applypilot.scoring import retry
    retry.initialize(conn)
    pause=conn.execute("SELECT until FROM discovery_provider_pause WHERE provider='dice'").fetchone()
    paused=bool(pause and pause[0]>time.time())
    result=[]
    rows=conn.execute("""SELECT j.*,r.status AS request_status,r.posting_sha256 AS request_hash,
        e.message AS request_error FROM jobgetter_dice_detail_requests r JOIN jobs j ON j.url=r.job_url
        LEFT JOIN jobgetter_dice_detail_events e ON e.job_url=r.job_url AND e.posting_sha256=r.posting_sha256
        ORDER BY r.requested_at DESC LIMIT ?""",(limit,)).fetchall()
    # Older releases deleted successful requests. Do not infer selection history.
    if len(rows)<limit:
        rows += conn.execute("""SELECT j.*,NULL AS request_status,NULL AS request_hash,NULL AS request_error
            FROM jobs j LEFT JOIN jobgetter_dice_detail_requests r ON r.job_url=j.url
            WHERE r.job_url IS NULL AND j.site='dice' AND COALESCE(j.full_description,'')<>''
            AND j.fit_score IS NULL AND j.applied_at IS NULL ORDER BY j.detail_scraped_at DESC LIMIT ?""",
            (limit-len(rows),)).fetchall()
    from applypilot import duplicates
    identity=duplicates.index(conn)
    for row in rows:
        job=dict(row)
        digest=posting_hash(job)
        status=job["request_status"]
        decision=identity.decision(job["url"])
        if job.get("applied_at") or (decision and decision[0]=="applied"):
            label="Applied"
        elif decision and decision[0]=="held":
            label="Application held"
        elif availability.closed(conn,job):
            label="Posting closed"
        elif job.get("archived_at"):
            label="Archived; revalidate from review archive"
        elif decision and decision[0]=="dismiss":
            label="Rejected"
        elif decision and decision[0]=="defer" and decision[1] and decision[1]>day():
            label="Deferred"
        elif identity.representative.get(job["url"])!=job["url"]:
            label="Linked duplicate; review retained listing"
        elif job.get("jobgetter_state") in ("reject","duplicate","protected"):
            label="Excluded: "+job["jobgetter_state"]
        elif job.get("full_description"):
            if job.get("fit_score") is not None:
                label="Scored; eligible for review" if job["fit_score"]>=min_score else "Scored below review threshold"
            elif not scoring_enabled:
                label="Description saved; scoring disabled"
            elif not retry.due(conn,[job]):
                label="Description saved; scoring retry cooldown"
            else:
                label="Description saved; awaiting scoring"
        elif digest!=job["request_hash"] or status=="superseded":
            label="Posting changed; select again"
        elif status=="failed":
            label="Retrieval failed: "+(job["request_error"] or "reason not recorded")
        elif not enabled:
            label="Queued; Dice disabled"
        elif not enrichment_enabled:
            label="Queued; enrichment disabled"
        elif paused:
            label="Queued; Dice provider cooldown"
        else:
            label="Queued; awaiting worker"
        result.append({k:job.get(k) for k in ("url","title","site","company","location","salary","fit_score")}|
            {"posting_hash":digest,"status":label,"has_description":bool(job.get("full_description")),"legacy":status is None,
             "can_retry":not paused and enabled and enrichment_enabled and status in ("failed","superseded","queued") and (status!="queued" or digest!=job["request_hash"]) and eligible(conn,job)})
    return result
