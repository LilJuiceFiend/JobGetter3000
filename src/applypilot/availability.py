"""Confirmed vacancy closures, independent of fit decisions and age archives."""
from datetime import datetime,timezone
import json
from applypilot import duplicates

def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_closed_postings (
        job_url TEXT PRIMARY KEY, closed_at TEXT NOT NULL, posting_sha256 TEXT NOT NULL)""")

def closed(conn,job,identity=None):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobgetter_closed_postings'").fetchone():
        return False
    if not conn.execute("SELECT 1 FROM jobgetter_closed_postings LIMIT 1").fetchone():
        return False
    identity=identity or duplicates.index(conn)
    return identity.closed.get(job["url"],False)

def inactive(conn,job):
    if closed(conn,job):
        return True
    if "archived_at" not in job and not any(r[1]=="archived_at" for r in conn.execute("PRAGMA table_info(jobs)")):
        return False
    row=conn.execute("SELECT archived_at FROM jobs WHERE url=?",(job["url"],)).fetchone()
    return bool(row and row[0])


def set_closed(conn,url,expected,restore=False,*,evidence="Candidate confirmed posting is closed"):
    from applypilot.materials import posting_hash
    initialize(conn)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row=conn.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone()
        if not row or posting_hash(dict(row))!=expected:
            raise ValueError("Posting changed; review again")
        if restore:
            identity=duplicates.index(conn)
            members=identity.members.get(url,{url})
            conn.executemany("DELETE FROM jobgetter_closed_postings WHERE job_url=?",[(u,) for u in members])
            from applypilot.lifecycle import mark_active
            for member in members:
                if member==url or member in identity.jobs and identity.jobs[member].get("jobgetter_state")=="closed":
                    mark_active(conn,member,datetime.now(timezone.utc).isoformat(),manual=True,seen=False)
                    conn.execute("UPDATE jobs SET jobgetter_state=NULL,jobgetter_reason=NULL WHERE url=? AND jobgetter_state='closed'",(member,))
        else:
            conn.execute("INSERT OR IGNORE INTO jobgetter_closed_postings VALUES(?,?,?)",
                         (url,datetime.now(timezone.utc).isoformat(),expected))
            conn.execute("UPDATE jobs SET availability_status='closed',last_checked_at=?,verification_requested_at=NULL, archived_at=NULL,archive_reason=NULL WHERE url=?",(datetime.now(timezone.utc).isoformat(),url))
            conn.execute("UPDATE jobs SET jobgetter_state='closed',jobgetter_reason=? WHERE url=?",
                         (json.dumps([evidence]),url))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

def records(conn):
    from applypilot.materials import posting_hash
    result=[]
    for row in conn.execute("""SELECT j.*,c.closed_at FROM jobgetter_closed_postings c JOIN jobs j ON j.url=c.job_url
        ORDER BY c.closed_at DESC LIMIT 500"""):
        job=dict(row)
        result.append({"job_url":job["url"],"closed_at":job["closed_at"],"title":job["title"],"site":job["site"],"fit_score":job["fit_score"],"posting_hash":posting_hash(job)})
    return result
