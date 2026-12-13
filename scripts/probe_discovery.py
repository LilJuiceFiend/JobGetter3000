"""Bounded live discovery experiment: temporary database, no models or applications.

Run from an installed checkout. No real profile, environment file or secrets are read.
Counts are pre-model heuristics, not qualified jobs or confirmed vacancies.
"""
import argparse
import json
import os
import re
import tempfile
import time
from collections import Counter
from pathlib import Path

STACK = re.compile(r"(?<!\w)c#|(?<!\w)asp\.net\b|(?<!\w)\.net\b|\bdotnet\b", re.I)
DEV = re.compile(r"\b(?:software|developer|programmer|backend|back-end|full.stack|application|\.net)\b|c#", re.I)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--employers",type=int,default=16,choices=range(1,61),metavar="1-60")
    p.add_argument("--seconds",type=int,default=180,choices=range(30,601),metavar="30-600")
    p.add_argument("--include-dice",action="store_true")
    args=p.parse_args()
    with tempfile.TemporaryDirectory(prefix="jobgetter-public-probe-") as temp:
        os.environ["APPLYPILOT_DIR"]=temp
        os.environ["JOBGETTER_ROUTING"]="1"
        # No inherited keyed source configuration. This tool does not load dotenv.
        for key in ("USAJOBS_API_KEY","USAJOBS_EMAIL","ADZUNA_APP_ID","ADZUNA_APP_KEY"):
            os.environ.pop(key,None)
        import yaml
        from applypilot.database import init_db, close_connection
        from applypilot.discovery import registry
        from applypilot.discovery.scheduler import discover
        from applypilot.jobgetter_policy import Policy, assess, salary_band
        from applypilot.jobgetter_triage import triage
        from applypilot.apply.safe_routes import route_for

        cfg={"country":"USA","queries":[{"query":q,"tier":1} for q in
             ("C# developer",".NET developer","ASP.NET developer","software engineer")],
             "locations":[{"location":"Remote","remote":True},{"location":"Boise, ID","remote":False},
                          {"location":"Pocatello, ID","remote":False}],
             "jobgetter":{"salary_floor":100000,"salary_target":120000,
                 "local_places":["Boise, ID","Pocatello, ID"],"allow_jobspy":False,
                 "dice":args.include_dice,"approved_ats":[],"max_employers_per_run":args.employers,
                 "discovery_budget_seconds":args.seconds}}
        Path(temp,"searches.yaml").write_text(yaml.safe_dump(cfg),encoding="utf-8")
        policy=Policy.from_config(cfg)
        conn=init_db()
        try:
            start=time.monotonic()
            report=discover(cfg,conn)
            states=triage(conn,policy)
            by_source={}
            samples=[]
            totals=Counter()
            for row in conn.execute("SELECT * FROM jobs"):
                job=dict(row)
                source=job["site"]
                counts=by_source.setdefault(source,Counter())
                def count(key):
                    counts[key]+=1
                    totals[key]+=1
                count("stored")
                if job["jobgetter_state"] not in ("keep","review"):
                    continue
                count("active_unique")
                full=job.get("full_description") or ""
                if not full:
                    count("listing_only")
                    continue
                count("score_ready")
                if not DEV.search(job.get("title") or "") or not STACK.search((job.get("title") or "")+" "+full):
                    continue
                count("dotnet_signal")
                decision=assess(job,policy)
                if decision["location"] not in (9,10):
                    count("dotnet_location_needs_review")
                    continue
                count("dotnet_explicit_location")
                if salary_band(job.get("salary")) is None:
                    count("dotnet_salary_unknown")
                else:
                    count("dotnet_salary_disclosed")
                if route_for(job.get("application_url") or job["url"]):
                    count("dotnet_supported_route_shape")
                if len(samples)<20:
                    samples.append({k:job.get(k) for k in ("title","site","location","salary","url")})
            print("DISCOVERY_PROBE_RESULT="+json.dumps({
                "configuration":{"employer_cap":args.employers,"soft_seconds":args.seconds,"dice":args.include_dice},
                "elapsed_seconds":round(time.monotonic()-start,2),"discovery":report,"triage":states,
                "funnel":dict(totals),"by_source":{k:dict(v) for k,v in by_source.items()},
                "samples":samples,"coverage":registry.coverage(conn),
                "limitations":["one fresh run, not daily incremental yield","no model scoring or actual resume",
                    "stack mention is not evidence of eligibility","location and compensation require review",
                    "supported route shape is not verified form compatibility","no applications or paid calls"]
            },ensure_ascii=True))
            return 0 if report["succeeded"] else 2
        finally:
            close_connection()


if __name__=="__main__":
    raise SystemExit(main())
