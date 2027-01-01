"""Local review queue and durable candidate decisions. No network or submission."""
from datetime import date
from pathlib import Path
from html import escape
import json

from applypilot.apply import approved_answers,ledger,workflow
from applypilot.apply.safe_routes import https_parts,route_for
from applypilot.apply.provider_qualification import describe
from applypilot.materials import eligible_jobs,latest_valid,posting_hash,root_path
from applypilot.materials_claims import atomic_write
from applypilot.operations_budget import stamp,day
from applypilot import preferences, duplicates, availability, material_requests


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_review_decisions (
        job_url TEXT NOT NULL, posting_sha256 TEXT NOT NULL, decision TEXT NOT NULL,
        until_day TEXT, changed_at TEXT NOT NULL, PRIMARY KEY(job_url,posting_sha256))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_document_approvals (
        job_url TEXT NOT NULL, posting_sha256 TEXT NOT NULL, bundle_id TEXT NOT NULL,
        approved_at TEXT NOT NULL, PRIMARY KEY(job_url,posting_sha256,bundle_id))""")
    duplicates.initialize(conn)
    availability.initialize(conn)
    material_requests.initialize(conn)
    from applypilot.scoring.review_requests import initialize as initialize_rescores
    initialize_rescores(conn)
    conn.commit()
    duplicates.reconcile(conn)


def decide(conn,url,decision,until=None,expected_hash=None):
    initialize(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        job=workflow.job_for(conn,url)
        if expected_hash is not None and posting_hash(job)!=expected_hash:
            raise ValueError("Posting changed; review again")
        if decision=="approve" and (availability.inactive(conn,job) or duplicates.blocked(conn,job)):
            raise ValueError("Posting is closed or identity already resolved")
        if decision=="approve" and expected_hash!=posting_hash(job):
            raise ValueError("Approval requires the current posting hash")
        if decision not in ("dismiss","defer","restore","approve"):
            raise ValueError("Invalid review decision")
        if decision=="defer" and (not until or date.fromisoformat(until)<=date.fromisoformat(day())):
            raise ValueError("Choose a future local calendar date")
        if decision=="restore":
            identity=duplicates.index(conn)
            conn.executemany("DELETE FROM jobgetter_review_decisions WHERE job_url=?",
                             [(u,) for u in identity.members.get(job["url"],{job["url"]})])
        else:
            conn.execute("""INSERT INTO jobgetter_review_decisions VALUES(?,?,?,?,?)
                ON CONFLICT(job_url,posting_sha256) DO UPDATE SET decision=excluded.decision,
                until_day=excluded.until_day,changed_at=excluded.changed_at""",
                (job["url"],posting_hash(job),decision,until,stamp()))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def approved(conn,job):
    row=conn.execute("SELECT decision FROM jobgetter_review_decisions WHERE job_url=? AND posting_sha256=?",
                     (job["url"],posting_hash(job))).fetchone()
    identity=duplicates.index(conn)
    # Closure is independent of a stored approval; availability gates all
    # preparation and submission paths without erasing candidate intent.
    effective=identity.decision(job["url"])
    return bool(row and row[0]=="approve" and effective and effective[0]=="approve"
                and identity.representative.get(job["url"])==job["url"])


def approve_documents(conn,url,expected_hash,bundle_id,material_root=None):
    workflow.setup(conn)
    initialize(conn)
    job=workflow.job_for(conn,url)
    if availability.inactive(conn,job) or posting_hash(job)!=expected_hash or not approved(conn,job) or ledger.find_conflict(conn,job):
        raise ValueError("Job approval changed")
    bundle=latest_valid(conn,material_root or root_path(),job)
    if not bundle or bundle["bundle_id"]!=bundle_id:
        raise ValueError("Documents changed")
    conn.execute("INSERT OR IGNORE INTO jobgetter_document_approvals VALUES(?,?,?,?)",
                 (url,expected_hash,bundle_id,stamp()))
    conn.commit()


def documents_approved(conn,job,bundle):
    return bool(conn.execute("""SELECT 1 FROM jobgetter_document_approvals
        WHERE job_url=? AND posting_sha256=? AND bundle_id=?""",
        (job["url"],posting_hash(job),bundle["bundle_id"])).fetchone())


def queue(conn,min_score=8,limit=60,material_root=None,answer_root=None,cfg=None):
    workflow.setup(conn)
    initialize(conn)
    from applypilot.discovery import dice_details
    dice_details.initialize(conn)
    conn.commit()
    material_root=material_root or root_path()
    answer_root=answer_root or workflow.application_root()
    try:
        _,answers=approved_answers.load(answer_root)
    except Exception:
        answers=None
    from applypilot import handoff
    handoffs=handoff.current(conn)
    conn.commit()
    result=[]
    counts={"eligible":0,"inspection":0,"manual":0,"materials_needed":0,
            "answer_approval_needed":0,"route_approval_needed":0,"held":0,"dismissed":0,"deferred":0,"match_review":0,"professional_fit_review":0,"documents_review":0,"ready_to_apply":0}
    requests=dict(conn.execute("SELECT job_url,posting_sha256 FROM jobgetter_rescore_requests"))
    model=preferences.load(conn)
    from applypilot.discovery.quality import signals,datetime_key
    from applypilot.adaptive_feedback import snapshot,summary
    from applypilot.config import load_search_config
    from applypilot.jobgetter_policy import load_policy
    cfg=cfg if cfg is not None else load_search_config() or {}
    from applypilot import lifecycle
    lifecycle.sweep(conn,cfg)
    life_opts=lifecycle.settings(cfg)
    policy=load_policy()
    from applypilot import autonomy
    autonomy_opts=autonomy.load_settings(cfg)
    autonomy_context=autonomy.current_context(conn)
    from applypilot.purpose import professional_fit,review_candidate,REVIEW_SELECTION_VERSION
    # Manual review can use validated professional fit; materials/guarded application
    # retain their independent approval and eligibility checks.
    ranked=[(job,preferences.rank(job,model),lifecycle.freshness(job,opts=life_opts)) for job in eligible_jobs(
        conn,min_score,manual_approval=lambda job:approved(conn,job),
        review_candidate=lambda job:review_candidate(job,min_score,policy,autonomy_context),include_resolved_for_counts=True)]
    def review_rank(pair):
        job,preference,fresh=pair
        fit=professional_fit(job,policy,autonomy_context)
        base=max(preference["priority"],fit["basis_points"]/100+preference["adjustment"]) if fit else preference["priority"]
        return (-(base+fresh["adjustment"]),-datetime_key(fresh["posted_at"] or job.get("discovered_at")))
    ranked.sort(key=review_rank)
    for job,preference,fresh in ranked:
        counts["eligible"]+=1
        if ledger.find_conflict(conn,job):
            counts["held"]+=1
            continue
        decision=duplicates.decision(conn,job)
        if decision and decision[0]=="dismiss":
            counts["dismissed"]+=1
            continue
        if decision and decision[0]=="defer" and decision[1]>day():
            counts["deferred"]+=1
            continue
        bundle=None
        try:
            bundle=latest_valid(conn,material_root,job)
        except Exception:
            pass
        route=route_for(job.get("application_url") or job["url"])
        if not bundle and not approved(conn,job):
            state,reason="match_review","Review this match and approve it before preparing documents."
        elif not bundle:
            state,reason="materials_needed","Approved for preparation. If needed, approve your original resume in Settings, then prepare approved jobs."
        elif approved(conn,job) and not documents_approved(conn,job,bundle):
            state,reason="documents_review","Review the exact prepared documents before approving them."
        elif approved(conn,job):
            state,reason="ready_to_apply","Open posting, use your approved documents, and mark applied after submission."
        elif not route:
            state,reason="manual","Unsupported direct application route"
        elif not answers:
            state,reason="answer_approval_needed","Review and approve local answers"
        else:
            try:
                workflow.verify_eligibility(conn,job,material_root,answers,min_score)
                state,reason="inspection","Eligible for read-only form inspection"
            except ValueError:
                state,reason="route_approval_needed","Check employer route permission or application link"
            except Exception:
                state,reason="manual","Verification requires manual review"
        counts[state]+=1
        fit=professional_fit(job,policy,autonomy_context)
        if state=="match_review" and (job.get("fit_score") or 0)<min_score and fit and fit["basis_points"]>=100*min_score:
            counts["professional_fit_review"]+=1
            reason="Strong professional fit; review compensation and eligibility before approving preparation."
        guarded_ready=False
        if state=="ready_to_apply" and answers:
            try:
                workflow.verify_eligibility(conn,job,material_root,answers,min_score)
                guarded_ready=True
            except Exception:
                pass
        result.append({"url":job["url"],"application_url":job.get("application_url"),
                           "title":job.get("title"),"site":job.get("site"),"company":job.get("company"),
                           "score":job.get("fit_score"),"location":job.get("location"),
                           "professional_fit":fit, "review_selection_version":REVIEW_SELECTION_VERSION,
                           "assessment_summary":str(job.get("score_reasoning") or "")[:1800],
                           "guarded_ready":guarded_ready,
                           "autonomy":autonomy.safe_evaluate(conn,job,autonomy_opts,policy,autonomy_context),
                           "provider_qualification":describe(job,answers["approved_routes"] if answers else ()),
                           "salary":job.get("salary"),"state":state,"reason":reason,
                           "discovered_at":job.get("discovered_at"),"freshness":fresh,
                           "bundle_id":bundle["bundle_id"] if bundle else None,
                           "material_mode":bundle["manifest"]["mode"] if bundle else None,
                           "handoff":handoffs.get(job["url"]) if handoffs.get(job["url"],{}).get("posting_sha256")==posting_hash(job) else None,
                           "regeneration_pending":material_requests.pending(conn,job) is not None,
                           "posting_hash":posting_hash(job),"rescore_pending":requests.get(job["url"])==posting_hash(job),"approved":approved(conn,job),"preference":preference,"direct_route":bool(route)})
    # Keep application-ready work visible before filling the remaining queue with new matches.
    state_order={"ready_to_apply":0,"documents_review":1,"materials_needed":2,"manual":3,"match_review":4}
    result.sort(key=lambda item:state_order.get(item["state"],5))
    # Each state has its own bounded sample, so filtering cannot hide a whole
    # state simply because another state filled the overview quota.
    state_samples={}
    for item in result:
        group=state_samples.setdefault(item["state"],[])
        if len(group)<limit:
            group.append(item)
    result=result[:limit]
    incomplete_where = """COALESCE(full_description,'')='' AND applied_at IS NULL
        AND COALESCE(jobgetter_state,'') NOT IN ('reject','duplicate','protected','closed')"""
    incomplete=[]
    missing_count=0
    dice_counts={"available":0,"queued":0,"failed":0}
    dice_sample=[]
    incomplete_candidates=[]
    auto_duplicates=duplicates.automatic_groups(conn)
    for row in conn.execute("SELECT * FROM jobs WHERE "+incomplete_where+" ORDER BY discovered_at DESC,url"):
        job=dict(row)
        if job["url"] in auto_duplicates or availability.inactive(conn,job):
            continue
        if duplicates.blocked(conn,job) or ledger.find_conflict(conn,job):
            continue
        missing_count+=1
        item={**{k:job.get(k) for k in ("url","application_url","title","site","location","description","salary","discovered_at","company")},
              "posting_hash":posting_hash(job),"autonomy":autonomy.safe_evaluate(conn,job,autonomy_opts,policy,autonomy_context),
              "provider_qualification":describe(job,answers["approved_routes"] if answers else ()),"approved":approved(conn,job),"preflight":signals(job,cfg,policy,lifecycle_opts=life_opts),"freshness":lifecycle.freshness(job,opts=life_opts),"preference":preferences.rank(job,model)}
        if dice_details.guid_for(job) and dice_details.eligible(conn,job):
            status=dice_details.state(conn,job) or "available"
            item["dice_details"]=status
            dice_counts[status]+=1
            dice_sample.append(item)
        incomplete_candidates.append(item)
    def incomplete_key(item):
        return (item.get("dice_details")=="queued", -(item["preflight"]["priority"]+item["preference"]["adjustment"]),-datetime_key(item.get("discovered_at")))
    incomplete=sorted(incomplete_candidates,key=incomplete_key)[:min(50,limit)]
    dice_sample=sorted(dice_sample,key=incomplete_key)[:min(100,limit)]
    manual_duplicates=[dict(row) for row in conn.execute("""SELECT d.duplicate_url,d.canonical_url,j.title,c.title AS canonical_title
        FROM (SELECT * FROM jobgetter_manual_duplicates UNION ALL SELECT * FROM jobgetter_duplicate_edges) d LEFT JOIN jobs j ON j.url=d.duplicate_url
        LEFT JOIN jobs c ON c.url=d.canonical_url ORDER BY d.created_at DESC LIMIT 500""")]
    auto_rows=[{"duplicate_url":u,"canonical_url":v} for u,v in sorted(auto_duplicates.items())]
    from applypilot.discovery.board_adapters import available_boards
    from applypilot.operations_budget import settings
    from applypilot.discovery.registry import initialize as init_registry
    init_registry(conn)
    opts=settings(cfg)
    tracked=dice_details.tracking(conn,min_score,"dice" in available_boards(cfg),opts["enrichment_jobs"]>0,opts["scoring_jobs"]>0)
    return {"review_selection_version":REVIEW_SELECTION_VERSION,"dice_tracking":tracked,"counts":counts,"jobs":result,"state_samples":state_samples,"shown":len(result),"manual_duplicates":manual_duplicates,"automatic_duplicates":auto_rows[:500],"automatic_duplicate_count":len(auto_rows),"archive_count":conn.execute("SELECT COUNT(*) FROM jobs WHERE archived_at IS NOT NULL").fetchone()[0],"archived_postings":[{**item,"preference":{"feedback":model[0].get(item["job_url"])}} for item in lifecycle.records(conn,cfg)],"closed_postings":[{**item,"preference":{"feedback":model[0].get(item["job_url"])}} for item in availability.records(conn)],
            "incomplete_count":missing_count,"incomplete_sample":incomplete,"dice_details_counts":dice_counts,"dice_incomplete_sample":dice_sample,
            "handoff_history":handoff.history(conn),"adaptive_feedback":summary(snapshot(conn,model),cfg),"preference_count":len({duplicates.index(conn).representative.get(u,u) for u in model[0]}),"preference_sources":preferences.source_summary(model)}


def report_html(report):
    def esc(v): return escape(str(v if v is not None else ""),quote=True)
    def link(url,label):
        return '<a href="'+esc(url)+'" rel="noopener noreferrer" target="_blank">'+esc(label)+'</a>' if https_parts(url) else esc(label)
    def table(headers,rows):
        return "<table><thead><tr>"+"".join("<th>"+esc(h)+"</th>" for h in headers)+"</tr></thead><tbody>"+"".join(
            "<tr>"+"".join("<td>"+v+"</td>" for v in row)+"</tr>" for row in rows)+"</tbody></table>"
    stages=table(["Stage","Status","Work charged"],[[esc(k),esc(v.get("state")),esc(v.get("actual",v.get("reserved",0)))] for k,v in report.get("stages",{}).items()])
    budget=table(["Daily usage","Used / reserved","Daily limit","Remaining"],[[esc(k),esc(v["used"]),esc(v["limit"] if v["limit"] is not None else "None"),esc(v["remaining"] if v["remaining"] is not None else "Unlimited")] for k,v in report.get("budgets",{}).items()])
    inventory=report.get("review",{})
    jobs=table(["Job","Fit","Location","Salary","Next step"],[
        [link(j.get("application_url") or j["url"],j["title"]),esc(j["score"]),esc(j["location"]),
         esc(j["salary"] or "Not disclosed"),esc(j["reason"]+" | "+j.get("provider_qualification",{}).get("reason","Provider not assessed"))] for j in inventory.get("jobs",[])])
    incomplete=table(["Unscored posting","Source","Location"],[
        [link(j.get("application_url") or j["url"],j["title"]),esc(j["site"]),esc(j["location"])]
        for j in inventory.get("incomplete_sample",[])])
    ledger_data=report.get("applications",{})
    holds=table(["Attempt","State","Job"],[[esc(x["id"]),esc(x["state"]),link(x["job_url"],"Posting")]
        for x in ledger_data.get("unresolved",[])])
    coverage=report.get("discovery",{})
    source_rows=table(["Source","Registered","Attempted ever","Succeeded last 24h","New jobs total"],
        [[esc(x["provider"]),esc(x["registered"]),esc(x["attempted"]),esc(x["succeeded_last_day"]),esc(x["new_jobs"])]
         for x in coverage.get("registry",[])])
    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>JobGetter3000 | Daily report</title><style>
body{max-width:1100px;margin:32px auto;padding:0 20px;font:15px system-ui;color:#183247;background:#f7f9fc}
h1{font-size:30px;margin-bottom:4px}h2{margin-top:32px}p{line-height:1.5}
table{width:100%;border-collapse:collapse;background:white}th,td{text-align:left;padding:9px;border-bottom:1px solid #d7e0e8;overflow-wrap:anywhere}
th{background:#e8eef5}a{color:#145a9b}.note{padding:12px;background:#fff4d6}
</style></head><body><h1>JobGetter3000</h1>"""+(
        "<p>Local day: "+esc(report.get("day"))+" | Run: "+esc(report.get("state"))+"</p>"
        "<p class='note'>This report is a local snapshot. No applications are submitted by the daily runner. "
        "Inspection eligibility is not approval to submit. Use the guarded review command.</p>"
        "<h2>Run stages</h2><p>New jobs: "+esc(report.get("stages",{}).get("discovery_runs",{}).get("new",0))+" | Scored: "+esc(report.get("stages",{}).get("scoring_jobs",{}).get("scored",0))+" | Materials prepared: "+esc(report.get("stages",{}).get("material_jobs",{}).get("approved",0))+"</p>"+stages+"<h2>Daily usage</h2>"+budget+
        "<h2>Review queue</h2><p>"+esc(json.dumps(inventory.get("counts",{})))+"</p>"+jobs+
        "<h2>Incomplete listing inventory</h2><p>"+esc(inventory.get("incomplete_count",0))+" postings lack descriptions; showing a limited sample for manual follow-up.</p>"+incomplete+
        "<h2>Application ledger (all recorded attempts)</h2><p>"+esc(json.dumps(ledger_data.get("counts",{})))+"</p>"+holds+
        "<h2>Actual discovery coverage</h2>"+source_rows+
        "<p>Registered sources are candidates, not verified current openings.</p></body></html>")


def write_reports(directory,report):
    directory=Path(directory)
    data=json.dumps(report,indent=2,ensure_ascii=False).encode("utf-8")
    html=report_html(report).encode("utf-8")
    ident=report["run_id"]
    atomic_write(directory/(ident+".json"),data)
    atomic_write(directory/(ident+".html"),html)
    atomic_write(directory/"latest.json",data)
    atomic_write(directory/"latest.html",html)
    return directory/"latest.html"
