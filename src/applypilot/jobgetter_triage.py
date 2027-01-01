"""Reversible triage of existing records, without deleting history."""
import json
from collections import Counter

from applypilot.jobgetter_policy import assess, identity_keys, load_policy

ACTIVE_SQL = "COALESCE(jobgetter_state, '') NOT IN ('reject', 'duplicate', 'protected', 'closed') AND archived_at IS NULL"


def triage(conn, policy=None, cfg=None):
    policy = policy or load_policy()
    from applypilot.lifecycle import sweep
    sweep(conn,cfg)
    counts = Counter()
    from applypilot.duplicates import index, links
    from applypilot.availability import closed
    # Prefer records with application history, prepared materials, or enrichment.
    # Distinct requisition identities survive even when their titles are identical.
    conn.execute("BEGIN IMMEDIATE")
    try:
        identity=index(conn)
        suppressed=identity.suppressed()
        manual=links(conn)
        manual_members=set(manual)|set(manual.values())
        rows = [dict(row) for row in conn.execute("""
            SELECT * FROM jobs ORDER BY
                CASE WHEN applied_at IS NOT NULL OR apply_status IN ('applied','in_progress') THEN 0
                     WHEN tailored_resume_path IS NOT NULL THEN 1
                     WHEN full_description IS NOT NULL THEN 2 ELSE 3 END,
                discovered_at, url
        """)]
        seen = {}
        for job in rows:
            if job["url"] in suppressed and job["url"] in manual_members and not (job.get("applied_at") or job.get("apply_status") not in (None,"failed")):
                conn.execute("UPDATE jobs SET jobgetter_state='duplicate',jobgetter_reason=? WHERE url=?",
                             (json.dumps(["Same job identity as "+suppressed[job["url"]]]),job["url"]))
                counts["duplicate"]+=1
                continue
            if closed(conn,job,identity) and conn.execute("SELECT 1 FROM jobgetter_closed_postings WHERE job_url=?",(job["url"],)).fetchone():
                conn.execute("UPDATE jobs SET jobgetter_state='closed',jobgetter_reason=? WHERE url=?",
                             (job.get("jobgetter_reason") if job.get("jobgetter_state")=="closed" and job.get("jobgetter_reason") else json.dumps(["Posting closure confirmed"]),job["url"]))
                counts["closed"]+=1
                continue
            result = assess(job, policy)
            state, reasons = result["state"], result["reasons"]
            keys = identity_keys(job)
            protected = bool(job.get("applied_at") or job.get("apply_status") in ("applied", "in_progress")
                             or job.get("tailored_resume_path"))
            duplicate = next((seen[k] for k in sorted(keys) if k in seen), None)
            if duplicate and not protected and job["url"] in suppressed:
                state, reasons = "duplicate", ["Same posting identity as " + duplicate]
            elif protected:
                state, reasons = "protected", ["Existing application history or prepared materials"] + reasons
            if state in ("keep", "review", "protected"):
                for key in keys:
                    seen.setdefault(key, job["url"])
            conn.execute("UPDATE jobs SET jobgetter_state=?, jobgetter_reason=? WHERE url=?",
                         (state, json.dumps(reasons), job["url"]))
            counts[state] += 1
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return dict(counts)


def active_condition():
    from applypilot.jobgetter_router import enabled
    return ACTIVE_SQL if enabled() else "1=1"
