"""Bounded public-API enrichment for recognized direct employer postings.

The daily runner does not invoke the legacy arbitrary-site browser scraper.
Unknown routes remain in the local review inventory.
"""
import time
import httpx

from applypilot.apply.safe_routes import route_for,current_posting
from applypilot.jobgetter_policy import load_policy
from applypilot.jobgetter_triage import ACTIVE_SQL
from applypilot.operations_budget import stamp


def enrich(conn,limit,client=None,sleep=time.sleep,stop_requested=lambda:False,progress=lambda:None):
    from applypilot.discovery.registry import initialize
    initialize(conn)
    from applypilot.config import load_search_config
    opts=load_search_config().get("jobgetter",{})
    cfg_policy=load_policy()
    rows=conn.execute("""SELECT * FROM jobs WHERE COALESCE(full_description,'')=''
        AND fit_score IS NULL AND applied_at IS NULL AND apply_status IS NULL AND tailored_resume_path IS NULL
        AND """+ACTIVE_SQL+""" ORDER BY discovered_at DESC,url""").fetchall()
    own=client is None
    client=client or httpx.Client(timeout=15,follow_redirects=False,trust_env=False)
    stats={"attempted":0,"enriched":0,"errors":0,"manual_only":0}
    blocked=set(opts.get("disabled_ats") or [])
    if opts.get("direct_feeds",True) is False:
        blocked.update(("greenhouse","lever","lever_eu"))
    try:
        for row in rows:
            if stop_requested():
                break
            job=dict(row)
            route=route_for(job.get("application_url") or job["url"])
            original=route_for(job["url"])
            if not route or (original and original.key!=route.key):
                stats["manual_only"]+=1
                continue
            if stats["attempted"]>=limit:
                break
            pause=conn.execute("SELECT until FROM discovery_provider_pause WHERE provider=?",(route.provider,)).fetchone()
            if route.provider in blocked or (pause and pause[0]>time.time()):
                continue
            # These are the same public GET interfaces as default ATS discovery.
            stats["attempted"]+=1
            try:
                live,_,_=current_posting(client,route,job,cfg_policy)
                cur=conn.execute("""UPDATE jobs SET full_description=?,description=?,location=?,salary=?,
                    application_url=?,detail_scraped_at=?,detail_error=NULL
                    WHERE url=? AND COALESCE(full_description,'')='' AND fit_score IS NULL
                    AND applied_at IS NULL AND apply_status IS NULL AND tailored_resume_path IS NULL""",
                    (live["full_description"],live["full_description"][:500],live["location"],live["salary"],
                     live.get("application_url") or live["url"],stamp(),job["url"]))
                conn.commit()
                stats["enriched"]+=cur.rowcount
            except httpx.HTTPStatusError as exc:
                conn.rollback()
                stats["errors"]+=1
                if exc.response.status_code in (401,403,429):
                    blocked.add(route.provider)
                    conn.execute("""INSERT INTO discovery_provider_pause VALUES (?,?) ON CONFLICT(provider)
                        DO UPDATE SET until=MAX(until,excluded.until)""",(route.provider,time.time()+86400))
                    conn.commit()
            except Exception:
                conn.rollback()
                stats["errors"]+=1
            progress()
            if not stop_requested():
                sleep(1)
    finally:
        if own:
            client.close()
    return stats
