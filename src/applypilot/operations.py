"""JobGetter3000 one-run orchestration. No submission or credential prompts."""
from pathlib import Path
import logging

from applypilot import operations_budget as budget, operations_review as review
from applypilot.apply import ledger
from applypilot.config import APP_DIR, load_search_config
from applypilot.database import init_db,get_stats
from applypilot.discovery import registry
from applypilot.jobgetter_triage import triage
from applypilot.materials import run_materials,root_path
from applypilot.materials_claims import load_approval

log=logging.getLogger(__name__)


def operation_root():
    return APP_DIR/"jobgetter-private"/"operations"


def default_stages(conn,cfg,opts,stop_requested=lambda:False,progress=lambda:None):
    from applypilot.discovery.scheduler import discover
    from applypilot.operations_enrichment import enrich
    from applypilot.scoring.scorer import run_scoring
    def discovery(n):
        r=discover(cfg,conn,stop_requested=stop_requested,progress=progress)
        return {"actual":int(bool(r["attempted"])),"errors":r["errors"],
                "attempted":r["attempted"],"succeeded":r["succeeded"],"new":r["new"],"filtered":r["filtered"],
                "existing":r["existing"],"elapsed_seconds":r["elapsed_seconds"],
                "source_schedule":r["source_schedule"],"no_work_reason":r.get("no_work_reason")}
    def verification(n):
        from applypilot.listing_verification import process
        return process(conn,cfg,n,stop_requested=stop_requested,progress=progress)
    def enrichment(n):
        triage(conn,cfg=cfg)
        r=enrich(conn,n,stop_requested=stop_requested,progress=progress,cfg=cfg)
        if not r.get("attempted"):
            r["no_work_reason"]=("stopped_before_work" if stop_requested() else
                "enrichment_retry_or_provider_hold" if any(r.get(k) for k in ("retry_deferred","provider_paused","provider_disabled")) else
                "no_supported_description_routes" if r.get("manual_only") else "no_enrichment_ready_jobs")
        return r
    def scoring(n):
        r=run_scoring(limit=n,stop_requested=stop_requested,progress=progress)
        return {**r,"actual":r["scored"]+r["errors"],"no_work_reason":("stopped_before_work" if stop_requested() else "scoring_retry_deferred" if r.get("retry_deferred") else "no_score_ready_jobs") if not (r["scored"]+r["errors"]) else None}
    def materials(n):
        review.initialize(conn)
        ledger.initialize(conn)
        from applypilot.materials import posting_hash
        def allowed(job):
            from applypilot.availability import inactive
            if inactive(conn,job) or ledger.find_conflict(conn,job):
                return False
            row=conn.execute("SELECT decision,until_day FROM jobgetter_review_decisions WHERE job_url=? AND posting_sha256=?",
                             (job["url"],posting_hash(job))).fetchone()
            return bool(row and row["decision"]=="approve")
        r=run_materials(opts["min_score"],n,conn,job_filter=allowed,
                        manual_approval=lambda job:review.approved(conn,job),stop_requested=stop_requested,progress=progress,creative=True)
        return {**r,"actual":r["approved"]+r["errors"]+r["failed"],"no_work_reason":"no_approved_material_work" if not (r["approved"]+r["errors"]+r["failed"]) else None}
    return {"verification_jobs":verification,"discovery_runs":discovery,"enrichment_jobs":enrichment,"scoring_jobs":scoring,"material_jobs":materials}


