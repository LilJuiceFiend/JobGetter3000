"""Durable submission ledger: uncertain is not failed and is never auto-retried."""
from datetime import datetime, timezone
import secrets

from applypilot.apply.safe_routes import application_keys
from applypilot import duplicates

BLOCKING = {"reserved", "submitting", "submitted", "uncertain", "manual_applied"}
TRANSITIONS = {
    "reserved": {"cancelled", "review_required", "submitting"},
    "submitting": {"submitted", "uncertain"},
    "uncertain": {"manual_applied", "confirmed_not_submitted"},
    "reserved_recovered": {"confirmed_not_submitted", "manual_applied"},
}


def now():
    return datetime.now(timezone.utc).isoformat()


def initialize(conn):
    from applypilot.employment_analytics import initialize as init_attribution
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS jobgetter_application_attempts (
            id TEXT PRIMARY KEY, job_url TEXT NOT NULL, bundle_id TEXT,
            route_key TEXT, state TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, reason TEXT, evidence TEXT
        );
        CREATE TABLE IF NOT EXISTS jobgetter_application_identities (
            identity TEXT PRIMARY KEY, attempt_id TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS jobgetter_application_receipts (
            attempt_id TEXT PRIMARY KEY, observation_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS jobgetter_application_events (
            id INTEGER PRIMARY KEY, attempt_id TEXT NOT NULL,
            state TEXT NOT NULL, at TEXT NOT NULL, reason TEXT
        );
    """)
    init_attribution(conn)
    from applypilot.apply import authority
    authority.initialize(conn)
    conn.commit()


def find_conflict(conn, job):
    identity = duplicates.index(conn)
    keys = duplicates.keys(conn,job,identity)
    if not keys:
        return "missing job identity"
    for key in sorted(keys):
        row = conn.execute("SELECT attempt_id FROM jobgetter_application_identities WHERE identity=?", (key,)).fetchone()
        if row:
            return "existing application reservation or submission: " + row[0]
    from applypilot.duplicate_matcher import exact_metadata
    for row in conn.execute("""SELECT DISTINCT j.* FROM jobs j
        LEFT JOIN jobgetter_application_attempts a ON a.job_url=j.url
        WHERE j.applied_at IS NOT NULL OR j.apply_status IN ('applied','in_progress','submitted','uncertain')
        OR a.state IN ('reserved','submitting','submitted','uncertain','manual_applied','reserved_recovered')"""):
        prior=dict(row)
        if keys & duplicates.keys(conn,prior,identity):
            return "matching legacy application history"
        if exact_metadata(job,prior):
            return "matching company, role and pay in application history"
    return None


def reserve(conn, job, bundle_id, route_key, *, binding=None):
    from applypilot.operations_budget import initialize, reserve_in_transaction, day
    from applypilot.apply import authority
    limits = None
    if bundle_id is not None:
        if binding is None:
            raise ValueError("Reviewed submission binding required")
        initialize(conn)
        limits = authority.limit()
    reserved_day=day()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if bundle_id is not None:
            from applypilot.materials import posting_hash
            row = conn.execute("SELECT * FROM jobs WHERE url=?", (job["url"],)).fetchone()
            if not row or posting_hash(dict(row)) != posting_hash(job) or row["fit_score"] != job.get("fit_score") or row["apply_status"] not in (None,"failed"):
                raise ValueError("Job changed before reservation")
        if bundle_id is not None:
            authority.check_job(conn,dict(row))
            if authority.status(conn)["paused"]:
                raise ValueError("Submission paused")
        conflict = find_conflict(conn, job)
        if conflict:
            raise ValueError(conflict)
        if limits is not None and not reserve_in_transaction(conn, "application_attempts", 1, limits,date=reserved_day):
            raise ValueError("Daily reviewed application attempt budget exhausted")
        aid = secrets.token_hex(12)
        stamp = now()
        conn.execute("""INSERT INTO jobgetter_application_attempts
            (id,job_url,bundle_id,route_key,state,created_at,updated_at)
            VALUES(?,?,?,?, 'reserved',?,?)""", (aid,job["url"],bundle_id,route_key,stamp,stamp))
        conn.executemany("INSERT INTO jobgetter_application_identities VALUES(?,?)",
                         [(key,aid) for key in sorted(duplicates.keys(conn,job))])
        if binding is not None:
            if bundle_id is None:
                raise ValueError("Submission binding requires documents")
            authority.bind_in_transaction(conn,aid,binding,dict(row),reserved_day)
        conn.execute("INSERT INTO jobgetter_application_events(attempt_id,state,at) VALUES(?,?,?)",
                     (aid,"reserved",stamp))
        conn.commit()
        return aid
    except BaseException:
        conn.rollback()
        raise


def transition(conn, aid, target, reason=None, evidence=None, receipt=None):
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT state,job_url,bundle_id,route_key FROM jobgetter_application_attempts WHERE id=?", (aid,)).fetchone()
        if not row or target not in TRANSITIONS.get(row["state"], set()):
            raise ValueError("Invalid application transition")
        stamp = now()
        if target == "submitted":
            binding=conn.execute("SELECT claimed_at FROM jobgetter_submission_authority WHERE attempt_id=?",(aid,)).fetchone()
            if not binding or not binding[0]:
                raise ValueError("Submission POST was not authorized")
        if target == "submitted" and evidence not in ("provider_confirmation",):
            raise ValueError("Positive provider confirmation required")
        if target == "manual_applied" and evidence != "user_attestation":
            raise ValueError("Manual submission requires explicit user attestation")
        if receipt is not None:
            from applypilot.apply.receipt import validated
            if target not in ("submitted","uncertain"):
                raise ValueError("Receipt only allowed for a submission outcome")
            encoded=validated(receipt,row["route_key"],target)
            conn.execute("INSERT INTO jobgetter_application_receipts VALUES (?,?)",(aid,encoded))
        conn.execute("""UPDATE jobgetter_application_attempts SET state=?,updated_at=?,reason=?,evidence=?
            WHERE id=?""", (target,stamp,reason,evidence,aid))
        conn.execute("INSERT INTO jobgetter_application_events(attempt_id,state,at,reason) VALUES(?,?,?,?)",
                     (aid,target,stamp,reason))
        if target in ("cancelled","review_required","confirmed_not_submitted"):
            conn.execute("DELETE FROM jobgetter_application_identities WHERE attempt_id=?", (aid,))
        if target in ("submitted","manual_applied"):
            conn.execute("""UPDATE jobs SET applied_at=COALESCE(applied_at,?), apply_status='applied',
                verification_confidence=? WHERE url=?""", (stamp,evidence,row["job_url"]))
            from applypilot.employment_analytics import capture
            capture(conn,aid,row["job_url"],stamp,row["bundle_id"] if target=="submitted" else None)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def manual_applied(conn, job, used_bundle_id=None):
    """Explicit user attestation; can reserve a previously unknown external URL."""
    from applypilot.apply.authority import application_lock
    with application_lock(conn):
        return _manual_applied(conn,job,used_bundle_id)


def _manual_applied(conn,job,used_bundle_id):
    aid = reserve(conn, job, None, None)
    # A manual record is not evidence of an automated submission.
    conn.execute("BEGIN IMMEDIATE")
    try:
        stamp = now()
        conn.execute("""UPDATE jobgetter_application_attempts SET state='manual_applied',updated_at=?,
            evidence='user_attestation' WHERE id=? AND state='reserved'""",(stamp,aid))
        conn.execute("INSERT INTO jobgetter_application_events(attempt_id,state,at) VALUES(?,?,?)",
                     (aid,"manual_applied",stamp))
        conn.execute("""UPDATE jobs SET applied_at=COALESCE(applied_at,?),apply_status='applied',
            verification_confidence='user_attestation' WHERE url=?""",(stamp,job["url"]))
        from applypilot.employment_analytics import capture
        capture(conn,aid,job["url"],stamp,used_bundle_id)
        conn.commit()
        return aid
    except BaseException:
        conn.rollback()
        raise


def recover(conn):
    from applypilot.apply.authority import application_lock
    with application_lock(conn):
        return _recover(conn)


def _recover(conn):
    """Only call after checking that no other application process is running.

    A crash before the click can be reconciled by the user. A crash after the
    durable submitting transition must always be treated as uncertain.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = list(conn.execute("SELECT id,state FROM jobgetter_application_attempts WHERE state IN ('reserved','submitting')"))
        stamp = now()
        for row in rows:
            target = "uncertain" if row["state"]=="submitting" else "reserved_recovered"
            conn.execute("UPDATE jobgetter_application_attempts SET state=?,updated_at=?,reason='interrupted' WHERE id=?",
                         (target,stamp,row["id"]))
            conn.execute("INSERT INTO jobgetter_application_events(attempt_id,state,at,reason) VALUES(?,?,?,'interrupted')",
                         (row["id"],target,stamp))
        conn.commit()
        return len(rows)
    except BaseException:
        conn.rollback()
        raise


def receipt_for(conn, aid):
    import json
    row=conn.execute("SELECT observation_json FROM jobgetter_application_receipts WHERE attempt_id=?",(aid,)).fetchone()
    return json.loads(row[0]) if row else None


def report(conn):
    import json
    observations=[{"attempt_id":row[0],"state":row[1],"observation":json.loads(row[2])}
                  for row in conn.execute("""SELECT a.id,a.state,r.observation_json
                    FROM jobgetter_application_receipts r JOIN jobgetter_application_attempts a ON a.id=r.attempt_id
                    ORDER BY a.updated_at DESC,a.id LIMIT 50""")]
    from applypilot.apply import authority
    return {"submission_control":authority.status(conn),"receipt_observations":observations,"counts":{row[0]:row[1] for row in conn.execute(
                "SELECT state,COUNT(*) FROM jobgetter_application_attempts GROUP BY state")},
            "unresolved":[dict(row) for row in conn.execute("""SELECT id,job_url,state,reason,updated_at
                FROM jobgetter_application_attempts WHERE state IN ('reserved','submitting','uncertain','reserved_recovered')
                ORDER BY created_at""")]}
