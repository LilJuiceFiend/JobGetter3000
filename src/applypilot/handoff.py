"""Local manual application handoff. Never submits, reserves or infers answers."""
import re
import os
import webbrowser
from pathlib import Path
from applypilot.materials import posting_hash,latest_valid
from applypilot.materials_claims import sha,atomic_write
from applypilot.apply.safe_routes import https_parts,route_for
from applypilot.operations_budget import stamp

def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_handoff_events (
        id INTEGER PRIMARY KEY, job_url TEXT NOT NULL, posting_sha256 TEXT NOT NULL,
        state TEXT NOT NULL, note TEXT NOT NULL, at TEXT NOT NULL)""")

def current(conn):
    initialize(conn)
    return {r["job_url"]:dict(r) for r in conn.execute("""SELECT e.* FROM jobgetter_handoff_events e
        JOIN (SELECT job_url,MAX(id) AS id FROM jobgetter_handoff_events GROUP BY job_url) latest ON e.id=latest.id""")}

def history(conn):
    initialize(conn)
    return [dict(r) for r in conn.execute("""SELECT e.*,j.title FROM jobgetter_handoff_events e
        JOIN jobs j ON j.url=e.job_url ORDER BY e.id DESC LIMIT 500""")]

def safe_name(value,default):
    # Prefix avoids Windows reserved device names. Stable, bounded ASCII names.
    clean=re.sub(r"[^A-Za-z0-9 ._+-]+"," ",str(value or "")).strip(" .")
    return (clean[:45].rstrip(" .") or default)

def child(parent,name):
    path=parent/name
    if path.is_symlink() or (path.exists() and path.resolve().parent!=parent.resolve()):
        raise ValueError("Unsafe application workspace")
    path.mkdir(exist_ok=True)
    if path.resolve().parent!=parent.resolve():
        raise ValueError("Unsafe application workspace")
    return path

def exact_bundle(conn,root,job,bid):
    bundle=latest_valid(conn,root,job)
    if not bundle or bundle["bundle_id"]!=bid:
        raise ValueError("Documents changed; reopen job details")
    parent=(Path(root)/"bundles").resolve(strict=True)
    expected=(parent/bid).resolve(strict=True)
    if expected.parent!=parent or expected.name!=bid:
        raise ValueError("Invalid material folder")
    for path in bundle["paths"].values():
        if path.resolve(strict=True).parent!=expected:
            raise ValueError("Unexpected material path")
    return bundle

def reference(job,answer_root,policy):
    from applypilot.apply.approved_answers import load
    facts={}; specific={}
    try:
        _,answers=load(answer_root)
        facts=answers["facts"]
        route=route_for(job.get("application_url") or job["url"])
        if route:
            specific=answers["job_answers"].get(route.key,{})
    except (OSError,ValueError,KeyError):
        pass
    labels={"authorized_us":"Authorized to work in US","sponsorship_us":"Requires US sponsorship",
            "current_title":"Current title","linkedin":"LinkedIn","github":"GitHub","portfolio":"Portfolio"}
    rows=[]
    for key,label in labels.items():
        value=facts.get(key)
        rows.append({"question":label,"answer":("Yes" if value else "No") if type(value) is bool else value or "",
                     "basis":"Approved application answers" if value is not None else "Not approved; answer manually"})
    for key,label in (("salary_floor","Minimum salary preference (private)"),("salary_target","Target salary preference")):
        value=getattr(policy,key,None)
        rows.append({"question":label,"answer":f"${value:,} USD annually" if value else "",
                     "basis":"Current search preference, not employer-specific commitment" if value else "Not configured"})
    for label,value in specific.items():
        rows.append({"question":label,"answer":value,"basis":"Approved for this exact requisition"})
    rows.append({"question":"Why this position?","answer":"","basis":"Review tailored cover letter; answer personally"})
    return rows

def workspace(conn,root,job,bid,answer_root,policy):
    bundle=exact_bundle(conn,root,job,bid)
    base=Path(root).resolve(strict=True)
    applications=child(base,"Applications")
    # Site is the only reliable company-like field in the legacy database.
    group=child(applications,"Source - "+safe_name(job.get("site"),"Unknown"))
    folder=child(group,"Job - "+safe_name(job.get("title"),"Untitled")+" ["+sha(job["url"].encode())[:12]+"]")
    refs=reference(job,answer_root,policy)
    ref_bytes=("\n\n".join(r["question"]+": "+(r["answer"] or "REQUIRES YOUR ANSWER")+"\n"+r["basis"] for r in refs)+"\n").encode()
    # Reference changes get their own immutable version, without touching prior files.
    revision=child(folder,"Revision "+bid[:16]+"-"+sha(ref_bytes)[:10])
    files={"resume.pdf":bundle["paths"]["resume.pdf"].read_bytes(),
           "cover.txt":bundle["paths"]["cover.txt"].read_bytes(),
           "Job Description.txt":((job.get("title") or "")+"\n"+(job.get("application_url") or job["url"])+"\n\n"+(job.get("full_description") or "")).encode(),
           "Application Reference.txt":ref_bytes}
    for name in ("resume.pdf","cover.txt","cover.pdf"):
        if name in bundle["paths"]:
            data=bundle["paths"][name].read_bytes()
            if sha(data)!=bundle["manifest"]["files"][name]:
                raise ValueError("Document changed during handoff")
            files[name]=data
    for name,data in files.items():
        target=revision/name
        if target.is_symlink() or (target.exists() and (not target.is_file() or target.read_bytes()!=data)):
            raise ValueError("Workspace file was edited; original preserved")
    for name,data in files.items():
        target=revision/name
        if not target.exists():
            atomic_write(target,data)
    return revision,refs,bundle

def record(conn,job,expected,state,note=""):
    from applypilot import availability
    from applypilot.apply import ledger
    row=conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone()
    if not row:
        raise ValueError("Posting no longer exists")
    job=dict(row)
    if expected!=posting_hash(job) or state not in ("started","blocked","interview_requested","employer_rejected","offer_received","employer_response"):
        raise ValueError("Choose a current posting and outcome")
    if not isinstance(note,str) or len(note)>1000:
        raise ValueError("Invalid outcome note")
    if state in ("interview_requested","employer_rejected","offer_received","employer_response"):
        if not job.get("applied_at"):
            raise ValueError("Record actual application first")
    elif availability.inactive(conn,job) or ledger.find_conflict(conn,job) or job.get("jobgetter_state") in ("closed","duplicate","reject"):
        raise ValueError("Posting is closed or protected")
    initialize(conn)
    conn.execute("INSERT INTO jobgetter_handoff_events(job_url,posting_sha256,state,note,at) VALUES(?,?,?,?,?)",
                 (job["url"],expected,state,note.strip(),stamp()))
    conn.commit()

def open_folder(path):
    if hasattr(os,"startfile"):
        os.startfile(str(path))
        return "opened"
    return "path_only"

def begin(conn,root,job,expected,bid,answer_root,policy):
    from applypilot import operations_review as review,availability
    from applypilot.apply import ledger
    if expected!=posting_hash(job) or availability.inactive(conn,job) or ledger.find_conflict(conn,job):
        raise ValueError("Posting changed or protected")
    url=job.get("application_url") or job["url"]
    if not https_parts(url):
        raise ValueError("No valid HTTPS application URL")
    bundle=exact_bundle(conn,root,job,bid)
    if not review.approved(conn,job) or not review.documents_approved(conn,job,bundle):
        raise ValueError("Approve the current documents first")
    path,refs,_=workspace(conn,root,job,bid,answer_root,policy)
    record(conn,job,expected,"started")
    try:
        folder_status=open_folder(path)
    except OSError:
        folder_status="path_only"
    try:
        opened=bool(webbrowser.open(url))
    except (OSError,webbrowser.Error):
        opened=False
    return {"status":"application_started","path":str(path),"folder_status":folder_status,
            "browser_opened":opened,"url":url}
