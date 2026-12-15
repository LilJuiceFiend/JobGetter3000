"""Local employment analytics. Count actual recorded applications, not starts."""
from datetime import datetime,timezone,timedelta
from collections import defaultdict,Counter
from statistics import median

OUTCOMES={"interview_requested","employer_rejected","offer_received","employer_response"}

def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_application_attribution (
        attempt_id TEXT PRIMARY KEY, job_url TEXT NOT NULL, source TEXT, title TEXT,
        fit_score INTEGER, bundle_id TEXT, material_mode TEXT, recorded_at TEXT NOT NULL)""")

def capture(conn,aid,url,at,bundle_id=None):
    """Inside submission transaction; never guess which material was used."""
    initialize(conn)
    row=conn.execute("SELECT site,title,fit_score FROM jobs WHERE url=?",(url,)).fetchone()
    if row is None:
        return
    mode=None
    if bundle_id:
        exists=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobgetter_materials'").fetchone()
        if exists:
            material=conn.execute("SELECT mode FROM jobgetter_materials WHERE job_url=? AND bundle_id=?",(url,bundle_id)).fetchone()
            if material:
                mode=material[0]
            else:
                bundle_id=None
        else:
            bundle_id=None
    conn.execute("""INSERT OR IGNORE INTO jobgetter_application_attribution VALUES(?,?,?,?,?,?,?,?)""",
                 (aid,url,row["site"],row["title"],row["fit_score"],bundle_id,mode,at))

def parse(value):
    try:
        dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError,TypeError):
        return None

def summarize(rows):
    total=len(rows)
    responded=sum(bool(r["outcomes"]) for r in rows)
    interviewed=sum("interview_requested" in r["outcomes"] for r in rows)
    rejected=sum("employer_rejected" in r["outcomes"] for r in rows)
    offered=sum("offer_received" in r["outcomes"] for r in rows)
    delays=[r["response_days"] for r in rows if r["response_days"] is not None]
    return {"applications":total,"responses":responded,"interviews":interviewed,
            "rejections":rejected,"offers":offered,"no_recorded_response":total-responded,
            "response_rate":round(100*responded/total,1) if total else None,
            "interview_rate":round(100*interviewed/total,1) if total else None,
            "median_response_days":round(median(delays),1) if delays else None}

def breakdown(rows,key):
    groups=defaultdict(list)
    for row in rows:
        groups[row[key]].append(row)
    return sorted([{"label":k,**summarize(v)} for k,v in groups.items()],
                  key=lambda r:(-r["applications"],r["label"]))

def report(conn,now=None):
    from applypilot.apply import ledger
    from applypilot import handoff
    ledger.initialize(conn)
    handoff.initialize(conn)
    initialize(conn)
    now=now or datetime.now().astimezone()
    if now.tzinfo is None:
        now=now.astimezone()
    today=now.date()
    outcomes=defaultdict(list)
    for row in conn.execute("SELECT job_url,state,at FROM jobgetter_handoff_events ORDER BY id"):
        if row["state"] in OUTCOMES:
            outcomes[row["job_url"]].append((row["state"],parse(row["at"])))
    attrs={}
    for row in conn.execute("""SELECT a.*,t.state FROM jobgetter_application_attribution a
        JOIN jobgetter_application_attempts t ON t.id=a.attempt_id
        WHERE t.state IN ('submitted','manual_applied') ORDER BY a.recorded_at,a.attempt_id"""):
        attrs.setdefault(row["job_url"],dict(row))
    rows=[]
    for job in conn.execute("SELECT url,applied_at FROM jobs WHERE applied_at IS NOT NULL"):
        applied=parse(job["applied_at"])
        if applied and applied>now:
            continue
        attr=attrs.get(job["url"],{})
        events=[(s,d) for s,d in outcomes[job["url"]] if d and d<=now and (not applied or d>=applied)]
        first=min((d for _,d in events),default=None)
        source=attr.get("source") or "Unknown (historical)"
        score=attr.get("fit_score")
        rows.append({"day":applied.astimezone(now.tzinfo).date() if applied else None,
                     "source":source.split(":",1)[0],
                     "fit":str(score)+"/10" if score is not None else "Unknown",
                     "role":attr.get("title") or "Unknown (historical)",
                     "material":attr.get("material_mode") or "Unknown / external",
                     "version":attr.get("bundle_id") or "Unknown / external",
                     "outcomes":{s for s,_ in events},
                     "response_days":(first-applied).total_seconds()/86400 if first and applied else None,
                     "attributed":bool(attr)})
    windows={}
    for length in (7,30,90,None):
        first=today-timedelta(days=length-1) if length else None
        subset=[r for r in rows if (first is None or (r["day"] is not None and first<=r["day"]<=today))]
        days=Counter(r["day"] for r in subset if r["day"] is not None)
        # Show the latest 30 days of volume even for longer cohorts.
        trend_start=today-timedelta(days=min(length or 30,30)-1)
        trend=[{"day":(trend_start+timedelta(days=i)).isoformat(),
                "applications":days[trend_start+timedelta(days=i)]} for i in range((today-trend_start).days+1)]
        windows[str(length or "all")]={**summarize(subset),"daily":trend,
            "by_source":breakdown(subset,"source"),"by_fit":breakdown(subset,"fit"),
            "by_material":breakdown(subset,"material"),"by_version":breakdown(subset,"version"),
            "by_role":breakdown(subset,"role"),
            "aged_14_days":summarize([r for r in subset if r["day"] is not None and r["day"]<=today-timedelta(days=14)]),
            "attributed":sum(r["attributed"] for r in subset),
            "unknown_dates":sum(r["day"] is None for r in subset)}
    return {"as_of":today.isoformat(),"today":sum(r["day"]==today for r in rows),
            "windows":windows,"basis":"Recorded applications; outcomes explicitly logged, not inbox monitoring"}
