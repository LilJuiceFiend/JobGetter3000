"""Opt-in calibration: paired, redacted observations, no assessment writes."""
from collections import Counter
import hashlib
import json
import re

from applypilot import autonomy, investigation as inv
from applypilot.materials import posting_hash

WEIGHTS={"technical":35,"transferable":25,"seniority":15,"salary":15,"location":10}
MAX_PAIRS=10
PRIMARY_ROLE=re.compile(r"\b(?:software|developer|programmer|full[\s-]?stack|back[\s-]?end|front[\s-]?end|devops|platform engineer|application engineer|systems engineer|SRE)\b|\.net\b|c#",re.I)
DOTNET={".net","c#","asp.net","blazor","entity framework","sql server"}


def technical_hint(job,cfg):
    from applypilot.discovery.quality import terms
    role,stack=inv.role_hints(job)
    title=str(job.get("title") or "")
    from applypilot.discovery.quality import TOKEN
    query=terms(cfg)&set(TOKEN.findall((title+" "+str(job.get("full_description") or "")).lower()))
    return bool(stack or query or PRIMARY_ROLE.search(title)), 10*len(DOTNET&set(stack))+len(stack)+len(query)


def reassessment_still_safe(conn,job):
    from applypilot import duplicates
    row=conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone()
    if not row:
        return False
    current=dict(row)
    return (posting_hash(current)==posting_hash(job)
            and all(current.get(k)==job.get(k) for k in ("fit_score","fit_basis_points","fit_provenance","scored_at"))
            and not inv.active_reason(conn,current,duplicates.automatic_groups(conn))
            and not current.get("tailored_resume_path") and not current.get("cover_letter_path")
            and not conn.execute("SELECT 1 FROM jobgetter_materials WHERE job_url=?",(job["url"],)).fetchone()
            and not conn.execute("SELECT 1 FROM jobgetter_review_decisions WHERE job_url=?",(job["url"],)).fetchone())


def distribution(conn,policy,opts,context):
    """Current validated evidence only; count stale/legacy records separately."""
    raw=Counter()
    legacy=Counter()
    stale_raw=Counter()
    axes={k:Counter() for k in WEIGHTS}
    exclusions=Counter()
    deficits=Counter()
    examples=[]
    threshold=opts["minimum_raw_fit_basis_points"]
    for row in conn.execute("SELECT * FROM jobs"):
        job=dict(row)
        p=autonomy.valid_provenance(job,policy,context)
        if not p:
            exclusions["unscored" if inv.unscored(job) else "missing_or_stale"]+=1
            if type(job.get("fit_basis_points")) is int and 0<=job["fit_basis_points"]<=1000:
                stale_raw[str(job["fit_basis_points"])]+=1
            elif type(job.get("fit_score")) is int and 0<=job["fit_score"]<=10:
                legacy[str(job["fit_score"])]+=1
            continue
        raw[str(p["raw"])]+=1
        d=p["components"]
        for k,w in WEIGHTS.items():
            axes[k][str(d[k])]+=1
            deficits[k]+=(10-d[k])*w
        ceiling=750+15*d["salary"]+10*d["location"]
        if ceiling<threshold:
            exclusions["pay_location_ceiling_below_threshold"]+=1
        if p["raw"]<threshold:
            exclusions["current_raw_below_threshold"]+=1
            if len(examples)<10:
                examples.append({"posting_ref":ref(job),"components":d,"raw":p["raw"],
                                 "ceiling":ceiling,"gap_count":len(p["gaps"]) if isinstance(p.get("gaps"),list) else None})
    return {"current":sum(raw.values()),"raw_histogram":dict(sorted(raw.items(),key=lambda x:int(x[0]))),
            "legacy_rounded_histogram":dict(legacy),"stale_raw_histogram":dict(stale_raw),
            "component_histograms":{k:dict(v) for k,v in axes.items()},
            "total_deduction_basis_points":dict(deficits),"counts":dict(exclusions),
            "minimum_raw_fit_basis_points":threshold,"examples":examples}


def ref(job):
    return hashlib.sha256(job["url"].encode()).hexdigest()[:16]


def controls():
    # Same pay/location for positive and negative; the synthetic profile is
    # deliberately explicit and independent of the user's actual experience.
    profile="Synthetic candidate: 8 years professional C# and ASP.NET Core development, SQL Server, REST APIs, testing, deployment, mentoring, and end-to-end delivery of enterprise services. No COBOL or mainframe experience."
    base={"location":"Remote US","salary":"$180000-$200000/year"}
    pos={**base,"url":"synthetic:positive","title":"Senior C# Software Developer",
         "full_description":"Develop enterprise ASP.NET Core services in C#, SQL Server and REST APIs. Required: 5 years C# development, testing, deployment, mentoring and end-to-end delivery. No travel required."}
    neg={**base,"url":"synthetic:negative","title":"Senior COBOL Mainframe Developer",
         "full_description":"Required: 10 years professional COBOL, JCL, CICS, z/OS and mainframe batch processing. Mandatory direct experience in each. No travel required."}
    return [("synthetic_positive",profile,pos),("synthetic_negative",profile,neg)]


