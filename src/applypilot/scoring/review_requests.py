"""Durable opt-in rescore requests; retain the old score until a valid replacement."""
from datetime import datetime,timezone
import json
import re
from applypilot.materials import posting_hash

def initialize(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS jobgetter_rescore_requests (
            job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL, requested_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS jobgetter_score_history (
            id INTEGER PRIMARY KEY, job_url TEXT NOT NULL, posting_sha256 TEXT NOT NULL,
            fit_score INTEGER, score_reasoning TEXT, scored_at TEXT, archived_at TEXT NOT NULL
        );
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(jobgetter_score_history)")}
    for name, kind in (("fit_basis_points", "INTEGER"), ("fit_provenance", "TEXT")):
        if name not in columns:
            conn.execute(f"ALTER TABLE jobgetter_score_history ADD COLUMN {name} {kind}")

def request(conn,url,expected):
    from applypilot.apply import workflow,ledger
    workflow.setup(conn)
    initialize(conn)
    job=workflow.job_for(conn,url)
    from applypilot import duplicates
    if duplicates.blocked(conn,job) or job.get("archived_at") or expected!=posting_hash(job) or not job.get("full_description") or job.get("jobgetter_state") in ("reject","duplicate","protected","closed") or ledger.find_conflict(conn,job):
        raise ValueError("Posting changed or protected")
    from applypilot.scoring import retry
    retry.initialize(conn)
    retry.clear(conn,url,expected) # a fresh explicit request permits one immediate retry
    conn.execute("INSERT INTO jobgetter_rescore_requests VALUES(?,?,?) ON CONFLICT(job_url) DO UPDATE SET posting_sha256=excluded.posting_sha256,requested_at=excluded.requested_at",
                 (url,expected,datetime.now(timezone.utc).isoformat()))
    conn.commit()

def pending(conn,limit):
    initialize(conn)
    rows=conn.execute("""SELECT j.*,r.posting_sha256 AS requested_hash FROM jobgetter_rescore_requests r
        JOIN jobs j ON j.url=r.job_url WHERE COALESCE(j.jobgetter_state,'') NOT IN ('reject','duplicate','protected','closed') AND j.archived_at IS NULL
        AND j.applied_at IS NULL AND COALESCE(j.apply_status,'') NOT IN ('applied','in_progress','submitted','uncertain')
        AND COALESCE(j.full_description,'')<>'' ORDER BY r.requested_at""")
    from applypilot import duplicates
    identity=duplicates.index(conn)
    jobs=[]
    for row in rows:
        job=dict(row)
        if identity.blocked(job["url"]) or job.pop("requested_hash")!=posting_hash(job):
            continue
        jobs.append(job)
        if limit>0 and len(jobs)>=limit:
            break
    return jobs

def store(conn,job,result,now):
    """Caller commits batch. Never replace an assessment for a changed posting."""
    row=conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone()
    if not row:
        return False
    current=dict(row)
    digest=posting_hash(job)
    from applypilot.availability import inactive
    from applypilot import duplicates
    if duplicates.blocked(conn,current) or inactive(conn,current) or posting_hash(current)!=digest or current.get("jobgetter_state") in ("reject","duplicate","protected") or current.get("applied_at") or current.get("apply_status") not in (None,"failed"):
        return False
    if any(current.get(k) is not None for k in ("fit_score","fit_basis_points","fit_provenance")):
        prior_digest = digest
        try:
            prior = json.loads(current.get("fit_provenance") or "null")
            candidate = prior.get("posting") if isinstance(prior,dict) else None
            if isinstance(candidate,str) and re.fullmatch(r"[0-9a-f]{64}",candidate):
                prior_digest = candidate
        except (ValueError,TypeError):
            pass
        conn.execute("INSERT INTO jobgetter_score_history(job_url,posting_sha256,fit_score,score_reasoning,scored_at,archived_at,fit_basis_points,fit_provenance) VALUES(?,?,?,?,?,?,?,?)",
                     (job["url"],prior_digest,current["fit_score"],current.get("score_reasoning"),current.get("scored_at"),now,current.get("fit_basis_points"),current.get("fit_provenance")))
    from applypilot.autonomy import provenance
    raw, evidence = provenance(job,result,now)
    conn.execute("UPDATE jobs SET fit_score=?,score_reasoning=?,scored_at=?,fit_basis_points=?,fit_provenance=? WHERE url=?",
                 (result["score"],f"[{result['model']}]\n{result['keywords']}\n{result['reasoning']}",now,raw,evidence,job["url"]))
    conn.execute("DELETE FROM jobgetter_rescore_requests WHERE job_url=? AND posting_sha256=?",(job["url"],digest))
    return True
