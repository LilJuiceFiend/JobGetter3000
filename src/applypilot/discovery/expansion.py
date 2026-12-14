"""Read-only discovery configuration. Never fetch an operator-supplied URL."""
import os
import time
from applypilot.discovery import registry

DOCS={
    "ashby":"https://developers.ashbyhq.com/docs/public-job-posting-api",
    "smartrecruiters":"https://developers.smartrecruiters.com/docs/posting-api",
    "workday":"https://www.workday.com/",
    "bamboohr":"https://www.bamboohr.com/",
    "recruitee":"https://recruitee.com/",
}
KEYED={
    "usajobs":("USAJOBS_API_KEY","USAJOBS_EMAIL"),
    "adzuna":("ADZUNA_APP_ID","ADZUNA_APP_KEY"),
}
KEY_DOCS={
    "usajobs":"https://developer.usajobs.gov/apirequest/index",
    "adzuna":"https://developer.adzuna.com/",
}
DIRECT={"greenhouse","lever","lever_eu"}

def authorized(cfg):
    opts=cfg.get("jobgetter",{})
    records=opts.get("employer_permissions",{})
    if not isinstance(records,dict):
        return set()
    return {(p,t) for p,group in records.items() if p in registry.OPTIONAL and isinstance(group,dict)
            for t,record in group.items() if registry.valid(p,t) and isinstance(record,dict)
            and isinstance(record.get("basis"),str) and len(record["basis"].strip())>=12
            and type(record.get("confirmed_at")) in (int,float) and record["confirmed_at"]>0}

def registration(cfg,url,name,confirmed,basis=""):
    if confirmed is not True or not isinstance(url,str) or len(url)>4000 or not isinstance(name,str) or len(name)>150:
        raise ValueError("Confirm a public career page")
    hit=registry.recognize(url.strip())
    if not hit:
        raise ValueError("Unrecognized public ATS URL")
    p,t=hit
    if not isinstance(basis,str) or len(basis)>1000:
        raise ValueError("Invalid permission basis")
    opts=cfg.setdefault("jobgetter",{})
    if p in registry.OPTIONAL and basis.strip():
        if len(basis.strip())<12:
            raise ValueError("Document access permission")
        opts.setdefault("employer_permissions",{}).setdefault(p,{})[t]={"basis":basis.strip(),"confirmed_at":time.time()}
    if opts.get("public_boards") is None:
        opts["public_boards"]=[]
    boards=opts["public_boards"]
    if not isinstance(boards,list):
        raise ValueError("Invalid employer list")
    if not any(x.get("provider")==p and x.get("token")==t for x in boards):
        boards.append({"provider":p,"token":t,"name":name.strip() or t})
    return p,t

def revoke(cfg,p,t):
    if p not in registry.OPTIONAL or not registry.valid(p,t):
        raise ValueError("Unknown optional source")
    opts=cfg.setdefault("jobgetter",{})
    opts.get("employer_permissions",{}).get(p,{}).pop(t,None)

def toggle_board(cfg,provider,enabled):
    if provider not in {*KEYED,"dice","remoteok","remotive","jobicy","jobseveryhour"} or type(enabled) is not bool:
        raise ValueError("Unknown feed")
    opts=cfg.setdefault("jobgetter",{})
    disabled=set(opts.get("disabled_boards") or [])
    if enabled:
        if provider in KEYED and not all(os.getenv(k) for k in KEYED[provider]):
            raise ValueError("Set API credentials first")
        disabled.discard(provider)
        if provider=="dice":
            opts["dice"]=True
        if provider in ("remoteok","remotive","jobicy"):
            if opts.get("public_job_feeds",True) is False:
                disabled.update({"remoteok","remotive","jobicy"}-{provider})
            opts["public_job_feeds"]=True
        if provider=="jobseveryhour":
            opts["jobseveryhour"]=True
    else:
        disabled.add(provider)
    opts["disabled_boards"]=sorted(disabled)

def save_queries(cfg,terms):
    if not isinstance(terms,list) or not 1<=len(terms)<=40:
        raise ValueError("Choose 1 to 40 search terms")
    clean=[]
    seen=set()
    for term in terms:
        if not isinstance(term,str) or not 1<=len(term.strip())<=100 or any(ord(c)<32 for c in term):
            raise ValueError("Invalid search term")
        term=term.strip()
        if term.casefold() not in seen:
            clean.append({"query":term,"tier":1})
            seen.add(term.casefold())
    cfg["queries"]=clean

def snapshot(conn,cfg):
    from applypilot.discovery.board_adapters import available_boards
    registry.initialize(conn)
    opts=cfg.get("jobgetter",{})
    permitted=authorized(cfg)
    enabled=available_boards(cfg)
    disabled=set(opts.get("disabled_ats") or [])
    if opts.get("workday",True) is False:
        disabled.add("workday")
    legacy=set(opts.get("approved_ats") or [])
    manual=opts.get("public_boards") or []
    employers=[]
    for item in manual:
        p,t=item["provider"],item["token"]
        row=conn.execute("SELECT last_status,last_success,next_due,new_total FROM discovery_sources WHERE provider=? AND token=?",(p,t)).fetchone()
        employers.append({"provider":p,"token":t,"name":item.get("name",t),
            "mode":"disabled" if p in disabled or opts.get("direct_feeds",True) is False else
                   "configured" if p in DIRECT or (p,t) in permitted or p in legacy&registry.OPTIONAL else
                   "permission_required" if p in registry.OPTIONAL else "recognition_only",
            "permission_recorded":(p,t) in permitted,"docs":DOCS.get(p),
            "last_status":row["last_status"] if row else None,"new_total":row["new_total"] if row else 0})
    return {"employers":employers,"legacy_provider_approvals":sorted(legacy&registry.OPTIONAL),
            "feeds":[{"name":p,"enabled":p in enabled,"credentials_ready":all(os.getenv(k) for k in KEYED.get(p,())),
                      "required_variables":list(KEYED.get(p,())),"docs":KEY_DOCS.get(p,registry.CATALOG[p][1])}
                     for p in ("dice","remoteok","remotive","jobicy","jobseveryhour","usajobs","adzuna")],
            "queries":[x["query"] for x in cfg.get("queries",[]) if isinstance(x,dict) and x.get("query")]}
