"""Allowlisted structured engineering telemetry. Never copy raw logs or job text."""
import io
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import threading
import zipfile
from datetime import UTC,datetime

MAX_BYTES=256*1024
BACKUPS=3
LOCK=threading.RLock()
STAGES=("discovery_runs","verification_jobs","enrichment_jobs","scoring_jobs","material_jobs")
STATES={"complete","partial","failed","stopped","no_work","disabled","budget_exhausted","running",
        "interrupted","review_required","submitted","uncertain","cancelled","saved","approved_for_preparation",
        "deferred","feedback_saved","started","resume_required","approval_required","inspected"}
KINDS={"daily","continuous","decision","match_feedback","application_review","inspection","shadow","shadow_repair",
       "legacy_reassessment","scoring_calibration","refresh","document_approval","manual","recover","settings",
       "description","regenerate","availability","rescore","handoff_outcome","duplicate","import_posting","dice_details"}
NUMBERS={"actual","attempted","enriched","errors","scored","stale_results","new","filtered","existing","succeeded",
         "cloud_requests","local_requests","salary_repaired","dice_attempted","dice_enriched","selected","approved",
         "failed","reserved","paired_completed","manual_only","provider_disabled","provider_paused","retry_deferred",
         "input","distinct_identities","active","relevant","high_fit_hint","missing_description","recently_discovered",
         "publication_unknown","bootstrap_selected","bootstrap_runnable","current","minimum_raw_fit_basis_points",
         "total","with_description","pending_detail","unscored","score_ready","needs_description","excluded_unscored",
         "applied","material_records","legacy_tailored","successful","unclassified","in_flight","interrupted",
         "routes_known","retry_deferred","eligible","held","dismissed","deferred","match_review","materials_needed",
         "documents_review","ready_to_apply","manual","inspection","answer_approval_needed","route_approval_needed",
         "professional_fit_review","recorded","qualification_reviewed","screen_eligible","fully_inspected_plans","identity_holds","fresh_under_24h",
         "current_raw_below_threshold","pay_location_ceiling_below_threshold","missing_or_stale",
         "reviewed","bulk_reviewed","independent_reviewed","reviewed_eligible_gate_decisions","reviewed_held_gate_decisions",
         "hard_gate_violations_reviewed","missed_eligible_reviewed","plan_problems_reviewed","unresolved","identity_false_eligible"}
REASONS={"automatic_duplicate","manual_or_stored_duplicate","archived","closed_or_inactive","filtered_reject",
         "application_protected","existing_application_identity","dismissed_or_deferred","prepared_materials",
         "existing_review_decision","deterministic_policy_reject","not_stale_assessment","legacy_not_recent",
         "legacy_no_technical_hint","historical_score_without_high_fit_hint","known_compensation_below_floor",
         "no_supported_pay_repair","description_repair_requires_unscored_unprotected_record",
         "description_required_for_scoring","description_exceeds_scoring_context","assessment_already_current",
         "scoring_retry_deferred","unsupported_or_conflicting_direct_route","conflicting_direct_route",
         "provider_disabled","provider_paused","enrichment_retry_deferred","dice_detail_requires_explicit_retry",
         "older_active_fallback_not_needed","same_exact_identity","bounded_stage_limit","bounded_sample_limit",
         "older_or_undated_without_high_fit","no_promising_fit_or_role_hint"}
NO_WORK={"no_candidates_after_exclusions","stopped_before_work","stage_disabled_in_settings","resume_required",
         "selected_items_no_longer_runnable","scorer_returned_no_work","approved_cloud_summary_and_cloud_access_required",
         "scoring_budget_below_two_control_pairs","no_enabled_sources","source_claim_lost",
         "discovery_time_budget","providers_paused","sources_in_cooldown","no_supported_description_routes",
         "no_enrichment_ready_jobs","enrichment_retry_or_provider_hold","no_score_ready_jobs","scoring_retry_deferred","no_approved_material_work"}
SCHEDULE={"enabled_sources","due_sources","provider_paused","cooldown_sources","next_due_seconds"}
AXES=("technical","transferable","seniority","salary","location")


def counts(value,keys=NUMBERS):
    return {k:v for k,v in (value or {}).items() if k in keys and type(v) is int and 0<=v<=10**12} if isinstance(value,dict) else {}


def enum(value,allowed,default="other"):
    return value if isinstance(value,str) and value in allowed else default


def hist(value,max_value):
    return {k:v for k,v in counts(value,{str(n) for n in range(max_value+1)}).items()}


def distribution(value):
    if not isinstance(value,dict): return {}
    return {**counts(value),"counts":counts(value.get("counts")),
        "raw_histogram":hist(value.get("raw_histogram"),1000),
        "legacy_rounded_histogram":hist(value.get("legacy_rounded_histogram"),10),
        "stale_raw_histogram":hist(value.get("stale_raw_histogram"),1000),
        "component_histograms":{k:hist((value.get("component_histograms") or {}).get(k),10) for k in AXES},
        "total_deduction_basis_points":counts(value.get("total_deduction_basis_points"),set(AXES))}


