"""Private, candidate-attested career knowledge. No network or model writes.

Facts are independently versioned; approval is explicit, not external verification.
Only the current approved revision is usable as evidence. The original resume
and existing material bundles are never rewritten by this module.
"""
import json
import re
from datetime import datetime, timezone
from uuid import uuid4
from applypilot.materials_claims import canonical, sha, words, draft_claims, load_approval

KINDS=("direct","transferable","learning","unclassified")
CATEGORIES=("experience","skill","achievement","project","education","certification","other")
FIELDS={"statement":700,"context":240,"evidence":500}
MAX_FACTS=500


def now():
    return datetime.now(timezone.utc).isoformat()


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_career_revisions (
        fact_id TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL,
        content_json TEXT NOT NULL, source_json TEXT NOT NULL, changed_at TEXT NOT NULL,
        PRIMARY KEY(fact_id,revision))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_career_settings (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        local_only INTEGER NOT NULL CHECK(local_only IN (0,1)))""")
    conn.commit()


def current(conn):
    return [_row(row) for row in conn.execute("""SELECT r.* FROM jobgetter_career_revisions r
        JOIN (SELECT fact_id,MAX(revision) AS revision FROM jobgetter_career_revisions GROUP BY fact_id) latest
        ON r.fact_id=latest.fact_id AND r.revision=latest.revision ORDER BY r.fact_id""")]


def _row(row):
    return {"id":row["fact_id"],"revision":row["revision"],"status":row["status"],
            "content":json.loads(row["content_json"]),"source":json.loads(row["source_json"]),
            "changed_at":row["changed_at"]}


def snapshot(conn):
    initialize(conn)
    facts=current(conn)
    setting=conn.execute("SELECT local_only FROM jobgetter_career_settings WHERE singleton=1").fetchone()
    return {"facts":facts,"local_only":bool(setting and setting[0]),
            "revision":sha(canonical([facts,bool(setting and setting[0])]))}


def clean(content):
    if not isinstance(content,dict) or set(content)!=set(FIELDS)|{"kind","category"}:
        raise ValueError("Expected complete fact fields")
    result={}
    for k,maximum in FIELDS.items():
        value=content[k]
        if not isinstance(value,str) or len(value)>maximum:
            raise ValueError("Invalid or oversized "+k)
        result[k]=value.strip()
    if not result["statement"]:
        raise ValueError("Enter a factual statement")
    if content["kind"] not in KINDS or content["category"] not in CATEGORIES:
        raise ValueError("Choose a valid evidence type and category")
    return {**result,"kind":content["kind"],"category":content["category"]}


def _insert(conn,ident,revision,status,content,source):
    conn.execute("INSERT INTO jobgetter_career_revisions VALUES(?,?,?,?,?,?)",
                 (ident,revision,status,canonical(content).decode(),canonical(source).decode(),now()))


def save(conn,content,ident=None,expected=None,approve=False,retire=False):
    initialize(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        facts=current(conn)
        old=next((f for f in facts if f["id"]==ident),None)
        if ident is not None and (not old or type(expected) is not int or old["revision"]!=expected):
            raise ValueError("Career fact changed; reload before editing")
        if ident is None and (expected is not None or retire or len(facts)>=MAX_FACTS):
            raise ValueError("Invalid new fact or career library capacity reached")
        if approve and retire:
            raise ValueError("Choose one action")
        if retire:
            content=old["content"]
        else:
            content=clean(content)
        if approve and (content["kind"]=="unclassified" or not content["evidence"]):
            raise ValueError("Classify the experience and provide its factual basis before approving")
        status="retired" if retire else "approved" if approve else "draft"
        # A change to imported wording is a candidate-authored revision, not
        # a verbatim resume extraction. Keep the original provenance in history.
        source=old["source"] if old and old["content"]["statement"]==content["statement"] else {"type":"candidate_entry"}
        ident=ident or "F-"+uuid4().hex[:16]
        revision=old["revision"]+1 if old else 1
        _insert(conn,ident,revision,status,content,source)
        conn.commit()
        return {"id":ident,"revision":revision,"status":status}
    except BaseException:
        conn.rollback()
        raise


def history(conn,ident):
    initialize(conn)
    return [_row(row) for row in conn.execute(
        "SELECT * FROM jobgetter_career_revisions WHERE fact_id=? ORDER BY revision DESC",(ident,))]


def import_resume(conn,root):
    """Import exact, clearly delimited bullets as unclassified drafts only."""
    aid,text,_,_=load_approval(root)
    claims=draft_claims(text)
    initialize(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        facts=current(conn)
        # History prevents reimporting an edited or retired source bullet.
        seen=set()
        for row in conn.execute("SELECT source_json FROM jobgetter_career_revisions"):
            source=json.loads(row[0])
            if source.get("type")=="approved_resume":
                seen.add((source["approval_id"],source["line"]))
        statements={f["content"]["statement"] for f in facts}
        added=0
        for group in claims["groups"]:
            for claim in group["claims"]:
                key=(aid,claim["line"])
                statement=claim["text"].strip()
                if key in seen or statement in statements or len(statement)>FIELDS["statement"]:
                    continue
                if len(facts)+added>=MAX_FACTS:
                    break
                content={"statement":statement,"context":"","evidence":"Exact bullet from candidate-approved original resume; confirm context and meaning.",
                         "kind":"unclassified","category":"experience"}
                _insert(conn,"F-"+uuid4().hex[:16],1,"draft",content,
                        {"type":"approved_resume","approval_id":aid,"line":claim["line"]+1})
                # Source line numbers are one-based in stored provenance.
                statements.add(statement)
                added+=1
        conn.commit()
        return added
    except BaseException:
        conn.rollback()
        raise


def set_mode(conn,local_only,expected):
    if type(local_only) is not bool:
        raise ValueError("Choose an explicit scoring mode")
    initialize(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        facts=current(conn)
        row=conn.execute("SELECT local_only FROM jobgetter_career_settings WHERE singleton=1").fetchone()
        if expected!=sha(canonical([facts,bool(row and row[0])])):
            raise ValueError("Career settings changed; reload")
        conn.execute("INSERT INTO jobgetter_career_settings VALUES(1,?) ON CONFLICT(singleton) DO UPDATE SET local_only=excluded.local_only",(int(local_only),))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def approved_snapshot(conn):
    data=snapshot(conn)
    facts=[f for f in data["facts"] if f["status"]=="approved"]
    return {"facts":facts,"local_only":data["local_only"],
            "revision":sha(canonical(facts))}


def relevant(data,jobs,budget=9000):
    """Bounded selection with per-job coverage. No private evidence notes in prompts."""
    facts=data["facts"]
    targets=[words((j.get("title") or "")+" "+(j.get("full_description") or "")) for j in jobs]
    selected=[]
    used=set()
    size=2
    def add(f):
        nonlocal size
        if f["id"] in used:
            return
        c=f["content"]
        item={"id":f["id"],"revision":f["revision"],"statement":c["statement"],
              "context":c["context"],"kind":c["kind"],"category":c["category"]}
        cost=len(canonical(item))+1
        if size+cost<=budget:
            selected.append(item)
            used.add(f["id"])
            size+=cost
    ranked=[]
    for target in targets:
        ordered=sorted(facts,key=lambda f:(-len(words(f["content"]["statement"]+" "+f["content"]["context"])&target),f["id"]))
        ranked.append([f for f in ordered if words(f["content"]["statement"]+" "+f["content"]["context"])&target])
    # Round robin prevents one job's vocabulary from starving other jobs.
    for i in range(max((len(r) for r in ranked),default=0)):
        for r in ranked:
            if i<len(r):
                add(r[i])
    return selected
