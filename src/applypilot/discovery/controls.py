"""Local discovery control data. No network requests or credential exposure."""
from importlib.util import find_spec
from importlib.metadata import version,PackageNotFoundError
import time
from urllib.parse import urlsplit
from applypilot.discovery import registry
from applypilot.discovery.board_adapters import JOBSPY, available_boards, permitted_jobspy

RULES={
    "indeed":"https://www.indeed.com/legal",
    "linkedin":"https://www.linkedin.com/legal/user-agreement",
    "glassdoor":"https://www.glassdoor.com/about/terms/",
    "zip_recruiter":"https://www.ziprecruiter.com/legal/terms-of-use",
    "google":"https://policies.google.com/terms",
}

def status(conn,cfg):
    registry.initialize(conn)
    opts=cfg.get("jobgetter",{})
    permissions=opts.get("jobspy_permissions",{})
    enabled=available_boards(cfg)
    allowed=permitted_jobspy(cfg)
    try:
        installed=find_spec("jobspy") is not None
        installed_version=version("python-jobspy") if installed else None
    except (ValueError,ImportError,PackageNotFoundError):
        installed,installed_version=False,None
    now=time.time()
    sources=[]
    for name in sorted(JOBSPY):
        row=conn.execute("""SELECT last_status,last_attempt,last_success,new_total,next_due
            FROM discovery_sources WHERE provider=? AND token='default'""",(name,)).fetchone()
        pause=conn.execute("SELECT until FROM discovery_provider_pause WHERE provider=?",(name,)).fetchone()
        record=permissions.get(name) if isinstance(permissions,dict) else None
        reason=record.get("basis","") if isinstance(record,dict) else ""
        sources.append({"name":name,"rules":RULES[name],"website":registry.CATALOG[name][1],
            "enabled":name in enabled,"permission_recorded":name in allowed,"basis":reason,
            "paused_until":pause[0] if pause and pause[0]>now else None,
            **(dict(row) if row else {"last_status":None,"last_attempt":None,"last_success":None,"new_total":0,"next_due":None})})
    from applypilot.discovery.expansion import snapshot
    return {"expansion":snapshot(conn,cfg),"installed":installed,"version":installed_version,"sources":sources,
            "legacy_opt_in":bool(opts.get("allow_jobspy")) and not bool(allowed),
            "manual_sources": [{"name":name,"website":entry[1]} for name,entry in sorted(registry.CATALOG.items())]}

def configure(cfg,source,enabled,basis,confirmed):
    if source not in JOBSPY or type(enabled) is not bool or confirmed is not True:
        raise ValueError("Confirm a known JobSpy source")
    if not isinstance(basis,str) or len(basis)>1000:
        raise ValueError("Invalid permission basis")
    if enabled and len(basis.strip())<12:
        raise ValueError("Document the actual permission for automated access")
    opts=cfg.setdefault("jobgetter",{})
    permissions=opts.setdefault("jobspy_permissions",{})
    if not isinstance(permissions,dict):
        raise ValueError("Invalid permission configuration")
    if enabled:
        permissions[source]={"basis":basis.strip(),"confirmed_at":time.time()}
    else:
        permissions.pop(source,None)
    configured=cfg.get("boards",cfg.get("sites",["indeed","google"])) or []
    if not isinstance(configured,list) or not all(isinstance(x,str) for x in configured):
        raise ValueError("Invalid board configuration")
    boards=set(configured)
    if enabled:
        boards.add(source)
        opts["jobspy"]=True
        opts["disabled_boards"]=[x for x in (opts.get("disabled_boards") or []) if x!=source]
    else:
        boards.discard(source)
    cfg["boards"]=sorted(boards)
    opts["allow_jobspy"]=bool(permissions)
    return cfg

def import_posting(conn,body,policy=None):
    from applypilot.discovery.public_ats import store_feed
    from applypilot.jobgetter_policy import load_policy
    if body.get("confirmed") is not True or type(body.get("full")) is not bool:
        raise ValueError("Review and confirm the supplied posting")
    source=body.get("source")
    if source not in registry.CATALOG:
        raise ValueError("Unknown source")
    values={}
    for name,maximum in (("url",4000),("application_url",4000),("title",300),
                         ("location",300),("salary",200),("description",60000)):
        value=body.get(name,"")
        if not isinstance(value,str) or len(value)>maximum:
            raise ValueError("Invalid posting field")
        values[name]=value.strip()
    if not values["title"] or not values["url"]:
        raise ValueError("Title and link required")
    for key in ("url","application_url"):
        if not values[key]:
            continue
        p=urlsplit(values[key])
        if p.scheme!="https" or not p.hostname or p.username or p.password or p.port not in (443,None):
            raise ValueError("Use a public HTTPS posting link")
    if body["full"] and len(values["description"])<=200:
        raise ValueError("Full descriptions must be longer than 200 characters")
    job={"url":values["url"],"application_url":values["application_url"] or values["url"],
         "title":values["title"],"location":values["location"] or None,"salary":values["salary"] or None,
         "site":source,"full_description":values["description"],"description_is_excerpt":not body["full"],
         "listing_only":True}
    registry.initialize(conn)
    stats=store_feed(conn,[job],policy or load_policy())
    if stats["new"] or stats["existing"]:
        for url in (job["url"],job["application_url"]):
            registry.register_url(conn,url,"candidate-imported posting")
        conn.commit()
    return stats