def selection(value):
    if not isinstance(value,dict): return {}
    return {**counts(value),"excluded":counts(value.get("excluded"),REASONS)}


def pairs(value):
    """Calibration numbers only, not identifiers, inputs, errors or model text."""
    if not isinstance(value,list): return []
    result=[]
    for item in value[:10]:
        if not isinstance(item,dict): continue
        row={"kind":enum(item.get("kind"),{"synthetic_positive","synthetic_negative","candidate_positive_probe","stored_posting"}),
             **counts(item,{"absolute_difference_basis_points"})}
        if type(item.get("threshold_disagreement")) is bool:
            row["threshold_disagreement"]=item["threshold_disagreement"]
        for route in ("cloud","local"):
            v=item.get(route)
            if isinstance(v,dict):
                row[route]={**counts(v,{"raw","gap_count"}),"components":counts(v.get("components"),set(AXES))}
        result.append(row)
    return result


def stages(value):
    if not isinstance(value,dict): return {}
    return {k:{**counts(v),"state":enum(v.get("state"),STATES),
        "no_work_reason":enum(v.get("no_work_reason"),NO_WORK,"none_or_other"),
        "selection":selection(v.get("selection")),
        **({"source_schedule":counts(v["source_schedule"],SCHEDULE)} if "source_schedule" in v else {}),
        **({"pairs":pairs(v["pairs"])} if "pairs" in v else {})} for k,v in value.items() if k in STAGES and isinstance(v,dict)}


def record(event,*,kind=None,state=None,detail=None,root=None):
    """Logging failure never changes operation outcomes. No raw messages."""
    try:
        if root is None:
            from applypilot.operations import operation_root
            root=operation_root()/"diagnostics"
        with LOCK:
            root=Path(root)
            root.mkdir(parents=True,exist_ok=True)
            entry={"version":1,"at":datetime.now(UTC).isoformat(),"event":enum(event,{"operation","controller","decision"}),
                   "kind":enum(kind,KINDS),"state":enum(state,STATES),"stages":stages(detail)}
            handler=RotatingFileHandler(root/"events.jsonl",maxBytes=MAX_BYTES,backupCount=BACKUPS,encoding="utf-8")
            try:
                handler.emit(logging.LogRecord("jobgetter.diagnostics",logging.INFO,"",0,json.dumps(entry),(),None))
            finally:
                handler.close()
    except (OSError,ValueError,TypeError):
        pass


def safe_event(line):
    # Re-project disk records on export; do not trust arbitrary log contents.
    try:
        value=json.loads(line)
        stamp=datetime.fromisoformat(value["at"]).isoformat()
        return {"version":1,"at":stamp,"event":enum(value.get("event"),{"operation","controller","decision"}),
                "kind":enum(value.get("kind"),KINDS),"state":enum(value.get("state"),STATES),"stages":stages(value.get("stages"))}
    except (ValueError,KeyError,TypeError,AttributeError):
        return None


def bundle(snapshot, cfg, root=None):
    """ZIP held in memory; only allowlisted numeric summaries and projected events."""
    from applypilot import autonomy, operations_budget
    if root is None:
        from applypilot.operations import operation_root
        root=operation_root()/"diagnostics"
    snapshot=snapshot or {}
    report=snapshot.get("report") or {}
    policy=autonomy.settings(cfg)
    policy_settings={k:v for k,v in policy.items() if type(v) in (int,bool)}
    shadow=snapshot.get("shadow") or {}
    repair=snapshot.get("shadow_repair") or {}
    calibration=snapshot.get("calibration_report") or {}
    from applypilot.purpose import REVIEW_SELECTION_VERSION
    summary={"version":1,"review_selection_version":enum((report.get("review") or {}).get("review_selection_version"),{REVIEW_SELECTION_VERSION},"unknown"),"settings":operations_budget.settings(cfg),"autonomy":policy_settings,
             "inventory":counts(report.get("inventory")),"review":counts((report.get("review") or {}).get("counts")),
             "scoring_activity":counts(report.get("scoring_activity")),"latest_stages":stages(report.get("stages")),
             "latest_shadow":counts(shadow.get("metrics")),
             "shadow_selection":selection(shadow.get("selection")),"repair":stages(repair.get("stages")),
             "calibration":stages(calibration.get("stages")),"distribution":distribution(snapshot.get("calibration_distribution")),
             "unattended_submission":False}
    output=io.BytesIO()
    with LOCK,zipfile.ZipFile(output,"w",compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("summary.json",json.dumps(summary,indent=2,sort_keys=True))
        for suffix in ["",*(f".{n}" for n in range(1,BACKUPS+1))]:
            name="events.jsonl"+suffix
            try:
                with (Path(root)/name).open("rb") as f:
                    data=f.read(MAX_BYTES+4096).decode("utf-8",errors="replace")
            except OSError:
                continue
            events=[event for line in data.splitlines() if (event:=safe_event(line)) is not None]
            z.writestr(name,"\n".join(json.dumps(e) for e in events))
    return output.getvalue()
