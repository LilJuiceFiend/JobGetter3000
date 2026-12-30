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
            raise ValueError("Choose an original posting, not an existing alias or group root to move")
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
def search(conn,url,term=None,limit=25):
    from applypilot.materials import posting_hash
    from applypilot.duplicate_matcher import compare,employer,normalize,history,status
    source=conn.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone()
    if not source:
        raise ValueError("Posting not found")
    source=dict(source)
    term=str(term or "").strip()[:160].casefold()
    mapping=links(conn)
    data=history(conn)
    result=[]
    for row in conn.execute("SELECT * FROM jobs WHERE url<>?",(url,)):
        job=dict(row)
        c,basis=employer(job)
        if term and term not in " ".join(str(job.get(k) or "") for k in ("title","site","url","application_url","company","salary","location","description","full_description")).casefold() and term not in str(c or "").casefold():
            continue
        match=compare(source,job)
        if not term and not match["suggested"]:
            continue
        labels=status(job,data)
        target=mapping.get(job["url"])
        result.append({**{k:job.get(k) for k in ("url","title","site","location","salary","application_url","applied_at","fit_score","discovered_at")},
                       **match,"posting_hash":posting_hash(job),"has_description":bool(job.get("full_description")),
                       "statuses":labels,"canonical_url":target,
                       "can_link":not target and job.get("jobgetter_state")!="duplicate" and source["url"] not in mapping and source["url"] not in mapping.values()})
    result.sort(key=lambda j:(-j["similarity"],0 if "Already applied" in j["statuses"] else 1,j["url"]))
    return result[:max(1,min(100,int(limit)))]


def automatic_groups(conn, jobs=None):
    """Non-destructive exact metadata suppression. Never bridge contradictory
    requisitions via an unidentified mirror. Preserve historic applied/rejected
    records; otherwise favor a usable active listing.
    """
    from collections import defaultdict
    from applypilot.lifecycle import parse
    from applypilot.duplicate_matcher import signature, conflicts, history, status
    jobs = jobs if jobs is not None else [dict(r) for r in conn.execute("SELECT * FROM jobs")]
    buckets=defaultdict(list)
    for job in jobs:
        key=signature(job)
        if key:
            buckets[key].append(job)
    h=history(conn)
    manual=links(conn)
    result={}
    def rank(job):
        labels=status(job,h)
        protected=("Already applied" in labels or any(x.startswith("Application held:") for x in labels))
        rejected="Previously rejected by you" in labels
        unavailable=bool(job.get("archived_at") or job.get("jobgetter_state") in ("closed","reject","duplicate") or "Posting closed" in labels)
        posted=parse(job.get("posted_at"))
        fresh=bool(posted and "T" in str(job.get("posted_at")) and
                   0 <= (datetime.now(timezone.utc)-posted).total_seconds() < 86400)
        return (not protected,not rejected,unavailable,job["url"] in manual,
                not bool(job.get("full_description")),not fresh,-(job.get("fit_score") or 0),
                job.get("discovered_at") or "",job["url"])
    for group in buckets.values():
        if len(group)<2:
            continue
        # Entire ambiguous bucket stays visible rather than collapsing distinct IDs.
        if any(conflicts(a,b) for i,a in enumerate(group) for b in group[i+1:]):
            continue
        canonical=min(group,key=rank)
        for job in group:
            if job["url"]!=canonical["url"] and job["url"] not in manual:
                result[job["url"]]=canonical["url"]
    return result
