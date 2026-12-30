"""Conservative local comparison. Similarity is evidence, never an identity merge."""
import re
import unicodedata
from decimal import Decimal
from difflib import SequenceMatcher
from applypilot.jobgetter_policy import identity_keys,salary_band

def clean_company(value):
    if not isinstance(value,str):
        return None
    value=" ".join(value.split())[:240]
    return value if value.casefold() not in ("","nan","none","<na>","unknown","confidential","not disclosed","n/a") else None

def normalize(value):
    return " ".join(re.findall(r"c#|c\+\+|\.net\b|[a-z0-9]+",unicodedata.normalize("NFKC",str(value or "")).casefold()))

def employer(job):
    explicit=clean_company(job.get("company"))
    if explicit:
        return explicit,"Source company"
    site=str(job.get("site") or "")
    provider,sep,tenant=site.partition(":")
    if sep and provider in {"greenhouse","lever","lever_eu","ashby","bamboohr","recruitee","workday","smartrecruiters","icims"}:
        return tenant.split("/")[0],"ATS tenant (not verified company name)"
    from applypilot.apply.safe_routes import route_for
    route=route_for(job.get("application_url") or job.get("url"))
    if route:
        return route.tenant,"ATS tenant (not verified company name)"
    # Only explicitly labelled company fields from the stored listing, not a guess
    # based on names mentioned in prose.
    description=job.get("full_description") or job.get("description") or ""
    match=re.search(r"(?im)^\s*(?:company|employer|hiring company)\s*:\s*([^\n]{1,160})$",description[:12000])
    if match and clean_company(match[1]):
        return clean_company(match[1]),"Listing label"
    return None,"Unknown"

def employer_key(value):
    return re.sub(r"\s+","",re.sub(r"\b(?:incorporated|inc|llc|ltd|limited|corp|corporation)\b","",normalize(value))).strip()

def exact_company(value):
    value=normalize(value)
    return re.sub(r"(?:\s+(?:incorporated|inc|llc|ltd|limited|corp|corporation|llp|plc))+$","",value).strip()

def pay_key(value):
    """Comparable disclosed amounts only; never match 'competitive' or infer currency conversions."""
    text=str(value or "").strip().casefold()
    band=salary_band(text)
    if band:
        return ("annual",*band)
    m=re.fullmatch(r"(?:usd\s*|\$\s*)(\d+(?:\.\d+)?)(?:\s*(?:-|–|—|to)\s*(?:usd\s*|\$\s*)?(\d+(?:\.\d+)?))?\s*(?:/|per\s+)(?:hr|hour|hourly)",text)
    if m:
        low,high=Decimal(m[1]),Decimal(m[2]) if m[2] else None
        if 0<low<=1000 and (high is None or low<=high<=1000):
            return ("hourly",low,high)
    return None

def signature(job):
    company=exact_company(clean_company(job.get("company")))
    title=normalize(job.get("title"))
    pay=pay_key(job.get("salary"))
    return (company,title,pay) if company and title and pay else None

def conflicts(a,b):
    from applypilot.apply.safe_routes import route_for
    r1=route_for(a.get("application_url") or a.get("url"))
    r2=route_for(b.get("application_url") or b.get("url"))
    out=[]
    if r1 and r2 and r1.provider==r2.provider and r1.tenant.casefold()==r2.tenant.casefold() and r1.requisition.lower()!=r2.requisition.lower():
        out.append("Different requisition IDs on same employer ATS")
    l1,l2=normalize(a.get("location")),normalize(b.get("location"))
    def remote(l):
        return bool(re.search(r"\b(remote|wfh|work from home)\b",l)) and not re.search(r"\b(hybrid|onsite|on site|in office)\b",l)
    from applypilot.jobgetter_policy import FOREIGN, US
    incompatible_country = bool(FOREIGN.search(l1) and US.search(l2) or FOREIGN.search(l2) and US.search(l1))
    if l1 and l2 and l1!=l2 and (incompatible_country or not (remote(l1) and remote(l2))):
        out.append("Different or incompatible location wording")
    return out

def exact_metadata(a,b):
    return bool(signature(a) and signature(a)==signature(b) and not conflicts(a,b))

