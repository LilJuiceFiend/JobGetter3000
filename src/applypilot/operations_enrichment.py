"""Bounded public-API enrichment for recognized direct employer postings.

The daily runner does not invoke the legacy arbitrary-site browser scraper.
Unknown routes remain in the local review inventory.
"""
import time
import httpx

from applypilot.apply.safe_routes import route_for,current_posting
from applypilot.jobgetter_policy import load_policy, assess
from applypilot.jobgetter_triage import ACTIVE_SQL
from applypilot.operations_budget import stamp
from applypilot.materials import posting_hash


def recovery_route(job):
    """Exact public API route or exact Dice listing GUID; never arbitrary URLs."""
    from applypilot.discovery.dice_details import guid_for
    route=route_for(job.get("application_url") or job["url"])
    original=route_for(job["url"])
    if original and route and original.key!=route.key:
        return None, "conflicting_direct_route"
    if route:
        return route.provider, None
    if guid_for(job):
        return "dice", None
    return None, "unsupported_or_conflicting_direct_route"


def route_reason(conn, job, cfg, now=None):
    """Read-only supported retrieval preflight; checked again at execution."""
    now=time.time() if now is None else now
    provider, reason=recovery_route(job)
    if reason:
        return reason
    opts=cfg.get("jobgetter",{})
    if provider=="dice":
        from applypilot.discovery.board_adapters import available_boards
        if provider not in available_boards(cfg) or provider in set(opts.get("disabled_ats") or []):
            return "provider_disabled"
    elif opts.get("direct_feeds",True) is False or provider in set(opts.get("disabled_ats") or []):
        return "provider_disabled"
    def exists(table):
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
    if exists("discovery_provider_pause"):
        pause=conn.execute("SELECT until FROM discovery_provider_pause WHERE provider=?",(provider,)).fetchone()
        if pause and pause[0]>now:
            return "provider_paused"
    if provider=="dice" and exists("jobgetter_dice_detail_requests"):
        from applypilot.discovery.dice_details import state
        # A failed request requires explicit individual retry; bootstrap must
        # never silently reset it, even on a later repair run.
        if state(conn,job) in ("failed","fetched","superseded"):
            return "dice_detail_requires_explicit_retry"
    if exists("jobgetter_enrichment_retry"):
        retry=conn.execute("SELECT next_due FROM jobgetter_enrichment_retry WHERE job_url=? AND posting_sha256=?",
                           (job["url"],posting_hash(job))).fetchone()
        if retry and retry[0]>now:
            return "enrichment_retry_deferred"
    return None


