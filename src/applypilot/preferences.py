"""Local, reversible job desirability feedback, separate from fit and eligibility.

No inference of qualifications, external calls or automatic decisions.
Explicit ratings and scoped reasons train a small, bounded ranking heuristic.
Free-text notes are available separately to local scoring as preference examples.
"""
from collections import defaultdict
import re

from applypilot.materials import posting_hash
from applypilot.materials_claims import words
from applypilot.operations_budget import stamp

RATINGS={"excellent":2,"good":1,"poor":-1,"irrelevant":-2}
GENERIC={"senior","junior","staff","principal","lead","engineer","engineering",
         "software","developer","development","manager","ii","iii","iv","remote",
         "full","stack","full-stack","backend","front","end","position","role"}


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_match_feedback (
        job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL,
        rating TEXT NOT NULL, note TEXT NOT NULL, changed_at TEXT NOT NULL)""")
    conn.commit()


def record(conn,job,rating,note="",expected_hash=None):
    if not isinstance(rating,str) or rating not in (*RATINGS,"clear"):
        raise ValueError("Unknown match rating")
    if not isinstance(note,str) or len(note)>1000:
        raise ValueError("Feedback note must be at most 1000 characters")
    digest=posting_hash(job)
    if expected_hash!=digest:
        raise ValueError("Posting changed; review again")
    initialize(conn)
    from applypilot.adaptive_feedback import initialize as init_reasons
    init_reasons(conn)
    conn.execute("DELETE FROM jobgetter_feedback_reasons WHERE job_url=?",(job["url"],))
    if rating=="clear":
        conn.execute("DELETE FROM jobgetter_match_feedback WHERE job_url=?",(job["url"],))
    else:
        conn.execute("""INSERT INTO jobgetter_match_feedback VALUES(?,?,?,?,?)
            ON CONFLICT(job_url) DO UPDATE SET posting_sha256=excluded.posting_sha256,
            rating=excluded.rating,note=excluded.note,changed_at=excluded.changed_at""",
            (job["url"],digest,rating,note.strip(),stamp()))
    conn.commit()


def features(job):
    # Use only title terms and exact source. No résumé text or inferred skills.
    title=job.get("title") or ""
    terms=words(title)-GENERIC
    # Distinguish meaningful role phrases without learning from generic tokens.
    terms.update(re.findall(r"\b(?:back[ -]?end|front[ -]?end|full[ -]?stack|devops|site reliability)\b",title.lower()))
    return terms


def load(conn):
    initialize(conn)
    from applypilot.adaptive_feedback import reasons_for,ROLE_REASONS
    reasons=reasons_for(conn)
    exact={}
    terms=defaultdict(list)
    sources=defaultdict(list)
    from applypilot import duplicates
    identity=duplicates.index(conn)
    seen=set()
    for row in conn.execute("""SELECT j.*, f.posting_sha256 AS feedback_hash,
        f.rating AS feedback_rating,f.note AS feedback_note
        FROM jobgetter_match_feedback f JOIN jobs j ON j.url=f.job_url
        ORDER BY f.changed_at DESC,j.url"""):
        job=dict(row)
        rating=job["feedback_rating"]
        if rating not in RATINGS or posting_hash(job)!=job["feedback_hash"]:
            continue
        selected=reasons.get((job["url"],job["feedback_hash"]),[])
        representative=identity.representative.get(job["url"],job["url"])
        if representative in seen:
            continue
        seen.add(representative)
        feedback={"rating":rating,"note":job["feedback_note"],"reasons":selected}
        for member in identity.members.get(job["url"],{job["url"]}):
            exact[member]=feedback
        # Salary/location/industry objections are not evidence against a technology or title.
        if rating in ("poor","irrelevant") and selected and not ROLE_REASONS.intersection(selected):
            continue
        for term in features(job):
            terms[term].append(RATINGS[rating])
        if job.get("site"):
            sources[job["site"]].append(RATINGS[rating])
    return exact,terms,sources


def rank(job,model):
    exact,terms,sources=model
    feedback=exact.get(job["url"])
    if feedback:
        adjustment=RATINGS[feedback["rating"]]
        reason="Your explicit rating"
    else:
        votes=[sum(terms[t])/len(terms[t]) for t in sorted(features(job)) if len(terms[t])>=2]
        source=sources.get(job.get("site"),[])
        role=0.5*sum(votes)/len(votes) if votes else 0
        origin=0.25*sum(source)/len(source) if len(source)>=3 else 0
        adjustment=round(max(-1.5,min(1.5,role+origin)),2)
        reason="Similar rated job titles and/or source" if adjustment else "Not enough preference evidence"
    return {"adjustment":adjustment,"reason":reason,"feedback":feedback,
            "priority":round((job.get("fit_score") or 0)+adjustment,2)}


def source_summary(model):
    return [{"site":site,"ratings":len(votes),"mean_rating":round(sum(votes)/len(votes),2)}
            for site,votes in sorted(model[2].items())]
