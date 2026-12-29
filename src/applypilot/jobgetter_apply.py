"""Local application workflow CLI. Never automatically submits a queue."""
import argparse
import json
from pathlib import Path
import sys

from applypilot.config import load_env, load_profile
from applypilot.database import init_db
from applypilot.jobgetter_router import enabled
from applypilot.apply import approved_answers as answers, authority, ledger, workflow
from applypilot.apply.safe_routes import https_parts
from applypilot.materials_claims import atomic_write, canonical, read_json
from applypilot.materials import root_path


def _main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    commands.add_parser("draft-answers")
    approve=commands.add_parser("approve-answers")
    approve.add_argument("file",type=Path)
    approve.add_argument("--confirm",action="store_true")
    queue=commands.add_parser("queue")
    queue.add_argument("--min-score",type=int,choices=range(1,11),default=8)
    queue.add_argument("--limit",type=int,default=30)
    for name in ("inspect","submit","refresh"):
        cmd=commands.add_parser(name)
        cmd.add_argument("--url",required=True)
        if name!="refresh":
            cmd.add_argument("--min-score",type=int,choices=range(1,11),default=8)
            cmd.add_argument("--headless",action="store_true")
    commands.add_parser("status")
    commands.add_parser("submission-control")
    commands.add_parser("pause-submissions")
    resume=commands.add_parser("resume-submissions")
    resume.add_argument("--generation",type=int,required=True)
    resume.add_argument("--confirm",action="store_true")
    manual=commands.add_parser("record-manual")
    manual.add_argument("--url",required=True)
    manual.add_argument("--application-url")
    manual.add_argument("--confirm",action="store_true")
    recover=commands.add_parser("recover")
    recover.add_argument("--confirm-no-other-process",action="store_true")
    reconcile=commands.add_parser("reconcile")
    reconcile.add_argument("attempt_id")
    reconcile.add_argument("--outcome",required=True,choices=("applied","not-submitted"))
    reconcile.add_argument("--confirm",action="store_true")
    args=parser.parse_args(argv)
    load_env()
    if not enabled():
        parser.error("Set JOBGETTER_ROUTING=1 to use this isolated workflow")
    root=workflow.application_root()
    try:
        if args.command=="draft-answers":
            out=root/"draft-answers.json"
            if out.exists():
                parser.error("Draft exists; review or rename it first")
            atomic_write(out,canonical(answers.draft(load_profile())))
            print(json.dumps({"draft":str(out),"approved":False}))
            return 0
        if args.command=="approve-answers":
            if not args.confirm:
                parser.error("Review exact facts, job-specific answers and permitted routes; then use --confirm")
            print(json.dumps({"answer_approval_id":answers.approve(root,read_json(args.file))}))
            return 0
        conn=init_db()
        if args.command in ("submission-control","pause-submissions","resume-submissions"):
            authority.initialize(conn)
            conn.commit()
            if args.command=="submission-control":
                result=authority.status(conn)
            elif args.command=="pause-submissions":
                result=authority.set_paused(conn,True)
            else:
                if not args.confirm:
                    parser.error("Explicit confirmation is required to resume reviewed submissions")
                result=authority.set_paused(conn,False,args.generation)
            print(json.dumps(result,indent=2))
            return 0
        workflow.setup(conn)
        if args.command=="status":
            result=ledger.report(conn)
        elif args.command=="queue":
            if not 1<=args.limit<=500:
                parser.error("Limit must be 1–500")
            _,data=answers.load(root)
            result={"jobs":workflow.candidates(conn,root_path(),data,args.min_score,args.limit)}
        elif args.command in ("inspect","submit"):
            if args.command=="submit" and not sys.stdin.isatty():
                parser.error("Submission requires interactive human review in a terminal")
            result=workflow.inspect_or_submit(conn,args.url,live_submit=args.command=="submit",
                                              min_score=args.min_score,headless=args.headless)
        elif args.command=="refresh":
            _,data=answers.load(root)
            result=workflow.refresh(conn,args.url,data)
        elif args.command=="record-manual":
            if not args.confirm:
                parser.error("Use --confirm only if you actually submitted this application")
            if not https_parts(args.url) or (args.application_url and not https_parts(args.application_url)):
                parser.error("Exact HTTPS posting/application URL required")
            rows=conn.execute("SELECT * FROM jobs WHERE url=? OR application_url=? LIMIT 2",
                              (args.url,args.url)).fetchall()
            if len(rows)>1:
                parser.error("Ambiguous URL; use exact stored posting URL")
            job=dict(rows[0]) if rows else {"url":args.url,"application_url":args.application_url}
            if rows and args.application_url and args.application_url!=job.get("application_url"):
                parser.error("Provided application URL conflicts with stored job")
            result={"status":"manual_applied","attempt_id":ledger.manual_applied(conn,job)}
        elif args.command=="recover":
            if not args.confirm_no_other_process:
                parser.error("Verify no application process is active before recovering")
            result={"recovered":ledger.recover(conn)}
        else:
            if not args.confirm:
                parser.error("Confirm actual external outcome before reconciliation")
            target="manual_applied" if args.outcome=="applied" else "confirmed_not_submitted"
            ledger.transition(conn,args.attempt_id,target,reason="user reconciled outcome",
                              evidence="user_attestation")
            result={"attempt_id":args.attempt_id,"status":target}
        print(json.dumps(result,indent=2,ensure_ascii=True))
        return int(result.get("status") in ("uncertain","review_required"))
    except Exception as exc:
        # Known validation messages are controlled; never dump HTTP/Playwright
        # exception content which can contain credentials, paths, or form values.
        print(json.dumps({"status":"review_required","reason":str(exc) if type(exc) is ValueError else type(exc).__name__}))
        return 1


def main(argv=None):
    from applypilot.operations import operation_root
    from applypilot.operations_budget import process_lock
    load_env()
    args=list(sys.argv[1:] if argv is None else argv)
    if not enabled() or (args and args[0] in ("submission-control","pause-submissions","resume-submissions")):
        return _main(args)
    try:
        with process_lock(operation_root()/"operation.lock"):
            return _main(argv)
    except RuntimeError:
        print("Another JobGetter operation is active; no application attempted.")
        return 1


if __name__=="__main__":
    raise SystemExit(main())
