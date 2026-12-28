"""Durable retry backoff for failed assessments, independent of calendar days."""
import time
from applypilot.materials import posting_hash

def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_scoring_retry (
        job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL,
        failures INTEGER NOT NULL, next_due REAL NOT NULL, reason TEXT NOT NULL)""")

def due(conn,jobs,now=None):
    initialize(conn)
    now=time.time() if now is None else now
    holds={r[0]:r[1] for r in conn.execute(
        "SELECT job_url,posting_sha256 FROM jobgetter_scoring_retry WHERE next_due>?",(now,))}
    return [j for j in jobs if holds.get(j["url"])!=posting_hash(dict(j))]

def defer(conn,job,reason="Model assessment failed",now=None):
    """Caller owns transaction. A changed posting starts a fresh retry sequence."""
    now=time.time() if now is None else now
    digest=posting_hash(dict(job))
    row=conn.execute("SELECT failures FROM jobgetter_scoring_retry WHERE job_url=? AND posting_sha256=?",
                     (job["url"],digest)).fetchone()
    failures=(row[0] if row else 0)+1
    delay=min(86400,900*2**min(failures-1,7))
    conn.execute("""INSERT INTO jobgetter_scoring_retry VALUES(?,?,?,?,?)
        ON CONFLICT(job_url) DO UPDATE SET posting_sha256=excluded.posting_sha256,
        failures=excluded.failures,next_due=excluded.next_due,reason=excluded.reason""",
        (job["url"],digest,failures,now+delay,reason))
    return delay

def clear(conn,url,digest):
    conn.execute("DELETE FROM jobgetter_scoring_retry WHERE job_url=? AND posting_sha256=?",(url,digest))

def count_deferred(conn,now=None):
    """Only count current postings still awaiting work, not old versions or applied jobs."""
    initialize(conn)
    now=time.time() if now is None else now
    rows=conn.execute("""SELECT j.*,r.posting_sha256 AS retry_hash FROM jobgetter_scoring_retry r
        JOIN jobs j ON j.url=r.job_url WHERE r.next_due>? AND j.applied_at IS NULL
        AND COALESCE(j.jobgetter_state,'') NOT IN ('reject','duplicate','protected','closed') AND j.archived_at IS NULL
        AND COALESCE(j.apply_status,'') IN ('','failed')""",(now,))
    return sum(posting_hash(dict(r))==r["retry_hash"] for r in rows)