def summarize(result,model):
    return {"model":str(model)[:100],"raw":round(result["weighted_fit"]*100),
            "components":result["components"],"gap_count":len(result["gaps"]),
            "deterministic_state":result["state"]}


def evaluate_pairs(router,cases,policy,threshold,stop_requested=lambda:False,progress=lambda:None):
    from applypilot.scoring.weighted import messages,parse_weighted
    results=[]
    actual=errors=0
    for kind,candidate,job in cases:
        if stop_requested():
            break
        prompt=messages(candidate,[job])
        row={"kind":kind,"posting_ref":ref(job),"input_sha256":hashlib.sha256(json.dumps(prompt,sort_keys=True).encode()).hexdigest()}
        for route in ("cloud","local"):
            if stop_requested():
                break
            actual+=1
            try:
                validate=lambda text:parse_weighted(text,[job],policy)
                if route=="cloud":
                    output,model=router.calibration_cloud(prompt,validate)
                else:
                    output,model=router.complete("score",prompt,None,validate,max_tokens=4096)
                if router.last_route!=route:
                    raise ValueError("Unexpected calibration route")
                row[route]=summarize(output[0],model)
            except Exception as exc:
                errors+=1
                row[route]={"error_type":type(exc).__name__}
        if all("raw" in row.get(k,{}) for k in ("cloud","local")):
            row["absolute_difference_basis_points"]=abs(row["cloud"]["raw"]-row["local"]["raw"])
            row["threshold_disagreement"]=(row["cloud"]["raw"]>=threshold)!=(row["local"]["raw"]>=threshold)
            if kind in ("synthetic_positive","synthetic_negative"):
                row["control_expected"]="at_or_above_raw_threshold" if kind=="synthetic_positive" else "below_raw_threshold"
                row["control_met"]={k:(row[k]["raw"]>=threshold)==(kind=="synthetic_positive") for k in ("cloud","local")}
        results.append(row)
        progress()
    return {"actual":actual,"errors":errors,"pairs":results,
            "paired_completed":sum("absolute_difference_basis_points" in r for r in results),
            "cloud_requests":router.request_counts["cloud"],"local_requests":router.request_counts["local"]}


def run(cfg=None,*,limit=5,confirmed=False,notify=print,stop_requested=lambda:False,progress=lambda:None):
    """Two evaluations per case, including controls; existing scoring stage cap and cloud quota."""
    if confirmed is not True or type(limit) is not int or not 2<=limit<=MAX_PAIRS:
        raise ValueError("Confirm paired calibration (2–10 cases including controls)")
    from applypilot import operations, operations_review, shadow_repair
    from applypilot.apply import workflow
    from applypilot.career import approved_snapshot
    from applypilot.config import load_search_config
    from applypilot.database import init_db
    from applypilot.jobgetter_policy import load_policy
    from applypilot.jobgetter_router import approved_summary,cloud_key,make_router
    cfg=load_search_config() if cfg is None else cfg
    policy,opts=load_policy(),autonomy.settings(cfg)
    conn=init_db()
    def scoring(n):
        workflow.setup(conn)
        operations_review.initialize(conn)
        context=autonomy.current_context(conn)
        dist=distribution(conn,policy,opts,context)
        summary=approved_summary()
        if not summary or not cloud_key() or approved_snapshot(conn)["local_only"]:
            return {"actual":0,"errors":0,"distribution":dist,"no_work_reason":"approved_cloud_summary_and_cloud_access_required"}
        if n<4:
            return {"actual":0,"errors":0,"distribution":dist,"no_work_reason":"scoring_budget_below_two_control_pairs"}
        cases=controls()
        if n//2>2:
            # A profile-specific probe is exploratory, not a guaranteed match.
            cases.append(("candidate_positive_probe",summary,cases[0][2]))
        remaining=min(limit,n//2)-len(cases)
        selection={}
        if remaining>0:
            jobs=shadow_repair.candidates(conn,cfg,policy,opts,context,stage="scoring",limit=remaining,
                                          diagnostics=selection,paired_only=True)
            cases.extend(("stored_posting",summary,j) for j in jobs)
        conn.commit()
        router=make_router()
        router.stop_requested=stop_requested
        try:
            result=evaluate_pairs(router,cases,policy,opts["minimum_raw_fit_basis_points"],stop_requested,progress)
        finally:
            router.close()
        return {**result,"distribution":dist,"selection":selection or None,
                **({"no_work_reason":"stopped_before_work"} if not result["actual"] else {})}
    report,_=operations.run(conn=conn,cfg=cfg,stages={"scoring_jobs":scoring},stage_order=("scoring_jobs",),
        stage_caps={"scoring_jobs":2*limit},operation_kind="scoring_calibration",sweep_inventory=False,
        notify=notify,stop_requested=stop_requested,progress=progress)
    return {"status":report["state"],"stages":report["stages"],"submission_authorized":False}


def latest_report(conn):
    row=conn.execute("""SELECT report FROM jobgetter_operation_runs WHERE report IS NOT NULL AND json_valid(report)
        AND json_extract(report,'$.operation_kind')='scoring_calibration' ORDER BY started DESC LIMIT 1""").fetchone()
    if not row:
        return None
    report=json.loads(row[0])
    return {"status":report["state"],"stages":report["stages"],"submission_authorized":False}
