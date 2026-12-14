"""Durable regeneration requests; never delete prior bundles or approvals."""
from datetime import datetime,timezone

def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_material_requests (
        job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL, guidance TEXT NOT NULL,
        requested_at TEXT NOT NULL)""")
    conn.commit()

def request(conn,job,guidance):
    from applypilot.materials import posting_hash
    if not isinstance(guidance,str) or len(guidance)>1000:
        raise ValueError("Invalid regeneration guidance")
    initialize(conn)
    conn.execute("""INSERT INTO jobgetter_material_requests VALUES(?,?,?,?)
        ON CONFLICT(job_url) DO UPDATE SET posting_sha256=excluded.posting_sha256,
        guidance=excluded.guidance,requested_at=excluded.requested_at""",
        (job["url"],posting_hash(job),guidance.strip(),datetime.now(timezone.utc).isoformat()))
    conn.commit()

def pending(conn,job):
    from applypilot.materials import posting_hash
    row=conn.execute("SELECT guidance FROM jobgetter_material_requests WHERE job_url=? AND posting_sha256=?",
                     (job["url"],posting_hash(job))).fetchone()
    return row[0] if row else None

def clear(conn,job):
    from applypilot.materials import posting_hash
    conn.execute("DELETE FROM jobgetter_material_requests WHERE job_url=? AND posting_sha256=?",
                 (job["url"],posting_hash(job)))
