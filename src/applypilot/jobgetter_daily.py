"""Daily launcher and interactive review console. Submission is always explicit."""
import argparse
import json
from pathlib import Path
import sys

from applypilot.config import load_env,load_search_config
from applypilot.database import init_db
from applypilot.jobgetter_router import enabled
from applypilot import operations,operations_budget as budget,operations_review as review
from applypilot.apply import workflow,ledger


def review_console():
    """Select a current queue item; re-read inventory after every action."""
    from applypilot.jobgetter_apply import main as apply_command
    from applypilot.apply.safe_routes import https_parts
    from applypilot.apply.workflow import safe_display
    import webbrowser
    opts=budget.settings()
    while True:
        conn=init_db()
        queue=review.queue(conn,opts["min_score"],opts["review_items"])
        print("\nJobGetter3000 review queue (no automatic submissions)")
        for i,j in enumerate(queue["jobs"],1):
            print(f"{i:3}. [{j['score']}] {safe_display(j['title'])} | {safe_display(j['site'])} | {safe_display(j['state'])}")
        holds=ledger.report(conn)["unresolved"]
        print("Enter item number, H for unresolved attempts, or Q to quit. Unresolved attempts: "+str(len(holds)))
        pick=input("> ").strip()
        if pick.casefold()=="q" or not pick:
            return 0
        if pick.casefold()=="h":
            for item in holds:
                print(item["id"]+" | "+item["state"]+" | "+safe_display(item["job_url"]))
            ident=input("Attempt ID to reconcile (blank to return): ").strip()
            selected=next((item for item in holds if item["id"]==ident),None)
            if selected and selected["state"] in ("uncertain","reserved_recovered"):
                outcome=input("After checking actual employer receipt, type applied or not-submitted: ").strip()
                if outcome in ("applied","not-submitted") and input("Confirm actual outcome (YES): ").strip()=="YES":
                    apply_command(["reconcile",ident,"--outcome",outcome,"--confirm"])
            elif selected:
                print("Interrupted reservations require explicit recovery after all other processes stop.")
            continue
        if not pick.isdigit() or not 1<=int(pick)<=len(queue["jobs"]):
            continue
        item=queue["jobs"][int(pick)-1]
        print(safe_display(item["title"])+" | "+safe_display(item["location"])+" | "+safe_display(item["salary"] or "salary not disclosed"))
        print(safe_display(item["reason"]))
        print("I inspect | S review and submit | O open posting manually | M record manual application | D dismiss | L defer | B back")
        action=input("> ").strip().casefold()
        if action in ("i","s"):
            apply_command(["inspect" if action=="i" else "submit","--url",item["url"],"--min-score",str(opts["min_score"])])
        elif action=="o":
            url=item.get("application_url") or item["url"]
            if https_parts(url):
                webbrowser.open(url)
        elif action=="m":
            if input("Type YES only if you actually submitted this application: ").strip()=="YES":
                apply_command(["record-manual","--url",item["url"],"--confirm"])
        elif action in ("d","l"):
            until=input("Defer until YYYY-MM-DD: ").strip() if action=="l" else None
            if input("Confirm this local queue decision (YES): ").strip()=="YES":
                try:
                    with budget.process_lock(operations.operation_root()/"operation.lock"):
                        review.decide(conn,item["url"],"dismiss" if action=="d" else "defer",until)
                except Exception as exc:
                    print("Decision not saved: "+type(exc).__name__)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("run")
    sub.add_parser("review")
    sub.add_parser("status")
    decision=sub.add_parser("decision")
    decision.add_argument("--url",required=True)
    decision.add_argument("--action",choices=("dismiss","defer","restore"),required=True)
    decision.add_argument("--until")
    args=parser.parse_args(argv)
    load_env()
    if not enabled():
        parser.error("Set JOBGETTER_ROUTING=1")
    try:
        if args.command=="run":
            report,path=operations.run()
            print("\nReport: "+str(path))
            print(json.dumps({"state":report["state"],"review":report["review"]["counts"],
                              "budgets":report["budgets"]},indent=2))
            return 0 if report["state"]=="complete" else 2
        if args.command=="review":
            if not sys.stdin.isatty():
                parser.error("Interactive review requires a terminal")
            return review_console()
        conn=init_db()
        with budget.process_lock(operations.operation_root()/"operation.lock"):
            budget.initialize(conn)
            if args.command=="decision":
                review.decide(conn,args.url,args.action,args.until)
                print("Local review decision saved")
            else:
                cfg=load_search_config()
                opts=budget.settings(cfg)
                report=operations.build_report(conn,"status",budget.day(),"snapshot",{},cfg,opts)
                print(json.dumps(report,indent=2,ensure_ascii=True))
        return 0
    except KeyboardInterrupt:
        print("\nInterrupted. Saved work and reserved budget are retained.")
        return 130
    except Exception as exc:
        print("JobGetter operation failed: "+type(exc).__name__)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