def build_report(conn,run_id,date,state,stages,cfg,opts,material_root=None,answer_root=None,*,sweep_inventory=True):
    registry.initialize(conn)
    ledger.initialize(conn)
    from applypilot.discovery.expansion import authorized
    discovery_opts=cfg.get("jobgetter",{})
    disabled=set(discovery_opts.get("disabled_ats") or [])
    if discovery_opts.get("workday",True) is False:
        disabled.add("workday")
    if discovery_opts.get("direct_feeds",True) is False:
        disabled.update(registry.PLATFORMS)
    coverage=registry.coverage(conn,discovery_opts.get("approved_ats",[]),authorized=authorized(cfg),disabled=disabled)
    # Registry coverage may include recognizable sources which are not enabled.
    # Keep actual attempted/successful counters distinct from candidates.
    last=conn.execute("SELECT report FROM discovery_runs WHERE ended IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    if last:
        import json
        coverage["latest_discovery_run"]=json.loads(last[0])
    from applypilot.lifecycle import sweep
    if sweep_inventory:
        sweep(conn,cfg)
    stats=get_stats(conn)
    from applypilot.discovery.quality import source_yield
    coverage["inventory_yield"]=source_yield(conn,opts["min_score"])
    coverage["match_threshold"]=opts["min_score"]
    from applypilot.employment_analytics import report as employment_report
    from applypilot.scoring.retry import count_deferred
    activity=budget.scoring_activity(conn,date)
    activity["retry_deferred"]=count_deferred(conn)
    return {"employment":employment_report(conn),"run_id":run_id,"day":date,"state":state,"generated_at":budget.stamp(),
            "stages":stages,"budgets":budget.usage(conn,cfg,date),
            "scoring_activity":activity,
            "inventory":{k:stats.get(k,0) for k in ("total","with_description","scored","pending_detail","unscored","score_ready","needs_description","excluded_unscored","applied","material_records","legacy_tailored")},
            "review":review.queue(conn,opts["min_score"],opts["review_items"],material_root,answer_root,cfg=cfg),
            "applications":ledger.report(conn),"discovery":coverage,
            "application_execution":"never performed by daily runner"}


def run(conn=None,cfg=None,directory=None,stages=None,material_root=None,answer_root=None,notify=print,stop_requested=lambda:False,progress=lambda:None,materials_only=False,scoring_only=False,discovery_only=False,stage_order=None,stage_caps=None,operation_kind=None,sweep_inventory=True):
    from applypilot.jobgetter_router import enabled
    if not enabled():
        raise ValueError("Set JOBGETTER_ROUTING=1")
    cfg=cfg if cfg is not None else load_search_config()
    opts=budget.settings(cfg)
    all_stages=("discovery_runs","verification_jobs","enrichment_jobs","scoring_jobs","material_jobs")
    if stage_order is not None:
        if not stage_order or len(set(stage_order))!=len(stage_order) or not set(stage_order)<=set(all_stages):
            raise ValueError("Invalid stage order")
        if materials_only or scoring_only or discovery_only:
            raise ValueError("Conflicting stage selection")
    if stage_caps is not None and (not set(stage_caps)<=set(all_stages) or any(type(v) is not int or v<1 for v in stage_caps.values())):
        raise ValueError("Invalid stage caps")
    directory=Path(directory) if directory is not None else operation_root()
    with budget.process_lock(directory/"operation.lock"):
        conn=conn if conn is not None else init_db()
        budget.initialize(conn)
        ident,date=budget.start_run(conn)
        results={}
        state="complete"
        try:
            using_default = stages is None
            stages=stages if stages is not None else default_stages(conn,cfg,opts,stop_requested,progress)
            from applypilot.lifecycle import sweep
            if sweep_inventory:
                sweep(conn,cfg)
            for kind in (stage_order if stage_order is not None else ("material_jobs",) if materials_only else ("scoring_jobs",) if scoring_only else ("discovery_runs",) if discovery_only else tuple(k for k in all_stages if k in stages)):
                if stop_requested():
                    state="stopped"
                    notify("Stopped between stages; completed work retained.")
                    break
                if kind=="scoring_jobs" and using_default:
                    from applypilot.config import RESUME_PATH
                    if not RESUME_PATH.is_file():
                        results[kind]={"state":"resume_required","actual":0}
                        state="partial"
                        notify("Scoring: original resume.txt required.")
                        continue
                if kind=="material_jobs":
                    try:
                        load_approval(material_root or root_path())
                    except Exception:
                        results[kind]={"state":"approval_required","actual":0}
                        state="partial"
                        notify("Materials: approve your original resume first.")
                        continue
                # Positive settings now cap a single run, not a calendar day.
                # Continuous mode still uses smaller bounded stage batches.
                configured=opts[kind]
                amount=min(configured,1 if kind=="discovery_runs" else (stage_caps or {}).get(kind,configured))
                count=budget.start_stage(conn,ident,date,kind,None,amount)
                if count==0:
                    results[kind]={"state":"disabled","actual":0,"no_work_reason":"stage_disabled_in_settings"}
                    notify(kind+": stage disabled in settings")
                    continue
                notify(kind+": starting (allowance "+str(count)+")")
                try:
                    detail=stages[kind](count)
                    actual=detail.get("actual",detail.get("attempted"))
                    if type(actual) is not int or not 0<=actual<=count:
                        raise ValueError("Stage exceeded work reservation or reported invalid counts")
                    errors=detail.get("errors",0)
                    status="partial" if errors else "no_work" if not actual and detail.get("no_work_reason") else "complete"
                    budget.finish_stage(conn,ident,date,kind,actual,status,detail)
                    results[kind]={**detail,"state":status,"actual":actual}
                    if errors:
                        state="partial"
                except Exception as exc:
                    conn.rollback()
                    # Keep the entire reservation when the stage cannot prove
                    # which units it consumed. Subsequent stages may use saved work.
                    detail={"error_type":type(exc).__name__}
                    budget.finish_stage(conn,ident,date,kind,count,"failed",detail)
                    results[kind]={**detail,"state":"failed","actual":count}
                    state="partial"
                notify(kind+": "+results[kind]["state"])
                progress()
            if stop_requested():
                state="stopped"
            if state=="complete" and results and all(r["state"] in ("no_work","disabled") for r in results.values()) and (any(r["state"]=="no_work" for r in results.values()) or operation_kind in ("shadow_repair","legacy_reassessment","scoring_calibration")):
                state="no_work"
            report=build_report(conn,ident,date,state,results,cfg,opts,material_root,answer_root,sweep_inventory=sweep_inventory)
            if operation_kind:
                report["operation_kind"]=operation_kind
            path=review.write_reports(directory/"reports",report)
            budget.finish_run(conn,ident,state,report)
            from applypilot.diagnostics import record
            record("operation",kind=operation_kind or "daily",state=state,detail=results,root=directory/"diagnostics")
            return report,path
        except BaseException:
            conn.rollback()
            conn.execute("UPDATE jobgetter_operation_stages SET state='interrupted',ended=? WHERE run_id=? AND state='running'",(budget.stamp(),ident))
            conn.commit()
            budget.finish_run(conn,ident,"interrupted",{"stages":results})
            raise
