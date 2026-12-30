"""Explicit, bounded evidence maintenance. Never part of a read-only trial."""
import re
from datetime import UTC, datetime

from applypilot import autonomy, duplicates, lifecycle
from applypilot.apply import authority
from applypilot.materials import posting_hash
from applypilot.jobgetter_policy import assess, salary_band

MAX_REPAIR = 25
STALE = "Precise fit provenance missing or stale; reassess this posting"
PAY_HOLD = "Compensation undisclosed, ambiguous or unsupported"


def recent(job, *, discovery_fallback=False, now=None):
    now = now or datetime.now(UTC)
    dt = lifecycle.parse(job.get("posted_at"))
    if not dt and discovery_fallback:
        dt = lifecycle.parse(job.get("discovered_at"))
    return bool(dt and 0 <= (now - dt).total_seconds() < 7 * 86400)


def active(conn, job, suppressed):
    from applypilot.investigation import active_reason
    return active_reason(conn, job, suppressed) is None


def salary_candidate(job):
    """Extract only a single explicit, labelled USD base range/rate with units.
    The existing compensation parser must accept the entire posting afterwards.
    """
    if autonomy.compensation(job):
        return None
    desc = str(job.get("full_description") or "")
    matches = set()
    # Public HTML often puts a bold label and its value on adjacent lines.
    lines = re.sub(r"(?m)^([ \t]*(?:base salary|annual base salary|annual salary|salary range|salary|base pay|hourly rate|contract rate|pay range)[ \t]*:)[ \t]*\r?\n[ \t]*(?=(?:USD|\$))",r"\1 ",desc,flags=re.I)
    for line in lines.splitlines():
        m = re.fullmatch(r"\s*(base salary|annual base salary|annual salary|salary range|salary|base pay|hourly rate|contract rate|pay range)\s*:\s*(.+?)\s*\.?\s*", line, re.I)
        if not m:
            continue
        candidate = m[2].strip().rstrip(".")
        label = m[1].casefold()
        if not autonomy.PAY.fullmatch(candidate):
            if label in ("annual base salary","annual salary"):
                candidate += "/year"
            elif label == "hourly rate":
                candidate += "/hour"
        if autonomy.compensation({**job, "salary": candidate}):
            matches.add(candidate)
    if len(matches) != 1:
        return None
    candidate = matches.pop()
    old = str(job.get("salary") or "").strip()
    if old and old.casefold() not in ("unknown", "undisclosed", "not disclosed", "n/a", "none"):
        # Do not overwrite contradictory or unsupported structured compensation.
        if not re.match(r"^(?:USD|\$)", old, re.I) or not salary_band(old) or salary_band(old) != salary_band(candidate):
            return None
    return candidate


def compensation_evidence(job):
    if autonomy.compensation(job):
        return "structured_supported"
    if salary_candidate(job):
        return "extractable_labelled_rate"
    if not job.get("full_description"):
        return "description_missing"
    if re.search(r"\d",str(job.get("salary") or "")) or re.search(r"(?:\$|USD|CAD|EUR|GBP)\s*\d|\d[\d,.]*\s*(?:k\b|/hr\b|/hour\b|per hour\b|per year\b)", job["full_description"], re.I):
        return "present_or_ambiguous"
    return "no_explicit_pay_evidence_found"


