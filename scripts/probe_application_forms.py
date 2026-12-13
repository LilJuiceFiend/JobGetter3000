"""Public read-only ATS compatibility experiment. No candidate data or writes.

Use exact observed public job URLs. No sign-ins, credentials, uploads, filling,
submission clicks, access-control workarounds, model calls, or retries.
A blocked/unsupported form remains manual. A GET result is not permission to apply.
"""
import argparse
import json
import tempfile
from pathlib import Path
from collections import Counter

import httpx
from applypilot.apply.safe_routes import route_for, current_posting
from applypilot.apply.native_browser import NativeBrowser, build_plan
from applypilot.jobgetter_policy import Policy

SAMPLE=(
    "https://job-boards.greenhouse.io/centralreach/jobs/4435013009",
    "https://job-boards.greenhouse.io/netdocuments/jobs/5419946008",
    "https://jobs.lever.co/aerostrat/2e063426-3782-481f-bee0-3f04c8d7b8a9",
    "https://jobs.lever.co/bhg-inc/b41f1c59-1ddb-48d2-a15e-232324535615",
)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("urls",nargs="*",default=list(SAMPLE))
    args=parser.parse_args()
    if len(args.urls)>8:
        parser.error("At most 8 exact public ATS URLs")
    paused=set()
    reports=[]
    with tempfile.TemporaryDirectory() as temp,httpx.Client(timeout=20,follow_redirects=False,trust_env=False) as client:
        # Synthetic local planning inputs. Never transmitted or attached.
        root=Path(temp)
        cover=root/"cover.txt"
        cover.write_text("Synthetic local planning fixture.",encoding="utf-8")
        bundle={"paths":{"resume.pdf":root/"unused.pdf","cover.pdf":root/"unused-cover.pdf","cover.txt":cover}}
        for url in args.urls:
            route=route_for(url)
            if route is None:
                parser.error("Only exact Greenhouse or Lever job URLs supported")
            report={"url":route.posting_url,"provider":route.provider}
            reports.append(report)
            if route.provider in paused:
                report["status"]="provider_paused"
                continue
            try:
                live,decision,_=current_posting(client,route,{},Policy(100000,120000,("Boise, ID","Pocatello, ID")),allow_title_change=True)
                report["title"]=live["title"]
                report["live_posting"]="verified"
                report["policy"]=decision["state"]
            except httpx.HTTPStatusError as exc:
                report["status"]="posting_http_"+str(exc.response.status_code)
                if exc.response.status_code in (403,429):
                    paused.add(route.provider)
                continue
            except Exception as exc:
                report["status"]="posting_"+type(exc).__name__
                continue
            try:
                with NativeBrowser(route,headless=True) as browser:
                    page=browser.inspect()
                    answer_data={"facts":{},"job_answers":{},"approved_routes":[]}
                    plan=build_plan(page,route,answer_data,bundle)
                    report.update(status="inspected",forms=len(page["forms"]),
                        visible_upload_forms=sum(bool(f["visible"] and any(x["type"]=="file" for x in f["fields"])) for f in page["forms"]),
                        challenges=bool(page["challenge"]),frames=page["frameCount"],
                        blockers=plan["blockers"],recognized_fields=len(plan["operations"]),
                        post_count=browser.post_count)
                    assert browser.post_count==0
                    if page["challenge"] or any("access restriction" in b for b in plan["blockers"]):
                        paused.add(route.provider)
            except Exception as exc:
                report["status"]="inspection_"+type(exc).__name__
                paused.add(route.provider)
    print("APPLICATION_FORM_PROBE="+json.dumps({"reports":reports,"counts":dict(Counter(r["status"] for r in reports)),
        "limitations":["public read-only sample","no real answers or documents","no filling or submission",
                       "does not establish permission to automate","not a representative daily sample"]},ensure_ascii=True))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
