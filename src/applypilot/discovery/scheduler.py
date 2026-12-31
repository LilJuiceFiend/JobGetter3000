"""Budgeted source scheduler and truthful coverage reports.

Single local process recommended. Source claims and cooldowns persist, but this
is not a daemon, distributed scheduler, or automatic application runner.
"""
from __future__ import annotations
import json
from email.utils import parsedate_to_datetime
import logging
import time
from pathlib import Path

import httpx

from applypilot.discovery import registry
from applypilot.discovery.board_adapters import available_boards, fetch_board, JOBSPY, query_slice
from applypilot.discovery.employer_adapters import fetch_employer
from applypilot.discovery.public_ats import store_feed
from applypilot.jobgetter_policy import identity_keys, load_policy

log = logging.getLogger(__name__)


def discover(cfg, conn, client=None, sleep=time.sleep, clock=time.time,stop_requested=lambda:False,progress=lambda:None):
    opts = cfg.get("jobgetter", {})
    registry.seed(conn, cfg)
    registry.shorten_success_cooldowns(conn)
    from applypilot.discovery.expansion import authorized
    approved = opts.get("approved_ats", [])
    disabled = set(opts.get("disabled_ats") or [])
    if opts.get("workday", True) is False:
        disabled.add("workday")
    board_names = available_boards(cfg)
    max_employers = max(0, min(200, int(opts.get("max_employers_per_run", 60))))
    max_seconds = max(10, min(1800, int(opts.get("discovery_budget_seconds", 300))))
    started = clock()
    cursor = conn.execute("INSERT INTO discovery_runs(started) VALUES (?)", (started,))
    run_id = cursor.lastrowid
    conn.commit()
    report = {"run_id": run_id, "attempted": 0, "succeeded": 0, "errors": 0,
              "skipped": 0, "new": 0, "existing": 0, "filtered": 0,
              "employer_attempts": 0, "board_attempts": 0, "sources": []}
    own = client is None
    client = client or httpx.Client(timeout=20, trust_env=False, follow_redirects=False,
                                    headers={"Accept": "application/json", "User-Agent": "JobGetter3000/0.3 (personal job discovery)"})
    policy = load_policy()
    from applypilot.adaptive_feedback import snapshot,query_plan
    feedback=snapshot(conn)
    from applypilot.discovery.quality import targeted_queries
    search_cfg=targeted_queries(cfg)
    broad = registry.due(conn, len(board_names), now=started, board_names=board_names)
    employers = registry.due(conn, max_employers, approved, started, disabled=disabled, authorized=authorized(cfg)) if opts.get("direct_feeds", True) else []
    # Use exactly the same authority filters for due and waiting sources.
    all_sources = registry.due(conn, len(board_names), now=started, board_names=board_names, include_waiting=True)
    if opts.get("direct_feeds", True) and max_employers:
        all_sources += registry.due(conn, 1000000, approved, started, disabled=disabled,
                                    authorized=authorized(cfg), include_waiting=True)
    def schedule(now):
        from math import ceil
        waits = [max(r["next_due"], r["pause_until"]) for r in all_sources]
        return {"enabled_sources":len(all_sources),
                "due_sources":sum(t<=now for t in waits),
                "provider_paused":sum(r["pause_until"]>now for r in all_sources),
                "cooldown_sources":sum(r["pause_until"]<=now<r["next_due"] for r in all_sources),
                "next_due_seconds":max(0,ceil(min(waits)-now)) if waits else 0}
    report["source_schedule"] = schedule(started)
    # Alternate broad boards with employers. Every source has independent
    # persistence and a request cap; no repeated retry loops.
    tasks = []
    for i in range(max(len(broad), len(employers))):
        if i < len(broad):
            tasks.append((True, broad[i]))
        if i < len(employers):
            tasks.append((False, employers[i]))
    try:
        for is_board, source in tasks:
            if stop_requested() or clock() - started >= max_seconds:
                report["skipped"] += len(tasks) - report["attempted"] - report["skipped"]
                break
            provider, token = source["provider"], source["token"]
            if not registry.claim(conn, provider, token, clock()):
                report["skipped"] += 1
                continue
            report["attempted"] += 1
            report["board_attempts" if is_board else "employer_attempts"] += 1
            stats = {"new": 0, "existing": 0, "filtered": 0}
            status = "ok"
            retry_after = 0
            try:
                board_cfg,board_attempt=query_plan(search_cfg,feedback,source["attempts"]+1) if is_board else (cfg,source["attempts"]+1)
                if is_board and provider in JOBSPY:
                    from applypilot.discovery.jobspy import run_discovery
                    subset = dict(board_cfg)
                    subset["boards"] = [provider]
                    terms = query_slice(board_cfg, board_attempt, 2)
                    subset["queries"] = [{"query": q, "tier": 1} for q in terms]
                    subset["jobgetter"] = dict(opts, max_board_queries=6)
                    result = run_discovery(subset)
                    stats.update({key: result.get(key, 0) for key in stats})
                    if not result.get("queries"):
                        status = "no_queries"
                    elif result.get("errors"):
                        status = "partial"
                    if result.get("blocked"):
                        status = "blocked"
                else:
                    if is_board:
                        jobs = fetch_board(client, provider, board_cfg, board_attempt)
                    else:
                        # Only these observed identities are used for detail-fetch dedup.
                        existing = set()
                        for row in conn.execute("""SELECT url,application_url FROM jobs
                            WHERE COALESCE(full_description,'')!='' OR applied_at IS NOT NULL
                               OR apply_status IS NOT NULL OR tailored_resume_path IS NOT NULL"""):
                            existing.update(identity_keys(dict(row)))
                        jobs = fetch_employer(client, provider, token, cfg, source["attempts"]+1,
                                              policy, existing, sleep)
                    stats = store_feed(conn, jobs, policy, verify_employer=not is_board)
                    for job in jobs:
                        for url in (job.get("url"), job.get("application_url")):
                            registry.register_url(conn, url, "observed source posting")
                    conn.commit()
            except httpx.HTTPStatusError as exc:
                conn.rollback()
                code = exc.response.status_code
                status = "rate_limited" if code == 429 else "blocked" if code in (401,403) else "http_" + str(code)
                raw = exc.response.headers.get("Retry-After")
                if raw:
                    try:
                        retry_after = max(0, int(raw))
                    except ValueError:
                        try:
                            retry_after = max(0, parsedate_to_datetime(raw).timestamp() - clock())
                        except (ValueError, TypeError, OverflowError):
                            pass
            except Exception as exc:
                conn.rollback()
                # Never persist exception text: authenticated request URLs may contain keys.
                status = "error_" + type(exc).__name__
            registry.finish(conn, provider, token, status, new=stats["new"],
                            seen=sum(stats.values()), now=clock(), retry_after=retry_after)
            for key, count in stats.items():
                report[key] += count
            report["succeeded" if status == "ok" else "errors"] += 1
            report["sources"].append({"provider": provider, "token": token,
                                      "status": status, **stats})
            log.info("Discovery %s:%s %s (new=%d)", provider, token, status, stats["new"])
            progress()
            if not stop_requested():
                sleep(1.1)
    finally:
        if own:
            client.close()
        report["elapsed_seconds"] = round(clock() - started, 2)
        report["registered_employers"] = conn.execute(
            "SELECT COUNT(*) FROM discovery_sources WHERE provider NOT IN (" +
            ",".join("?" for _ in registry.CATALOG) + ")", tuple(registry.CATALOG)
        ).fetchone()[0]
        if not report["attempted"]:
            info=report["source_schedule"]
            report["no_work_reason"] = ("stopped_before_work" if stop_requested() else
                "discovery_time_budget" if clock()-started>=max_seconds else
                "no_enabled_sources" if not info["enabled_sources"] else
                "source_claim_lost" if tasks else
                "providers_paused" if info["provider_paused"]==info["enabled_sources"] else
                "sources_in_cooldown")
        report["eligible_boards"] = sorted(board_names)
        conn.execute("UPDATE discovery_runs SET ended=?,report=? WHERE id=?",
                     (clock(), json.dumps(report), run_id))
        conn.commit()
    log.info("Discovery run: %d attempted, %d successful, %d new, %d source errors",
             report["attempted"], report["succeeded"], report["new"], report["errors"])
    return report


def import_listings(conn, path, provider, policy=None):
    """Import user-supplied job facts without retrieving sites or inventing data."""
    if provider not in registry.CATALOG:
        raise ValueError("Choose a known source name")
    rows = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError("Expected JSON array of at most 10000 job records")
    jobs = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("url") or not row.get("title"):
            raise ValueError("Every row needs url and title")
        fields = ("url", "title", "location", "salary", "full_description", "application_url", "company", "posted_at")
        if any(row.get(k) is not None and not isinstance(row[k], str) for k in fields):
            raise ValueError("Job fields must be strings")
        jobs.append({**{k: row.get(k) for k in fields}, "site": provider, "listing_only": True})
    result = store_feed(conn, jobs, policy or load_policy())
    for row in jobs:
        registry.register_url(conn, row.get("url"), "user-imported listing")
        registry.register_url(conn, row.get("application_url"), "user-imported listing")
    conn.commit()
    return result