def enrich(conn,limit,client=None,sleep=time.sleep,stop_requested=lambda:False,progress=lambda:None, *, job_urls=None, cfg=None):
    from applypilot.discovery.registry import initialize
    initialize(conn)
    from applypilot.config import load_search_config
    cfg=(load_search_config() or {}) if cfg is None else cfg
    opts=cfg.get("jobgetter",{})
    cfg_policy=load_policy()
    from applypilot.discovery.quality import signals, datetime_key
    from applypilot.discovery.quality import rank_pending
    conn.execute('''CREATE TABLE IF NOT EXISTS jobgetter_enrichment_retry (
        job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL, failures INTEGER NOT NULL,
        next_due REAL NOT NULL, reason TEXT NOT NULL)''')
    conn.commit()
    stats={"attempted":0,"enriched":0,"errors":0,"manual_only":0,"dice_attempted":0,"dice_enriched":0,"retry_deferred":0,"provider_disabled":0,"provider_paused":0}
    from applypilot.discovery.board_adapters import available_boards
    from applypilot.discovery import dice_details
    if job_urls is None and "dice" in available_boards(cfg) and limit>0 and not stop_requested():
        result=dice_details.process(conn,limit,stop_requested=stop_requested,progress=progress,sleep=sleep)
        for key,value in result.items():
            stats[key]+=value
        stats["dice_attempted"]=result["attempted"]
        stats["dice_enriched"]=result["enriched"]
    # Read remaining incomplete jobs after selected Dice detail retrieval.
    rows=conn.execute("""SELECT * FROM jobs WHERE COALESCE(full_description,'')=''
        AND fit_score IS NULL AND fit_basis_points IS NULL AND applied_at IS NULL AND apply_status IS NULL AND tailored_resume_path IS NULL
        AND """+ACTIVE_SQL+""" ORDER BY discovered_at DESC,url""").fetchall()
    if job_urls is not None:
        rows=[row for row in rows if row["url"] in job_urls]
    blocked=set(opts.get("disabled_ats") or [])
    if opts.get("direct_feeds",True) is False:
        blocked.update(("greenhouse","lever","lever_eu"))
    auto_dice=0
    own=client is None
    client=client or httpx.Client(timeout=15,follow_redirects=False,trust_env=False)
    try:
        from applypilot.preferences import load as load_feedback
        from applypilot.adaptive_feedback import not_dismissed
        ranked=rank_pending(not_dismissed([dict(r) for r in rows],conn),cfg,cfg_policy,load_feedback(conn))
        # No historical sweep: auto-recover only new unscored exact Dice URLs
        # with configured technical evidence; the existing enrichment budget pays.
        from applypilot import investigation as inv, duplicates
        suppressed=duplicates.automatic_groups(conn) if job_urls is None and "dice" in available_boards(cfg) else {}
        for row in ranked:
            if stop_requested():
                break
            job=dict(row)
            if job_urls is not None and job["url"] not in job_urls:
                continue
            if stats["attempted"]>=limit:
                break
            provider, _ = recovery_route(job)
            automatic = (job_urls is None and provider=="dice" and "dice" in available_boards(cfg) and auto_dice<3
                         and 0<=time.time()-datetime_key(job.get("discovered_at"))<86400
                         and assess(job,cfg_policy)["state"]!="reject"
                         and any(signals(job,cfg,cfg_policy)[k] for k in ("title_hits","description_hits")))
            if automatic:
                # Never overwrite an existing request (including failed/superseded).
                dice_details.initialize(conn)
                automatic=not conn.execute("SELECT 1 FROM jobgetter_dice_detail_requests WHERE job_url=?",(job["url"],)).fetchone()
            if job_urls is not None or automatic:
                # Recheck selection protections before any provider traffic.
                from applypilot import investigation as inv, duplicates
                if (inv.active_reason(conn,job,suppressed if automatic else duplicates.automatic_groups(conn))
                    or job.get("cover_letter_path")
                    or conn.execute("SELECT 1 FROM jobgetter_materials WHERE job_url=?",(job["url"],)).fetchone()
                    or conn.execute("SELECT 1 FROM jobgetter_review_decisions WHERE job_url=?",(job["url"],)).fetchone()):
                    continue
                reason=route_reason(conn,job,cfg)
                if reason:
                    counter={"provider_disabled":"provider_disabled","provider_paused":"provider_paused",
                             "enrichment_retry_deferred":"retry_deferred",
                             "dice_detail_requires_explicit_retry":"retry_deferred"}.get(reason,"manual_only")
                    stats[counter]+=1
                    continue
                if provider=="dice":
                    # The confirmed bounded repair operation selects this
                    # exact posting, never consumes unrelated queued requests.
                    dice_details.initialize(conn)
                    if not dice_details.eligible(conn,job):
                        continue
                    dice_details.request(conn,job["url"],posting_hash(job))
                    if automatic:
                        auto_dice+=1
                    result=dice_details.process(conn,1,stop_requested=stop_requested,progress=progress,
                                                sleep=sleep,job_urls={job["url"]})
                    for key,value in result.items():
                        stats[key]+=value
                    stats["dice_attempted"]+=result["attempted"]
                    stats["dice_enriched"]+=result["enriched"]
                    continue
            route=route_for(job.get("application_url") or job["url"])
            original=route_for(job["url"])
            if not route or (original and original.key!=route.key):
                stats["manual_only"]+=1
                continue
            pause=conn.execute("SELECT until FROM discovery_provider_pause WHERE provider=?",(route.provider,)).fetchone()
            if pause and pause[0]>time.time():
                stats["provider_paused"]+=1
                continue
            if route.provider in blocked:
                stats["provider_disabled"]+=1
                continue
            digest=posting_hash(job)
            retry=conn.execute("SELECT failures,next_due FROM jobgetter_enrichment_retry WHERE job_url=? AND posting_sha256=?",(job["url"],digest)).fetchone()
            if retry and retry["next_due"]>time.time():
                stats["retry_deferred"]+=1
                continue
            failures=(retry["failures"] if retry else 0)+1
            def defer(reason,seconds):
                conn.execute("""INSERT INTO jobgetter_enrichment_retry VALUES(?,?,?,?,?) ON CONFLICT(job_url) DO UPDATE SET
                    posting_sha256=excluded.posting_sha256,failures=excluded.failures,next_due=excluded.next_due,reason=excluded.reason""",
                    (job["url"],digest,failures,time.time()+seconds,reason))
                conn.commit()
            # These are the same public GET interfaces as default ATS discovery.
            stats["attempted"]+=1
            try:
                live,_,_=current_posting(client,route,job,cfg_policy)
                conn.execute("BEGIN IMMEDIATE")
                current=conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone()
                if not current or posting_hash(dict(current))!=digest:
                    conn.rollback()
                    continue
                if job_urls is not None and (inv.active_reason(conn,dict(current),duplicates.automatic_groups(conn))
                    or current["cover_letter_path"]
                    or conn.execute("SELECT 1 FROM jobgetter_materials WHERE job_url=?",(job["url"],)).fetchone()
                    or conn.execute("SELECT 1 FROM jobgetter_review_decisions WHERE job_url=?",(job["url"],)).fetchone()):
                    conn.rollback()
                    continue
                cur=conn.execute("""UPDATE jobs SET full_description=?,description=?,location=?,salary=?,
                    application_url=?,detail_scraped_at=?,detail_error=NULL
                    WHERE url=? AND COALESCE(full_description,'')='' AND fit_score IS NULL AND fit_basis_points IS NULL
                    AND applied_at IS NULL AND apply_status IS NULL AND tailored_resume_path IS NULL""",
                    (live["full_description"],live["full_description"][:500],live["location"],live["salary"],
                     live.get("application_url") or live["url"],stamp(),job["url"]))
                if cur.rowcount:
                    conn.execute("DELETE FROM jobgetter_enrichment_retry WHERE job_url=?",(job["url"],))
                conn.commit()
                stats["enriched"]+=cur.rowcount
            except httpx.HTTPStatusError as exc:
                conn.rollback()
                stats["errors"]+=1
                status=exc.response.status_code
                defer("HTTP "+str(status),86400 if status in (401,403,404,410,429) else min(86400,900*2**min(failures-1,7)))
                if status in (401,403,429):
                    blocked.add(route.provider)
                    conn.execute("""INSERT INTO discovery_provider_pause VALUES (?,?) ON CONFLICT(provider)
                        DO UPDATE SET until=MAX(until,excluded.until)""",(route.provider,time.time()+86400))
                    conn.commit()
            except Exception as exc:
                conn.rollback()
                stats["errors"]+=1
                defer(type(exc).__name__,min(86400,900*2**min(failures-1,7)))
            progress()
            if not stop_requested():
                sleep(1)
    finally:
        if own:
            client.close()
    return stats
