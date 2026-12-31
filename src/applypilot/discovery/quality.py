"""Local quality signals, never a fit assessment or proof a posting is live."""
import re
from datetime import datetime,timezone,timedelta
from collections import defaultdict
from applypilot.jobgetter_policy import assess
from applypilot.jobgetter_triage import ACTIVE_SQL

GENERIC={"software","engineer","developer","senior","junior","mid","level","application","backend","full","stack","remote","lead","staff","principal","programmer","and","the","web"}
TOKEN=re.compile(r"c#|\.net\b|asp\.net\b|[a-z][a-z0-9+#.]{1,30}",re.I)

def technical_tokens(value):
    tokens=set(TOKEN.findall(str(value or "").lower()))
    if tokens & {"dotnet", ".net", "asp.net"}:
        tokens.add(".net")
    if tokens & {"csharp", "c#"} or re.search(r"\bc[ -]sharp\b",str(value or ""),re.I):
        tokens.add("c#")
    return tokens


def targeted_queries(cfg):
    """Prioritize explicit configured stack terms; retain every query and rotation."""
    queries=cfg.get("queries") or []
    stack={".net","c#","asp.net","blazor","azure","sql","typescript","react","angular",
           "java","python","golang","rust","kotlin","swift","node.js"}
    return {**cfg,"queries":sorted(queries,key=lambda q:
        not bool(technical_tokens(q.get("query","")) & stack))}


def terms(cfg):
    tokens=set()
    for q in cfg.get("queries",[]) or []:
        if isinstance(q,dict):
            tokens.update(technical_tokens(q.get("query","")))
    return tokens-GENERIC

def signals(job,cfg,policy,now=None,lifecycle_opts=None):
    now=now or datetime.now(timezone.utc)
    title=technical_tokens(job.get("title"))
    body=technical_tokens(job.get("full_description") or job.get("description"))
    wanted=cfg if isinstance(cfg,set) else terms(cfg)
    title_hits=sorted(wanted&title)
    body_hits=sorted((wanted&body)-set(title_hits))
    age=None
    try:
        discovered=datetime.fromisoformat(str(job.get("discovered_at") or "").replace("Z","+00:00"))
        if discovered.tzinfo is None:
            discovered=discovered.replace(tzinfo=timezone.utc)
        age=max(0,(now-discovered).days)
    except (ValueError,TypeError):
        pass
    match=assess(job,policy)
    # Bounded heuristics, never modify fit or reject because a keyword is absent.
    priority=3*min(3,len(title_hits))+min(3,len(body_hits))
    priority+=round((match["location"]+match["salary"])/10,1)
    from applypilot.lifecycle import freshness
    fresh=freshness(job,cfg if isinstance(cfg,dict) else None,now,opts=lifecycle_opts)
    priority+=fresh["adjustment"]
    return {"priority":priority,"title_hits":title_hits,"description_hits":body_hits,
            "discovered_days_ago":age,"freshness":fresh,"location_rating":match["location"],"salary_rating":match["salary"]}

def rank_pending(jobs,cfg,policy,feedback=None):
    now=datetime.now(timezone.utc)
    wanted=terms(cfg)
    from applypilot.preferences import rank
    from applypilot.lifecycle import settings
    opts=settings(cfg)
    return sorted(jobs,key=lambda j:(-(signals(j,wanted,policy,now,opts)["priority"]+(rank(j,feedback)["adjustment"] if feedback else 0)),
                                    -(datetime_key(j.get("discovered_at"))),j["url"]))

def datetime_key(value):
    try:
        dt=datetime.fromisoformat(str(value or "").replace("Z","+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError,TypeError,OverflowError,OSError):
        return 0

def source_yield(conn,min_score):
    """Inventory-based counts, not attribution of provider causality."""
    rows=conn.execute("""SELECT COALESCE(site,'Unknown') AS source, COUNT(*) AS known,
        SUM(CASE WHEN fit_score IS NOT NULL THEN 1 ELSE 0 END) AS scored,
        SUM(CASE WHEN fit_score>=? THEN 1 ELSE 0 END) AS matches,
        SUM(CASE WHEN fit_score IS NULL AND COALESCE(full_description,'')<>'' AND applied_at IS NULL AND """+ACTIVE_SQL+""" THEN 1 ELSE 0 END) AS pending,
        SUM(CASE WHEN COALESCE(full_description,'')='' AND applied_at IS NULL AND """+ACTIVE_SQL+""" THEN 1 ELSE 0 END) AS incomplete,
        SUM(CASE WHEN applied_at IS NOT NULL THEN 1 ELSE 0 END) AS applied
        FROM jobs GROUP BY 1 ORDER BY matches DESC,known DESC,source""",(min_score,)).fetchall()
    # Aggregate ATS tenants by provider so one board doesn't dominate the table.
    groups=defaultdict(lambda:dict.fromkeys(("known","scored","matches","pending","incomplete","applied"),0))
    for row in rows:
        group=groups[row["source"].split(":",1)[0]]
        for k in group:
            group[k]+=row[k] or 0
    return sorted([{"source":k,**v,"match_rate":round(100*v["matches"]/v["scored"],1) if v["scored"] else None} for k,v in groups.items()],key=lambda x:(-x["matches"],-x["known"],x["source"]))

def similar(conn,job,limit=5):
    """Use the same historical inventory matcher as the manual comparison dialog."""
    from applypilot.duplicates import search
    return search(conn,job["url"],None,limit)