def candidates(conn, cfg, policy, opts, context, *, stage, limit, diagnostics=None, legacy_only=False, paired_only=False):
    """Select runnable investigation work, not application-ready postings."""
    from applypilot import investigation as inv
    from applypilot.operations_enrichment import route_reason
    from applypilot.scoring import retry
    if stage not in ("enrichment","scoring") or ((legacy_only or paired_only) and stage!="scoring") or (legacy_only and paired_only):
        raise ValueError("Unknown repair stage")
    jobs = [dict(r) for r in conn.execute("SELECT * FROM jobs")]
    groups, suppressed, links = inv.identity_groups(conn, jobs)
    funnel = inv.Funnel(jobs, distinct=len(set(groups.values())),opts=opts,policy=policy,context=context)
    if legacy_only:
        limit=min(MAX_REPAIR,limit)
    ranked = []
    # Evaluate retry timing before applying the cap, including stale digest
    # handling from the normal scoring retry implementation.
    due = {j["url"] for j in retry.due(conn, jobs)} if stage=="scoring" else set()
    for job in jobs:
        reason = inv.active_reason(conn,job,suppressed,links)
        if reason:
            funnel.exclude(reason,job)
            continue
        funnel.mark_active(job)
        plausible, high, priority = inv.relevant(job,cfg,policy,funnel.now)
        if legacy_only or paired_only:
            from applypilot.scoring.calibration import technical_hint
            plausible, bonus = technical_hint(job,cfg)
            priority += bonus
        if plausible:
            funnel.relevant+=1
        if (job.get("tailored_resume_path") or job.get("cover_letter_path")
                or conn.execute("SELECT 1 FROM jobgetter_materials WHERE job_url=?", (job["url"],)).fetchone()):
            reason="prepared_materials"
        elif conn.execute("SELECT 1 FROM jobgetter_review_decisions WHERE job_url=?", (job["url"],)).fetchone():
            reason="existing_review_decision"
        elif assess(job,policy)["state"]=="reject":
            reason="deterministic_policy_reject"
        elif legacy_only and (inv.unscored(job) or autonomy.valid_provenance(job,policy,context) is not None):
            reason="not_stale_assessment"
        elif (legacy_only or paired_only) and inv.freshness(job,funnel.now) not in inv.RECENT:
            reason="legacy_not_recent"
        elif (legacy_only or paired_only) and not plausible:
            reason="legacy_no_technical_hint"
        elif not (legacy_only or paired_only) and not plausible and not inv.bootstrap(job):
            reason="historical_score_without_high_fit_hint"
        else:
            pay=autonomy.compensation(job)
            if pay and pay[1] < opts[{"salary":"minimum_remote_annual_salary","contract":"minimum_remote_contract_hourly","1099":"minimum_remote_1099_hourly"}[pay[0]]]:
                reason="known_compensation_below_floor"
            elif stage=="enrichment":
                if job.get("full_description"):
                    if not salary_candidate(job):
                        reason="no_supported_pay_repair"
                elif not inv.unscored(job) or job.get("apply_status") is not None:
                    reason="description_repair_requires_unscored_unprotected_record"
                else:
                    reason=route_reason(conn,job,cfg,funnel.now.timestamp())
            elif not job.get("full_description"):
                reason="description_required_for_scoring"
            elif len(job["full_description"])>10000:
                reason="description_exceeds_scoring_context"
            elif not paired_only and autonomy.valid_provenance(job,policy,context) is not None:
                reason="assessment_already_current"
            elif job["url"] not in due:
                reason="scoring_retry_deferred"
            # Unknown compensation/remote scope/legal/qualification facts
            # are deliberate application holds, NOT prerequisites for scoring.
        if reason:
            funnel.exclude(reason,job)
            continue
        freshness=inv.freshness(job,funnel.now)
        funnel.bootstrap_runnable+=int(inv.bootstrap(job))
        ranked.append((inv.rank({**job,"fit_score":None,"fit_basis_points":None} if (legacy_only or paired_only) else job,False if (legacy_only or paired_only) else high,priority,opts,funnel.now,hinted=plausible),job,freshness))
    selected=[]
    seen=set()
    # Do not fill a recent investigation batch with older postings. If
    # nothing recent is runnable, explicitly use a bounded active relevant fallback.
    recent_runnable=any(fresh in inv.RECENT for _,_,fresh in ranked)
    for _,job,fresh in sorted(ranked,key=lambda item:item[0]):
        group=groups[job["url"]]
        if recent_runnable and fresh not in inv.RECENT:
            funnel.exclude("older_active_fallback_not_needed",job)
        elif group in seen:
            funnel.exclude("same_exact_identity",job)
        elif len(selected)>=limit:
            funnel.exclude("bounded_stage_limit",job)
        else:
            selected.append(job)
            funnel.bootstrap_selected+=int(inv.bootstrap(job))
            seen.add(group)
    if diagnostics is not None:
        diagnostics.update(funnel.finish(selected))
        diagnostics["older_active_fallback_used"]=bool(selected and not recent_runnable)
    return selected


