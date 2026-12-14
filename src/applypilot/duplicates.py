"""Explicit duplicate links; no fuzzy merging or destructive data changes."""
from datetime import datetime, timezone
from applypilot.jobgetter_policy import assess, load_policy
from applypilot.apply.safe_routes import application_keys


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_manual_duplicates (
        duplicate_url TEXT PRIMARY KEY, canonical_url TEXT NOT NULL,
        created_at TEXT NOT NULL, CHECK(duplicate_url<>canonical_url))""")


def exists(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobgetter_manual_duplicates'").fetchone())


def links(conn):
    if not exists(conn):
        return {}
    return dict(conn.execute("SELECT duplicate_url,canonical_url FROM jobgetter_manual_duplicates"))


def group_urls(conn,url):
    mapping=links(conn)
    root=mapping.get(url,url)
    return {root,*[alias for alias,target in mapping.items() if target==root]}


def keys(conn,job):
    result=set(application_keys(job))
    for url in group_urls(conn,job["url"])-{job["url"]}:
        row=conn.execute("SELECT url,application_url FROM jobs WHERE url=?",(url,)).fetchone()
        if row:
            result.update(application_keys(dict(row)))
    return result


def mark(conn,url,target,expected_hash,target_hash):
    from applypilot.materials import posting_hash
    from applypilot.apply import ledger
    ledger.initialize(conn)
    initialize(conn)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        source=conn.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone()
        original=conn.execute("SELECT * FROM jobs WHERE url=?",(target,)).fetchone()
        if not source or not original or url==target:
            raise ValueError("Choose two distinct stored postings")
        source,original=dict(source),dict(original)
        if posting_hash(source)!=expected_hash or posting_hash(original)!=target_hash:
            raise ValueError("Posting changed; review again")
        mapping=links(conn)
        if url in mapping or target in mapping or url in mapping.values():
            raise ValueError("Restore existing duplicate links before changing groups")
        if original.get("jobgetter_state")=="duplicate":
            raise ValueError("Choose the original posting, not another duplicate")
        if source.get("applied_at") or source.get("apply_status") not in (None,"failed"):
            raise ValueError("Keep the posting with application history as original")
        if conn.execute("SELECT 1 FROM jobgetter_application_attempts WHERE job_url=? LIMIT 1",(url,)).fetchone():
            raise ValueError("Keep the posting with application history as original")
        conn.execute("INSERT INTO jobgetter_manual_duplicates VALUES(?,?,?)",
                     (url,target,datetime.now(timezone.utc).isoformat()))
        conn.execute("UPDATE jobs SET jobgetter_state='duplicate',jobgetter_reason=? WHERE url=?",
                     ("User confirmed duplicate of "+target,url))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def restore(conn,url,target):
    initialize(conn)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        current=links(conn).get(url)
        if current!=target or not current:
            raise ValueError("Duplicate link changed")
        row=conn.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone()
        if not row:
            raise ValueError("Posting not found")
        decision=assess(dict(row),load_policy())
        import json
        conn.execute("DELETE FROM jobgetter_manual_duplicates WHERE duplicate_url=?",(url,))
        conn.execute("UPDATE jobs SET jobgetter_state=?,jobgetter_reason=? WHERE url=?",
                     (decision["state"],json.dumps(decision["reasons"]),url))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def search(conn,url,term,limit=25):
    from applypilot.materials import posting_hash
    term=str(term or "").strip()[:160]
    source=conn.execute("SELECT title FROM jobs WHERE url=?",(url,)).fetchone()
    if not source:
        raise ValueError("Posting not found")
    if not term:
        term=(source["title"] or "").strip()[:160]
    pattern="%"+term.replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"
    mapping=links(conn)
    result=[]
    for row in conn.execute("""SELECT * FROM jobs WHERE url<>? AND
         (title LIKE ? ESCAPE '\\' OR site LIKE ? ESCAPE '\\' OR url LIKE ? ESCAPE '\\')
         ORDER BY CASE WHEN applied_at IS NOT NULL THEN 0 ELSE 1 END,
         CASE WHEN full_description IS NOT NULL AND full_description<>'' THEN 0 ELSE 1 END,
         discovered_at DESC LIMIT 100""",(url,pattern,pattern,pattern)):
        job=dict(row)
        if job["url"] in mapping or job.get("jobgetter_state")=="duplicate":
            continue
        result.append({**{k:job.get(k) for k in ("url","title","site","location","application_url","applied_at")},
                       "posting_hash":posting_hash(job),"has_description":bool(job.get("full_description"))})
        if len(result)>=limit:
            break
    return result
