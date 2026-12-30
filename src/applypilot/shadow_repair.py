"""Explicit, bounded evidence maintenance. Never part of a read-only trial."""
import re
from datetime import UTC, datetime

from applypilot import autonomy, availability, duplicates, lifecycle
from applypilot.apply import authority, ledger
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
    if job["url"] in suppressed or availability.inactive(conn, job) or job.get("jobgetter_state") in (
            "reject", "closed", "duplicate", "protected") or job.get("applied_at") or job.get("apply_status") not in (None, "failed"):
        return False
    if ledger.find_conflict(conn, job):
        return False
    from applypilot.operations_budget import day
    return not conn.execute(
        "SELECT 1 FROM jobgetter_review_decisions WHERE job_url=? AND posting_sha256=? AND (decision='dismiss' OR (decision='defer' AND until_day>?))",
        (job["url"], posting_hash(job), day())).fetchone()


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


def candidates(conn, cfg, policy, opts, context, *, stage, limit):
    from applypilot.discovery.quality import terms, signals
    jobs = [dict(r) for r in conn.execute("SELECT * FROM jobs")]
    suppressed = duplicates.automatic_groups(conn, jobs)
    wanted = terms(cfg)
    ranked = []
    for job in jobs:
        if not recent(job, discovery_fallback=True) or not active(conn, job, suppressed):
            continue
        # Don't invalidate prepared docs or any candidate decision by repairing evidence.
        if job.get("tailored_resume_path") or job.get("cover_letter_path") or conn.execute(
                "SELECT 1 FROM jobgetter_review_decisions WHERE job_url=?", (job["url"],)).fetchone():
            continue
        if conn.execute("SELECT 1 FROM jobgetter_materials WHERE job_url=?", (job["url"],)).fetchone():
            continue
        if assess(job, policy)["state"] == "reject":
            continue
        fit = job.get("fit_basis_points")
        old = job.get("fit_score")
        sig = signals(job, wanted, policy)
        high = (fit or 0) >= 900 or (old or 0) >= 9
        if not high and (old is not None or not (sig["title_hits"] or sig["description_hits"])):
            continue
        result = autonomy.safe_evaluate(conn, job, opts, policy, context)
        # Do not spend model requests on known disqualifiers; incomplete jobs
        # may acquire missing geography/pay from a permitted official feed.
        if stage == "enrichment":
            if job.get("full_description") and not salary_candidate(job):
                continue
            if not job.get("full_description") and old is not None:
                continue  # Existing enrichment intentionally won't replace a scored record.
        elif stage == "scoring":
            if not job.get("full_description") or not (STALE in result["reasons"]):
                continue
            if set(result["reasons"]) - {STALE, "Reassessment requested; wait for replacement"}:
                continue
            if job["url"] in suppressed:
                continue
        else:
            raise ValueError("Unknown repair stage")
        rank = (not result.get("priority_under_24h"), not high, -(fit or (old or 0)*100), -sig["priority"], job["url"])
        ranked.append((rank, job))
    return [job for _, job in sorted(ranked, key=lambda item:item[0])[:limit]]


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


def run(cfg=None, *, limit=MAX_REPAIR, notify=print, stop_requested=lambda:False, progress=lambda:None):
    """Use the normal operation lock, task caps, retries and budget accounting.
    No discovery, materials, form access, or application stage is registered.
    """
    from applypilot import operations, operations_review
    from applypilot.config import load_search_config
    from applypilot.database import init_db
    from applypilot.jobgetter_policy import load_policy
    from applypilot.apply import workflow
    from applypilot.operations_enrichment import enrich
    from applypilot.scoring import retry, scorer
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
        selected = candidates(conn, cfg, policy, opts, prepare(), stage="enrichment", limit=n)
        stats = {"attempted":0, "enriched":0, "salary_repaired":0, "errors":0, "selected":len(selected), "manual_only":0, "retry_deferred":0}
        for job in selected:
            if stop_requested():
                break
            candidate = salary_candidate(job)
            if candidate:
                stats["attempted"] += 1
                stats["salary_repaired"] += int(repair_salary(conn, job, candidate))
            elif not job.get("full_description"):
                r = enrich(conn, 1, stop_requested=stop_requested, progress=progress, job_urls={job["url"]}, cfg=cfg)
                for key in ("attempted","enriched","errors","manual_only","retry_deferred"):
                    stats[key] += r[key]
                if r["enriched"]:
                    # Newly fetched full text can supply a labelled rate.
                    current = workflow.job_for(conn, job["url"])
                    if rate := salary_candidate(current):
                        stats["salary_repaired"] += int(repair_salary(conn,current,rate))
            progress()
        return stats
    def scoring(n):
        context = prepare()
        if not RESUME_PATH.is_file():
            return {"actual":0,"errors":0,"resume_required":True}
        selected = candidates(conn,cfg,policy,opts,context,stage="scoring",limit=n)
        selected = retry.due(conn,selected)
        conn.commit()
        if not selected:
            return {"actual":0,"errors":0,"scored":0}
        r = scorer._run_batched(conn, RESUME_PATH.read_text(encoding="utf-8"), selected, stop_requested, progress)
        return {**r, "actual":r["scored"]+r["errors"]}
    report,_ = operations.run(conn=conn,cfg=cfg,stages={"enrichment_jobs":enrichment,"scoring_jobs":scoring},
        stage_order=("enrichment_jobs","scoring_jobs"),stage_caps={"enrichment_jobs":limit,"scoring_jobs":limit},
        notify=notify,stop_requested=stop_requested,progress=progress)
    return {"status":report["state"],"stages":report["stages"],"submission_authorized":False}
