"""Non-destructive job identity: confirmed edges and existing exact rules.

Review and application evidence remains on its original posting. The effective
identity is computed from connected components, not copied to every record.
"""
from collections import defaultdict
from datetime import datetime, timezone
from threading import local

from applypilot.jobgetter_policy import assess, load_policy
from applypilot.apply.safe_routes import application_keys

_cache = local()


def initialize(conn):
    # Keep old links verbatim. New links can join arbitrary existing components.
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_manual_duplicates (
        duplicate_url TEXT PRIMARY KEY, canonical_url TEXT NOT NULL,
        created_at TEXT NOT NULL, CHECK(duplicate_url<>canonical_url))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_duplicate_edges (
        duplicate_url TEXT NOT NULL, canonical_url TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY(duplicate_url,canonical_url), CHECK(duplicate_url<>canonical_url))""")


def exists(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobgetter_manual_duplicates'").fetchone())


def edges(conn):
    from applypilot.duplicate_matcher import table_exists
    result=[]
    for table in ("jobgetter_manual_duplicates","jobgetter_duplicate_edges"):
        if table_exists(conn,table):
            result.extend(tuple(r) for r in conn.execute(f"SELECT duplicate_url,canonical_url,created_at FROM {table}"))
    return result


def components(urls, pairs):
    parent={u:u for u in urls}
    def root(u):
        while parent[u]!=u:
            parent[u]=parent[parent[u]]
            u=parent[u]
        return u
    for a,b in pairs:
        if a in parent and b in parent:
            parent[root(a)]=root(b)
    result=defaultdict(set)
    for u in parent:
        result[root(u)].add(u)
    return result.values()


def links(conn):
    """Flatten manual components for older consumers; edge list is authoritative."""
    pairs=[(a,b) for a,b,_ in edges(conn)]
    targets={b for _,b in pairs}
    sources={a for a,_ in pairs}
    result={}
    for group in components(targets|sources,pairs):
        root=min(group,key=lambda u:(u in sources,u))
        result.update({u:root for u in group if u!=root})
    return result


def group_urls(conn,url):
    mapping=links(conn)
    root=mapping.get(url,url)
    return {root,*[alias for alias,target in mapping.items() if target==root]}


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
        if posting_hash(dict(source))!=expected_hash or posting_hash(dict(original))!=target_hash:
            raise ValueError("Posting changed; review again")
        # Idempotent; don't create redundant manual cycles, but allow a manual
        # confirmation of an automatic match (which may later lose its evidence).
        if target not in group_urls(conn,url):
            conn.execute("INSERT INTO jobgetter_duplicate_edges VALUES(?,?,?)",
                         (url,target,datetime.now(timezone.utc).isoformat()))
        identity=index(conn)
        _clear_derived(conn,{identity.representative[url]})
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _clear_derived(conn,urls):
    import json
    for member in urls:
        row=conn.execute("SELECT * FROM jobs WHERE url=?",(member,)).fetchone()
        if row and row["jobgetter_state"]=="duplicate":
            decision=assess(dict(row),load_policy())
            conn.execute("UPDATE jobs SET jobgetter_state=?,jobgetter_reason=? WHERE url=?",
                         (decision["state"],json.dumps(decision["reasons"]),member))


def restore(conn,url,target):
    initialize(conn)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        removed=0
        for table in ("jobgetter_manual_duplicates","jobgetter_duplicate_edges"):
            removed+=conn.execute(f"DELETE FROM {table} WHERE duplicate_url=? AND canonical_url=?",(url,target)).rowcount
        if not removed:
            raise ValueError("Duplicate link changed")
        # Old triage persisted derived duplicate states. Re-evaluate only affected
        # records; the live graph will still suppress any remaining exact links.
        identity=index(conn)
        _clear_derived(conn,identity.members.get(url,{url})|identity.members.get(target,{target}))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


class IdentityIndex:
    def __init__(self,conn,jobs):
        from applypilot.lifecycle import parse
        from applypilot.duplicate_matcher import signature, conflicts, history, status, table_exists
        from applypilot.materials import posting_hash
        from applypilot.operations_budget import day
        self.jobs={j["url"]:j for j in jobs}
        self.members={}
        self.representative={}
        self.decisions={}
        self.negative_reviews={}
        self.closed={}
        self.application_keys={}
        manual=edges(conn)
        pairs=[(a,b) for a,b,_ in manual]
        sources={a for a,b,_ in manual}
        owners={}
        buckets=defaultdict(list)
        for job in jobs:
            url=job["url"]
            for key in application_keys(job):
                if key in owners:
                    pairs.append((url,owners[key]))
                else:
                    owners[key]=url
            key=signature(job)
            if key:
                buckets[key].append(job)
        for bucket in buckets.values():
            # Keep the pre-existing conservative rule: ambiguous buckets are
            # not automatically bridged through unidentified mirrors.
            if len(bucket)>1 and not any(conflicts(a,b) for i,a in enumerate(bucket) for b in bucket[i+1:]):
                pairs.extend((bucket[0]["url"],j["url"]) for j in bucket[1:])
        h=history(conn)
        reviews=defaultdict(list)
        if table_exists(conn,"jobgetter_review_decisions"):
            for r in conn.execute("SELECT job_url,posting_sha256,decision,until_day,changed_at FROM jobgetter_review_decisions"):
                reviews[r[0]].append(tuple(r))
        # The ledger is authoritative: an older successful/uncertain attempt
        # cannot be masked by a newer failed one.
        applied=set()
        held=set()
        if table_exists(conn,"jobgetter_application_attempts"):
            for url,state in conn.execute("SELECT job_url,state FROM jobgetter_application_attempts"):
                if state in ("submitted","manual_applied"):
                    applied.add(url)
                elif state in ("reserved","submitting","uncertain","reserved_recovered"):
                    held.add(url)
        ledger_states={}
        if table_exists(conn,"jobgetter_application_identities") and table_exists(conn,"jobgetter_application_attempts"):
            ledger_states=dict(conn.execute("""SELECT i.identity,a.state FROM jobgetter_application_identities i
                JOIN jobgetter_application_attempts a ON a.id=i.attempt_id"""))
        now=datetime.now(timezone.utc)
        today=day()
        for group in components(self.jobs,pairs):
            records=[self.jobs[u] for u in group]
            decisions={}
            negatives=[]
            for job in records:
                u=job["url"]
                labels=status(job,h)
                digest=posting_hash(job) if reviews[u] else None
                applicable=[r for r in reviews[u] if r[1]==digest or (len(group)>1 and r[2]=="dismiss")]
                current=[r for r in applicable if r[1]==digest]
                r=max(current or applicable,key=lambda r:r[4],default=None)
                review=(r[2],r[3]) if r and (r[2]!="defer" or (r[3] and r[3]>today)) else None
                if review and review[0] in ("dismiss","defer"):
                    negatives.append(review)
                if u in applied or "Already applied" in labels:
                    decisions[u]=("applied",None)
                elif u in held or any(x.startswith("Application held:") for x in labels) or job.get("apply_status") in ("in_progress","uncertain"):
                    decisions[u]=("held",None)
                elif review:
                    decisions[u]=review
            priority={"applied":0,"held":1,"dismiss":2,"defer":3,"approve":4}
            def rank(job):
                u=job["url"]
                decision=decisions.get(u,(None,None))[0]
                posted=parse(job.get("posted_at"))
                fresh=bool(posted and "T" in str(job.get("posted_at")) and 0<=(now-posted).total_seconds()<86400)
                unavailable=bool(job.get("archived_at") or job.get("jobgetter_state") in ("closed","reject") or u in h[1])
                return (priority.get(decision,5),unavailable,not bool(job.get("full_description")),
                        u in sources,not fresh,-(job.get("fit_score") or 0),job.get("discovered_at") or "",u)
            rep=min(records,key=rank)["url"]
            disposition=decisions.get(rep)
            if disposition and disposition[0]=="defer":
                disposition=("defer",max(d[1] for d in decisions.values() if d[0]=="defer"))
            keys=set().union(*(application_keys(j) for j in records))
            # Reservations on previously linked aliases remain durable even
            # after undo, and application URLs attested before discovery count.
            reserved_states={ledger_states[k] for k in keys if k in ledger_states}
            if reserved_states & {"submitted","manual_applied"}:
                disposition=("applied",None)
            elif reserved_states & {"reserved","submitting","uncertain","reserved_recovered"} and (not disposition or disposition[0]!="applied"):
                disposition=("held",None)
            for u in group:
                self.members[u]=group
                self.representative[u]=rep
                self.decisions[u]=disposition
                self.negative_reviews[u]=bool(negatives)
                self.closed[u]=bool(group & h[1])
                self.application_keys[u]=keys

    def suppressed(self):
        return {u:r for u,r in self.representative.items() if u!=r}

    def decision(self,url):
        return self.decisions.get(url)

    def blocked(self,url):
        decision=self.decision(url)
        return url in self.representative and (self.representative[url]!=url or
                self.closed.get(url,False) or bool(decision and decision[0] in ("applied","held","dismiss","defer")))


def index(conn,jobs=None):
    # Reuse read-only snapshots within a connection. Never cache a transaction
    # snapshot (rollback and concurrent writers must not leave stale identities).
    if jobs is not None:
        return IdentityIndex(conn,jobs)
    from applypilot.operations_budget import day
    if conn.in_transaction:
        return IdentityIndex(conn,[dict(r) for r in conn.execute("SELECT * FROM jobs")])
    stamp=(conn,conn.total_changes,conn.execute("PRAGMA data_version").fetchone()[0],day())
    if getattr(_cache,"stamp",None)!=stamp:
        _cache.value=IdentityIndex(conn,[dict(r) for r in conn.execute("SELECT * FROM jobs")])
        _cache.stamp=stamp
    return _cache.value


def reconcile(conn):
    identity=index(conn)
    # Old versions wrote duplicate labels onto jobs; a new representative
    # may have been one of those aliases. Clear only this derived flag.
    retained={u for u,r in identity.representative.items() if u==r
              and len(identity.members[u])>1 and identity.jobs[u].get("jobgetter_state")=="duplicate"}
    if retained:
        _clear_derived(conn,retained)
        conn.commit()


def keys(conn,job,identity=None):
    identity=identity or index(conn)
    return set(application_keys(job))|identity.application_keys.get(job["url"],set())


def decision(conn,job):
    return index(conn).decision(job["url"])


def blocked(conn,job):
    return index(conn).blocked(job["url"])


def automatic_groups(conn,jobs=None):
    return index(conn,jobs).suppressed()


def shared_description(conn,job):
    identity=index(conn)
    members=identity.members.get(job["url"],set())-{job["url"]}
    # Display only; never replace the stored posting or its approval hash.
    candidates=[identity.jobs[u] for u in members if identity.jobs[u].get("full_description")]
    if not candidates:
        return None
    source=min(candidates,key=lambda j:(-len(j["full_description"]),j["url"]))
    return {"url":source["url"],"site":source.get("site"),"description":source["full_description"]}


def search(conn,url,term=None,limit=25):
    from applypilot.materials import posting_hash
    from applypilot.duplicate_matcher import compare,employer,history,status
    source=conn.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone()
    if not source:
        raise ValueError("Posting not found")
    source=dict(source)
    term=str(term or "").strip()[:160].casefold()
    identity=index(conn)
    data=history(conn)
    result=[]
    label={"applied":"Already applied","held":"Application held: identity",
           "dismiss":"Previously rejected by you","defer":"Deferred","approve":"Approved"}
    for job in identity.jobs.values():
        if job["url"]==url:
            continue
        c,_=employer(job)
        same=job["url"] in identity.members.get(url,set())
        if term and term not in " ".join(str(job.get(k) or "") for k in ("title","site","url","application_url","company","salary","location","description","full_description")).casefold() and term not in str(c or "").casefold():
            continue
        match=compare(source,job)
        if not term and not match["suggested"] and not same:
            continue
        labels=status(job,data)
        if identity.closed.get(job["url"]) and "Posting closed" not in labels:
            labels.append("Posting closed")
        effective=identity.decision(job["url"])
        if effective and label[effective[0]] not in labels:
            labels.insert(0,label[effective[0]])
        target=identity.representative[job["url"]]
        result.append({**{k:job.get(k) for k in ("url","title","site","location","salary","application_url","applied_at","fit_score","discovered_at")},
                       **match,"posting_hash":posting_hash(job),"has_description":bool(job.get("full_description")),
                       "statuses":labels,"canonical_url":target if target!=job["url"] else None,
                       "same_identity":same,"group_size":len(identity.members[job["url"]]),
                       "can_link":True})
    result.sort(key=lambda j:(-j["similarity"],0 if "Already applied" in j["statuses"] else 1,j["url"]))
    return result[:max(1,min(100,int(limit)))]