def compare(a,b):
    reasons=[]
    warnings=[]
    from applypilot.apply.safe_routes import application_keys
    exact=bool(application_keys(a)&application_keys(b))
    t1,t2=normalize(a.get("title")),normalize(b.get("title"))
    words1,words2=set(t1.split()),set(t2.split())
    overlap=len(words1&words2)/max(1,len(words1|words2))
    ratio=max(overlap,SequenceMatcher(None,t1,t2,autojunk=False).ratio()) if t1 and t2 else 0
    score=0
    if exact:
        reasons.append("Same canonical posting URL")
        score+=100
    if ratio>=.95:
        score+=35;reasons.append("Same or nearly identical title")
    elif ratio>=.68:
        score+=24;reasons.append("Similar title")
    c1,basis1=employer(a);c2,basis2=employer(b)
    k1,k2=employer_key(c1),employer_key(c2)
    same_company=bool(k1 and k2 and k1==k2)
    if same_company:
        score+=35;reasons.append("Matching employer or ATS tenant")
    elif k1 and k2:
        score-=20;warnings.append("Different reported employers or tenants")
    else:
        warnings.append("Employer unknown on one or both listings")
    p1,p2=salary_band(a.get("salary")),salary_band(b.get("salary"))
    if pay_key(a.get("salary")) and pay_key(a.get("salary"))==pay_key(b.get("salary")):
        score+=12;reasons.append("Same advertised pay")
    elif p1 and p2 and p1[1] is not None and p2[1] is not None:
        if max(p1[0],p2[0])<=min(p1[1],p2[1]):
            score+=8;reasons.append("Overlapping annual pay")
        else:
            score-=8;warnings.append("Different annual pay ranges")
    l1,l2=normalize(a.get("location")),normalize(b.get("location"))
    if l1 and l2 and l1==l2:
        score+=8;reasons.append("Same location")
    elif l1 and l2 and "remote" in l1.split() and "remote" in l2.split():
        score+=3;reasons.append("Both mention remote")
    if not exact and ratio<.50 and not same_company:
        return {"similarity":min(99,max(0,score)),"confidence":min(99,max(0,score)),"automatic_duplicate":False,"reasons":reasons,"warnings":warnings,
                "company":c2,"company_basis":basis2,"source_company":c1,"source_company_basis":basis1,"suggested":False}
    d1,d2=normalize((a.get("full_description") or a.get("description") or "")[:12000]),normalize((b.get("full_description") or b.get("description") or "")[:12000])
    # Compare word shingles to recognize cross-board copies without expensive text alignment.
    def shingles(d):
        w=d.split()
        return set(zip(w,w[1:],w[2:],w[3:]))
    if len(d1)>300 and len(d2)>300:
        s1,s2=shingles(d1),shingles(d2)
        similarity=len(s1&s2)/max(1,len(s1|s2))
        if similarity>=.70:
            score+=30;reasons.append("Highly similar listing text")
        elif similarity>=.35:
            score+=12;reasons.append("Some matching listing text")
    contradictions=conflicts(a,b)
    warnings.extend(contradictions)
    if contradictions:
        score-=25
    metadata=exact_metadata(a,b)
    confidence=100 if exact or metadata else min(99,max(0,score))
    if not contradictions and same_company and t1 and t1==t2 and not exact and not metadata:
        if p1 and p2 and p1[1] is not None and p2[1] is not None and max(p1[0],p2[0])<=min(p1[1],p2[1]):
            confidence=95
        elif not pay_key(a.get("salary")) or not pay_key(b.get("salary")):
            confidence=85
    if metadata:
        reasons.append("Exact normalized company, role and disclosed pay")
    return {"similarity":confidence,"confidence":confidence,"automatic_duplicate":metadata,
            "reasons":reasons,"warnings":warnings,
            "company":c2,"company_basis":basis2,"source_company":c1,"source_company_basis":basis1,
            "suggested":exact or metadata or (ratio>=.68 and score>=24) or (same_company and score>=55)}

def table_exists(conn,name):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())

def history(conn):
    decisions={}
    older_rejections=set()
    if table_exists(conn,"jobgetter_review_decisions"):
        for r in conn.execute("SELECT job_url,posting_sha256,decision FROM jobgetter_review_decisions"):
            decisions[(r[0],r[1])]=r[2]
            if r[2]=="dismiss":
                older_rejections.add(r[0])
    closed=set()
    if table_exists(conn,"jobgetter_closed_postings"):
        closed={r[0] for r in conn.execute("SELECT job_url FROM jobgetter_closed_postings")}
    attempts={}
    if table_exists(conn,"jobgetter_application_attempts"):
        for r in conn.execute("SELECT job_url,state FROM jobgetter_application_attempts ORDER BY updated_at"):
            attempts[r[0]]=r[1]
    outcomes={}
    if table_exists(conn,"jobgetter_handoff_events"):
        for r in conn.execute("SELECT job_url,state FROM jobgetter_handoff_events ORDER BY id"):
            outcomes[r[0]]=r[1]
    return decisions,closed,attempts,outcomes,older_rejections

def status(job,data):
    from applypilot.materials import posting_hash
    decisions,closed,attempts,outcomes,older_rejections=data
    url=job["url"]
    labels=[]
    if job.get("applied_at") or job.get("apply_status") in ("applied","submitted") or attempts.get(url) in ("submitted","manual_applied"):
        labels.append("Already applied")
    if attempts.get(url) in ("reserved","submitting","uncertain","reserved_recovered"):
        labels.append("Application held: "+attempts[url])
    if outcomes.get(url):
        labels.append(outcomes[url].replace("_"," ").capitalize())
    if job.get("archived_at"):
        labels.append("Archived")
    if url in closed or job.get("jobgetter_state")=="closed":
        labels.append("Posting closed")
    decision=decisions.get((url,posting_hash(job)))
    if decision=="dismiss":
        labels.append("Previously rejected by you")
    elif decision=="defer":
        labels.append("Deferred")
    elif decision=="approve":
        labels.append("Approved")
    if decision!="dismiss" and url in older_rejections:
        labels.append("Earlier posting version rejected")
    if job.get("jobgetter_state")=="reject":
        labels.append("Filtered by eligibility")
    if job.get("jobgetter_state")=="duplicate":
        labels.append("Duplicate")
    return labels or ["Stored posting"]
