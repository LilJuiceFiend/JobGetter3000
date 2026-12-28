"""Bounded, independent verification on already-permitted exact ATS GET routes.

Unknown sources require candidate verification. Absence from a search or a
404, timeout, rate limit, challenge, or changed title is not confirmed closure.
"""
from datetime import datetime, timezone, timedelta
import time
import httpx
from applypilot.apply.safe_routes import route_for, current_posting
from applypilot import lifecycle, availability
from applypilot.materials import posting_hash


def route(job,cfg):
    routes=[r for k in ("application_url","url") if (r:=route_for(job.get(k)))]
    opts=cfg.get("jobgetter",{})
    if not routes or len({r.key for r in routes})!=1 or opts.get("direct_feeds",True) is False:
        return None
    return routes[0] if routes[0].provider not in (opts.get("disabled_ats") or []) else None


def request(conn,job,cfg):
    if availability.closed(conn,job):
        raise ValueError("Reopen a confirmed-closed posting manually after checking it")
    if not route(job,cfg):
        return "manual_verification_required"
    conn.execute("UPDATE jobs SET verification_requested_at=? WHERE url=?",
                 (datetime.now(timezone.utc).isoformat(),job["url"]))
    return "verification_queued"


def process(conn,cfg,limit,stop_requested=lambda:False,progress=lambda:None,
            client=None,sleep=time.sleep,now=None):
    from applypilot.discovery import registry
    from applypilot.jobgetter_policy import load_policy
    registry.initialize(conn)
    availability.initialize(conn)
    conn.commit()
    opts=lifecycle.settings(cfg)
    now=now or datetime.now(timezone.utc)
    stamp=now.isoformat()
    stats={"actual":0,"active":0,"closed":0,"unverified":0,"unreachable":0,"errors":0}
    lifecycle.sweep(conn,cfg,now)
    rows=conn.execute("""SELECT * FROM jobs WHERE applied_at IS NULL AND COALESCE(apply_status,'') IN ('','failed')
        AND COALESCE(jobgetter_state,'') NOT IN ('reject','duplicate','closed')
        AND (archive_reason IS NULL OR archive_reason='age_unverified' OR verification_requested_at IS NOT NULL)
        ORDER BY verification_requested_at IS NULL, verification_requested_at, archived_at IS NOT NULL, last_checked_at, url""").fetchall()
    own=client is None
    client=client or httpx.Client(timeout=15,follow_redirects=False,trust_env=False)
    providers=set()
    try:
        for row in rows:
            if stats["actual"]>=limit or stop_requested():
                break
            job=dict(row)
            target=route(job,cfg)
            if not target or availability.closed(conn,job):
                continue
            fresh=lifecycle.freshness(job,now=now,opts=opts)
            requested=bool(job.get("verification_requested_at"))
            if not requested and (fresh["age_hours"] is None or fresh["age_hours"]<24*opts["fresh_days"]):
                continue
            checked=lifecycle.parse(job.get("last_checked_at"))
            archived=lifecycle.parse(job.get("archived_at"))
            # Stop polling old archives indefinitely. Rediscovery or an explicit
            # request can always re-open the verification path.
            if not requested and archived and now-archived>timedelta(days=7):
                continue
            interval=1 if requested or job.get("availability_status")!="active" else max(1,min(opts["old_verified_days"],opts["verified_days"])-1)
            # User requests never override rate limits or the one-day retry window.
            if checked and checked>now-timedelta(days=interval):
                continue
            pause=conn.execute("SELECT until FROM discovery_provider_pause WHERE provider=?",(target.provider,)).fetchone()
            if target.provider in providers or (pause and pause[0]>now.timestamp()):
                continue
            # One bounded GET per provider per batch, plus persistent per-listing cooldown.
            providers.add(target.provider)
            digest=posting_hash(job)
            conn.execute("UPDATE jobs SET last_checked_at=? WHERE url=?",(stamp,job["url"]))
            conn.commit()
            stats["actual"]+=1
            status="unverified"
            try:
                live,_,_=current_posting(client,target,job,load_policy())
                status="active"
            except httpx.HTTPStatusError as exc:
                code=exc.response.status_code
                # 410 explicitly states the exact public resource is gone; 404 is ambiguous.
                status="closed" if code==410 else "unreachable"
                if code in (401,403,429):
                    retry=exc.response.headers.get("Retry-After","")
                    try:
                        seconds=max(3600,int(retry))
                    except ValueError:
                        from email.utils import parsedate_to_datetime
                        try:
                            seconds=max(3600,(parsedate_to_datetime(retry)-now).total_seconds())
                        except (ValueError,TypeError,OverflowError):
                            seconds=86400
                    conn.execute("""INSERT INTO discovery_provider_pause VALUES (?,?) ON CONFLICT(provider)
                        DO UPDATE SET until=MAX(until,excluded.until)""",(target.provider,now.timestamp()+max(seconds,86400 if code!=429 else 3600)))
            except httpx.HTTPError:
                status="unreachable"
            except (ValueError,KeyError,TypeError,StopIteration):
                status="unverified"
            conn.commit()
            current=conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone()
            if current and posting_hash(dict(current))==digest and current["last_checked_at"]==stamp and not availability.closed(conn,dict(current)):
                # Don't undo an expiration performed while the request was in flight.
                if current["archive_reason"]=="manual" and current["verification_requested_at"] is None:
                    continue
                if status=="active":
                    lifecycle.observe(conn,job["url"],live.get("posted_at"),verified=True,now=now)
                elif status=="closed":
                    availability.set_closed(conn,job["url"],digest,evidence="Exact employer posting API returned HTTP 410 (gone)")
                else:
                    conn.execute("UPDATE jobs SET availability_status=?,verification_requested_at=NULL WHERE url=?",(status,job["url"]))
                conn.commit()
                stats[status]+=1
            progress()
            if not stop_requested():
                sleep(1)
    finally:
        if own:
            client.close()
    stats["archived"]=lifecycle.sweep(conn,cfg,now)
    return stats