def repair_salary(conn, job, candidate):
    # The process lock serializes UI operations. Explicit transaction also
    # prevents replacing an externally changed posting with stale evidence.
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM jobs WHERE url=?", (job["url"],)).fetchone()
        if row is None:
            conn.rollback()
            return False
        current = dict(row)
        if authority.job_hash(current) != authority.job_hash(job) or not active(conn, current, duplicates.automatic_groups(conn)):
            conn.rollback()
            return False
        if (conn.execute("SELECT 1 FROM jobgetter_review_decisions WHERE job_url=?", (job["url"],)).fetchone()
                or conn.execute("SELECT 1 FROM jobgetter_materials WHERE job_url=?", (job["url"],)).fetchone()
                or current.get("tailored_resume_path") or current.get("cover_letter_path")
                or salary_candidate(current) != candidate):
            conn.rollback()
            return False
        # Retain the previous assessment/provenance until a valid replacement;
        # its posting digest no longer matches and autonomy therefore holds it.
        conn.execute("UPDATE jobs SET salary=? WHERE url=?", (candidate, job["url"]))
        conn.execute("INSERT INTO jobgetter_shadow_repairs(job_url,before_sha256,after_sha256,at,kind,before_salary,after_salary) VALUES(?,?,?,?,?,?,?)",
                     (job["url"], posting_hash(job), posting_hash({**current,"salary":candidate}), datetime.now(UTC).isoformat(), "labelled_pay",current.get("salary"),candidate))
        conn.commit()
        return True
    except BaseException:
        conn.rollback()
        raise


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_shadow_repairs (
        id INTEGER PRIMARY KEY, job_url TEXT NOT NULL, before_sha256 TEXT NOT NULL,
        after_sha256 TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL,
        before_salary TEXT, after_salary TEXT NOT NULL)""")
    conn.commit()


def run(cfg=None, *, limit=MAX_REPAIR, notify=print, stop_requested=lambda:False, progress=lambda:None, legacy_only=False):
    """Use the normal operation lock, task caps, retries and budget accounting.
    No discovery, materials, form access, or application stage is registered.
    """
    from applypilot import operations, operations_review
    from applypilot.config import load_search_config
    from applypilot.database import init_db
    from applypilot.jobgetter_policy import load_policy
    from applypilot.apply import workflow
    from applypilot.operations_enrichment import enrich
    from applypilot.scoring import scorer
    from applypilot.config import RESUME_PATH
    if type(limit) is not int or not 1 <= limit <= MAX_REPAIR:
        raise ValueError("Repair limit must be 1–25")
    cfg = load_search_config() if cfg is None else cfg
    opts, policy = autonomy.settings(cfg), load_policy()
    conn = init_db()
    def prepare():
        workflow.setup(conn)
        operations_review.initialize(conn)
        initialize(conn)
        return autonomy.current_context(conn)
    def enrichment(n):
        diagnostics={}
        selected = candidates(conn, cfg, policy, opts, prepare(), stage="enrichment", limit=n, diagnostics=diagnostics)
        stats = {"attempted":0, "enriched":0, "salary_repaired":0, "errors":0, "selected":len(selected), "manual_only":0, "retry_deferred":0, "provider_disabled":0, "provider_paused":0, "dice_attempted":0, "dice_enriched":0, "selection":diagnostics}
        for job in selected:
            if stop_requested():
                break
            candidate = salary_candidate(job)
            if candidate:
                stats["attempted"] += 1
                stats["salary_repaired"] += int(repair_salary(conn, job, candidate))
            elif not job.get("full_description"):
                r = enrich(conn, 1, stop_requested=stop_requested, progress=progress, job_urls={job["url"]}, cfg=cfg)
                for key in ("attempted","enriched","errors","manual_only","retry_deferred","provider_disabled","provider_paused","dice_attempted","dice_enriched"):
                    stats[key] += r[key]
                if r["enriched"]:
                    # Newly fetched full text can supply a labelled rate.
                    current = workflow.job_for(conn, job["url"])
                    if rate := salary_candidate(current):
                        stats["salary_repaired"] += int(repair_salary(conn,current,rate))
            progress()
        if not stats["attempted"]:
            stats["no_work_reason"]=("stopped_before_work" if stop_requested() else
                diagnostics["no_work_reason"] or "selected_items_no_longer_runnable")
        return stats
    def scoring(n):
        context = prepare()
        diagnostics={}
        selected = candidates(conn,cfg,policy,opts,context,stage="scoring",limit=n,diagnostics=diagnostics,legacy_only=legacy_only)
        conn.commit()
        if not RESUME_PATH.is_file():
            return {"actual":0,"errors":0,"resume_required":True,"selection":diagnostics,"no_work_reason":"resume_required"}
        if not selected:
            return {"actual":0,"errors":0,"scored":0,"selection":diagnostics,"no_work_reason":diagnostics["no_work_reason"]}
        r = scorer._run_batched(conn, RESUME_PATH.read_text(encoding="utf-8"), selected, stop_requested, progress, **({"protect_history":True} if legacy_only else {}))
        actual=r["scored"]+r["errors"]
        return {**r, "actual":actual,"selection":diagnostics,
                **({"no_work_reason":"stopped_before_work" if stop_requested() else "scorer_returned_no_work"} if not actual else {})}
    report,_ = operations.run(conn=conn,cfg=cfg,stages={"enrichment_jobs":enrichment,"scoring_jobs":scoring},
        stage_order=("scoring_jobs",) if legacy_only else ("enrichment_jobs","scoring_jobs"),stage_caps={"enrichment_jobs":limit,"scoring_jobs":limit},
        notify=notify,stop_requested=stop_requested,progress=progress,operation_kind="legacy_reassessment" if legacy_only else "shadow_repair")
    stages=report["stages"]
    for detail in stages.values():
        if detail["state"]=="disabled":
            detail["no_work_reason"]="stage_disabled_in_settings"
    status=report["state"]
    if status=="complete" and not any(d.get("actual") for d in stages.values()):
        status="no_work"
    return {"status":status,"stages":stages,"operation_kind":"legacy_reassessment" if legacy_only else "shadow_repair","submission_authorized":False}


def latest_report(conn):
    """Durable result from the normal operation ledger; no rerun or new calls."""
    import json
    row=conn.execute("""SELECT report FROM jobgetter_operation_runs
        WHERE report IS NOT NULL AND json_valid(report)
        AND json_extract(report,'$.operation_kind') IN ('shadow_repair','legacy_reassessment')
        ORDER BY started DESC LIMIT 1""").fetchone()
    if not row:
        return None
    r=json.loads(row[0])
    return {"status":r["state"],"stages":r["stages"],"run_id":r["run_id"],"operation_kind":r.get("operation_kind"),"submission_authorized":False}
