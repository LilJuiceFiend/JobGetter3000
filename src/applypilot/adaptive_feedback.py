"""Explicit preference evidence. Never infer qualifications or hard exclusions."""
import json
from collections import Counter
from applypilot.materials import posting_hash
from applypilot.operations_budget import stamp

REASONS={
 "salary":"Insufficient compensation","location":"Location or work arrangement",
 "stack":"Wrong technology stack","seniority":"Wrong seniority",
 "role":"Wrong type of work","misleading":"Misleading title",
 "industry":"Employer or industry preference","other":"Other"
}
ROLE_REASONS={"stack","seniority","role","misleading"}

def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_feedback_reasons (
        job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL, reasons TEXT NOT NULL)""")

def save(conn,job,rating,note,expected,reasons=None,reject=False):
    from applypilot import preferences,operations_review,availability
    from applypilot.apply import workflow,ledger
    workflow.setup(conn)
    operations_review.initialize(conn)
    preferences.initialize(conn)
    initialize(conn)
    conn.commit()
    if not isinstance(reasons,list) or any(not isinstance(r,str) or r not in REASONS for r in reasons):
        raise ValueError("Choose recognized feedback reasons")
    reasons=sorted(set(reasons))
    if rating not in (*preferences.RATINGS,"clear") or not isinstance(note,str) or len(note)>1000:
        raise ValueError("Invalid feedback")
    if reject and rating not in ("poor","irrelevant"):
        raise ValueError("Choose a negative rating to reject")
    conn.execute("BEGIN IMMEDIATE")
    try:
        job=workflow.job_for(conn,job["url"])
        if posting_hash(job)!=expected:
            raise ValueError("Posting changed; review again")
        if reject and (availability.closed(conn,job) or ledger.find_conflict(conn,job)):
            raise ValueError("Posting is closed or protected")
        if rating=="clear":
            from applypilot import duplicates
            members=duplicates.index(conn).members.get(job["url"],{job["url"]})
            conn.executemany("DELETE FROM jobgetter_match_feedback WHERE job_url=?",[(u,) for u in members])
            conn.executemany("DELETE FROM jobgetter_feedback_reasons WHERE job_url=?",[(u,) for u in members])
        else:
            conn.execute("""INSERT INTO jobgetter_match_feedback VALUES(?,?,?,?,?)
                ON CONFLICT(job_url) DO UPDATE SET posting_sha256=excluded.posting_sha256,
                rating=excluded.rating,note=excluded.note,changed_at=excluded.changed_at""",
                (job["url"],expected,rating,note.strip(),stamp()))
            conn.execute("""INSERT INTO jobgetter_feedback_reasons VALUES(?,?,?)
                ON CONFLICT(job_url) DO UPDATE SET posting_sha256=excluded.posting_sha256,reasons=excluded.reasons""",
                (job["url"],expected,json.dumps(reasons)))
        if reject:
            conn.execute("""INSERT INTO jobgetter_review_decisions VALUES(?,?,'dismiss',NULL,?)
                ON CONFLICT(job_url,posting_sha256) DO UPDATE SET decision='dismiss',until_day=NULL,changed_at=excluded.changed_at""",
                (job["url"],expected,stamp()))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

def reasons_for(conn):
    initialize(conn)
    return {(r["job_url"],r["posting_sha256"]):json.loads(r["reasons"]) for r in conn.execute("SELECT * FROM jobgetter_feedback_reasons")}

def snapshot(conn,model=None):
    from applypilot import preferences
    model=preferences.load(conn) if model is None else model
    examples=[]
    from applypilot import duplicates
    identity=duplicates.index(conn)
    seen=set()
    for row in conn.execute("""SELECT j.*,f.posting_sha256 AS feedback_hash
        FROM jobs j JOIN jobgetter_match_feedback f ON j.url=f.job_url ORDER BY f.changed_at DESC,j.url LIMIT 500"""):
        job=dict(row)
        feedback=model[0].get(job["url"])
        representative=identity.representative.get(job["url"],job["url"])
        if feedback and representative not in seen and posting_hash(job)==job["feedback_hash"]:
            seen.add(representative)
            examples.append({**{k:job.get(k) for k in ("url","title","site","location","salary","description")},**feedback,"terms":preferences.features(job)})
    return {"model":model,"examples":examples}

def relevant(data,jobs,limit=6):
    from applypilot.preferences import features
    ranked=[]
    for e in data["examples"]:
        # Never pass a posting's own earlier assessment as an example.
        matches=[i for i,j in enumerate(jobs) if j["url"]!=e["url"] and features(j)&e["terms"]]
        if matches:
            overlap=max(len(features(j)&e["terms"]) for i,j in enumerate(jobs) if i in matches)
            ranked.append((overlap,e,matches))
    ranked.sort(key=lambda x:-x[0])
    return [{"related_posting_ids":matches,"previous_title":e["title"],"rating":e["rating"],
             "reasons":[REASONS[r] for r in e.get("reasons",[]) if r in REASONS],
             "user_note":e["note"][:500]} for _,e,matches in ranked[:limit]]

def query_plan(cfg,data,attempt):
    """Every third cycle uses learned priorities; other cycles rotate all original queries.
    Only existing configured query strings go to external providers.
    """
    from applypilot.discovery.board_adapters import queries
    from applypilot.preferences import features
    terms=queries(cfg)
    if not data["examples"]:
        return cfg,attempt
    values=data["model"][1]
    def score(query):
        hits=[sum(values[t])/len(values[t]) for t in features({"title":query}) if len(values[t])>=2]
        return sum(hits)/len(hits) if hits else 0
    ordered=sorted(terms,key=lambda q:-score(q))
    if not any(score(q) for q in ordered):
        return cfg,attempt
    if attempt%3!=0:
        return cfg,max(1,attempt-attempt//3)
    return {**cfg,"queries":[{"query":q,"tier":1} for q in ordered]},1

def dismissed_hashes(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobgetter_review_decisions'").fetchone():
        return set()
    return {tuple(r) for r in conn.execute("SELECT job_url,posting_sha256 FROM jobgetter_review_decisions WHERE decision='dismiss'")}

def not_dismissed(jobs,conn):
    from applypilot import duplicates
    identity=duplicates.index(conn)
    return [j for j in jobs if not identity.blocked(j["url"])]

def summary(data,cfg):
    counts=Counter(r for e in data["examples"] for r in e.get("reasons",[]))
    plan,_=query_plan(cfg,data,3)
    from applypilot.discovery.board_adapters import queries
    return {"examples":len(data["examples"]),"reasons":[{"reason":REASONS[k],"count":v} for k,v in counts.most_common()],
            "preferred_query_order":queries(plan),"baseline_query_order":queries(cfg)}
