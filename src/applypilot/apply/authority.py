"""Durable, human-reviewed single-POST authority. No unattended entry point."""
from pathlib import Path
import secrets

from applypilot.materials import posting_hash
from applypilot.materials_claims import canonical, sha
from applypilot.operations_budget import day, process_lock


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_submission_control (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), paused INTEGER NOT NULL,
        generation INTEGER NOT NULL)""")
    conn.execute("INSERT OR IGNORE INTO jobgetter_submission_control VALUES(1,0,0)")
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_submission_authority (
        attempt_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, generation INTEGER NOT NULL,
        job_hash TEXT NOT NULL, inputs_hash TEXT NOT NULL, reserved_day TEXT NOT NULL,
        claimed_at TEXT)""")


def status(conn):
    row=conn.execute("SELECT paused,generation FROM jobgetter_submission_control WHERE singleton=1").fetchone()
    if row is None:
        raise ValueError("Submission control unavailable")
    return {"paused":bool(row[0]),"generation":row[1],"unattended_enabled":False}


def set_paused(conn, paused, expected=None):
    if type(paused) is not bool:
        raise ValueError("Explicit pause state required")
    initialize(conn)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        before=status(conn)
        # A stale resume must never undo a more recent emergency stop.
        if not paused and (type(expected) is not int or expected!=before["generation"]):
            raise ValueError("Submission control changed; refresh before resuming")
        conn.execute("UPDATE jobgetter_submission_control SET paused=?,generation=generation+1 WHERE singleton=1",(int(paused),))
        result=status(conn)
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise


def application_lock(conn):
    """OS-owned, per-database lease, released on process death; never steal/delete."""
    filename=next((r[2] for r in conn.execute("PRAGMA database_list") if r[1]=="main"),"")
    if not filename:
        raise ValueError("A persistent database is required for submission/recovery")
    return process_lock(Path(filename).resolve().with_suffix(Path(filename).suffix+".submission.lock"))


def check_generation(conn, generation):
    state=status(conn)
    if state["paused"] or state["generation"]!=generation:
        raise ValueError("Submission paused or authorization invalidated")


def job_hash(job):
    # Bind exact posting, assessment and applicable queue state, not rank boosts.
    return sha(canonical({"posting":posting_hash(job),**{k:job.get(k) for k in
        ("fit_score","fit_basis_points","fit_provenance","scored_at","score_reasoning",
         "jobgetter_state","applied_at","apply_status")}}))


def check_job(conn, job):
    from applypilot.availability import inactive
    if inactive(conn,job) or job.get("jobgetter_state") in ("reject","duplicate","protected","closed") or job.get("applied_at") or job.get("apply_status") not in (None,"failed"):
        raise ValueError("Posting no longer eligible for reviewed submission")
    from applypilot.duplicates import automatic_groups
    if job["url"] in automatic_groups(conn):
        raise ValueError("Exact company, role and pay duplicate suppressed")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobgetter_review_decisions'").fetchone():
        row=conn.execute("SELECT decision,until_day FROM jobgetter_review_decisions WHERE job_url=? AND posting_sha256=?",
                         (job["url"],posting_hash(job))).fetchone()
        if row and (row[0]=="dismiss" or (row[0]=="defer" and row[1] and row[1]>day())):
            raise ValueError("Posting dismissed or deferred")


def limit(cfg=None):
    """50 is an absolute ceiling; existing reviewed limit can be stricter."""
    from applypilot.config import load_search_config
    from applypilot.autonomy import settings as autonomy_settings
    from applypilot.operations_budget import settings
    cfg=load_search_config() if cfg is None else cfg
    return min(50,settings(cfg)["application_attempts"],autonomy_settings(cfg)["maximum_daily_applications"])


def inputs_hash(answer_id, bundle_id, plan, policy, min_score):
    from dataclasses import asdict
    from applypilot.config import load_search_config
    from applypilot.autonomy import settings as autonomy_settings
    from applypilot.operations_budget import settings
    cfg=load_search_config()
    return sha(canonical({"answers":answer_id,"bundle":bundle_id,"plan":plan,
                          "score_policy":asdict(policy),"min_score":min_score,
                          "operations":settings(cfg),"autonomy":autonomy_settings(cfg)}))


def new_binding(generation, job, inputs):
    return {"token":secrets.token_hex(32),"generation":generation,
            "job_hash":job_hash(job),"inputs_hash":inputs}


def bind_in_transaction(conn, aid, binding, current, reserved_day):
    check_generation(conn,binding["generation"])
    check_job(conn,current)
    if job_hash(current)!=binding["job_hash"]:
        raise ValueError("Assessment changed before reservation")
    conn.execute("INSERT INTO jobgetter_submission_authority VALUES (?,?,?,?,?,?,NULL)",
                 (aid,sha(binding["token"].encode()),binding["generation"],
                  binding["job_hash"],binding["inputs_hash"],reserved_day))


def claim_post(conn, aid, token, inputs, route_key, *, today=None):
    """One durable claim at the transport boundary. No refund after claim.

    Caller must own the per-database OS lease; the transaction fences pause,
    identity, review state, date and immutable input hash. A stop committed
    after this point cannot recall a request already authorized to leave.
    """
    from applypilot import duplicates
    from applypilot.apply.ledger import now
    conn.execute("BEGIN IMMEDIATE")
    try:
        row=conn.execute("""SELECT b.*,a.job_url,a.route_key,a.state FROM jobgetter_submission_authority b
            JOIN jobgetter_application_attempts a ON a.id=b.attempt_id WHERE a.id=?""",(aid,)).fetchone()
        if (not row or row["state"]!="submitting" or row["claimed_at"] is not None
                or row["token_hash"]!=sha(token.encode()) or row["route_key"]!=route_key
                or row["inputs_hash"]!=inputs or row["reserved_day"]!=(today or day())):
            raise ValueError("Submission authorization absent, stale or already consumed")
        check_generation(conn,row["generation"])
        job=conn.execute("SELECT * FROM jobs WHERE url=?",(row["job_url"],)).fetchone()
        if not job or job_hash(dict(job))!=row["job_hash"]:
            raise ValueError("Posting or assessment changed before POST")
        job=dict(job)
        check_job(conn,job)
        keys=duplicates.keys(conn,job)
        owned={r[0] for r in conn.execute("SELECT identity FROM jobgetter_application_identities WHERE attempt_id=?",(aid,))}
        if not keys or keys!=owned:
            raise ValueError("Application identity changed before POST")
        from applypilot.duplicate_matcher import exact_metadata
        for applied in conn.execute("SELECT * FROM jobs WHERE applied_at IS NOT NULL OR apply_status IN ('applied','in_progress','submitted','uncertain')"):
            if keys & duplicates.keys(conn,dict(applied)) or exact_metadata(job,dict(applied)):
                raise ValueError("Application history changed before POST")
        conn.execute("UPDATE jobgetter_submission_authority SET claimed_at=? WHERE attempt_id=?",(now(),aid))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
