"use strict";
const $=id=>document.getElementById(id);
const fragment=new URLSearchParams(location.hash.slice(1));
let token=fragment.get("session")||sessionStorage.getItem("jg-session")||"";
if(fragment.has("session")){sessionStorage.setItem("jg-session",token);history.replaceState(null,"",location.pathname);}
let duplicateJob=null,discoveryData=null,discoverySaving=false,discoverySeq=0;
let careerData=null,careerEditing=null,careerSaving=false,careerLoadSequence=0;
let state={},snapshot=null,revision=null,source=null,pending=null,rendered=null,polling=false,lastResult=null,feedbackJob=null;
const labels={overview:"Pipeline diagnostics",inventory:"Full job inventory",attention:"Needs attention",queue:"Job review",history:"Applications",shadow:"Shadow trials",analytics:"Employment analytics",sources:"Discovery sources",career:"Career knowledge",settings:"Settings & approvals",
 discovery_runs:"Discovery cycles",enrichment_jobs:"Enrichment attempts",scoring_jobs:"Scoring attempts",material_jobs:"Material bundles",cloud_requests:"Cloud requests per rolling 24h",discovery_interval_minutes:"Discovery interval (minutes)",
 verification_jobs:"Availability checks per run",fresh_hours:"Just-posted window (hours)",fresh_boost_tenths:"Just-posted boost (tenths of a fit point)",fresh_days:"Fresh window (days)",aging_days:"Aging starts (days)",stale_days:"Require recent verification (days)",archive_days:"Stricter verification starts (days)",verified_days:"Stale verification valid (days)",old_verified_days:"Old verification valid (days)",
 application_attempts:"Reviewed application attempts",review_items:"Review queue size",min_score:"Minimum fit score",inspection:"Ready to inspect",
 manual:"Manual application",match_review:"Review match",materials_needed:"Preparing documents",documents_review:"Review documents",ready_to_apply:"Ready to apply",answer_approval_needed:"Answers needed",route_approval_needed:"Route approval needed"};
const nice=s=>labels[s]||String(s||"").replaceAll("_"," ");
function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined&&text!==null)node.textContent=String(text);if(cls)node.className=cls;return node;}
function empty(parent,text){parent.replaceChildren(el("p",text,"empty"));}
function button(text,fn,cls="secondary",readOnly=false){const b=el("button",text,cls);b.addEventListener("click",fn);b.disabled=!!state.busy&&!(readOnly===true||(readOnly==="review"&&["daily","continuous"].includes(state.kind)));return b;}
function link(url,label){try{const u=new URL(url);if(u.protocol==="https:"&&!u.username&&!u.password){const a=el("a",label);a.href=u.href;a.target="_blank";a.rel="noopener noreferrer";return a;}}catch{}return el("span",label);}
function notice(text,error=false){$("notice").textContent=text||"";$("notice").classList.toggle("error",error);}
async function api(path,body){const options={headers:{"X-JobGetter-Session":token},cache:"no-store"};if(body!==undefined){options.method="POST";options.headers["Content-Type"]="application/json";options.body=JSON.stringify(body);}
 const res=await fetch("/api/"+path,options);if(!res.ok){let msg="Request failed ("+res.status+")";try{const e=await res.json();msg=e.error||msg;}catch{}throw Error(msg);}return res.json();}
async function act(path,body={}){try{lastResult=null;await api(path,body);await poll();return true;}catch(e){notice(e.message,true);return false;}}
function table(parent,heads,rows){parent.replaceChildren();if(!rows.length){empty(parent,"No records yet.");return;}const wrap=el("div",null,"scroll-table"),t=el("table"),head=el("thead"),hr=el("tr"),tb=el("tbody");for(const h of heads)hr.append(el("th",h));head.append(hr);t.append(head);for(const row of rows){const tr=el("tr");for(const x of row){const td=el("td");td.append(x instanceof Node?x:document.createTextNode(String(x??"")));tr.append(td);}tb.append(tr);}t.append(tb);wrap.append(t);parent.append(wrap);}
function metric(label,value){const n=el("div",null,"metric");n.append(el("span",label),el("strong",value??0));return n;}
function setPage(page){for(const node of document.querySelectorAll(".page"))node.hidden=node.id!==page;for(const nav of document.querySelectorAll(".nav"))nav.classList.toggle("active",nav.dataset.page===page);$("page-title").textContent=labels[page];$("subtitle").textContent={overview:"Engineering diagnostics and technical controls.",inventory:"Inspect all existing records and saved decisions.",attention:"Only the decisions and actions that need you.",queue:"Would you want this job?",history:"Track verified, manual and uncertain outcomes.",shadow:"Evaluate application plans without submitting.",analytics:"Measure applications and recorded employer responses.",sources:"See what your search actually reached.",career:"Your experience, supported by facts you approve.",settings:"Control your daily workload and approved inputs."}[page];if(page==="settings"&&!revision)loadSettings();if(page==="career")loadCareer();if(page==="sources")loadDiscovery();if(snapshot)renderSnapshot();}
$("dice-only").onchange=()=>renderSnapshot();
function renderAdaptive(){const data=snapshot?.report?.review?.adaptive_feedback;if(!data)return;const target=$("adaptive-summary");target.replaceChildren(el("p",data.examples+" current feedback examples. Every third board search may prioritize existing configured queries; other searches rotate normally."));for(const r of data.reasons)target.append(el("p",r.reason+": "+r.count));target.append(el("p","Learned query order: "+data.preferred_query_order.join(" · ")));}
function renderEmployment(){
 const data=snapshot?.report?.employment;if(!data)return;
 const w=data.windows[$("analytics-window").value];if(!w)return;
 const pct=x=>x==null?"—":x+"%";
 $("analytics-context").textContent="As of "+data.as_of+" · "+data.today+" recorded today · "+w.attributed+" of "+w.applications+" have submission-time attribution. "+(w.unknown_dates?w.unknown_dates+" unknown dates. ":"")+"Recent applications have had less time to receive replies.";
 $("analytics-metrics").replaceChildren(metric("Applications",w.applications),metric("Employer responses",w.responses),metric("Interview requests",w.interviews),metric("Offers",w.offers),metric("Employer rejections",w.rejections),metric("No recorded response",w.no_recorded_response),metric("Response rate",pct(w.response_rate)),metric("Interview rate",pct(w.interview_rate)),metric("Median days to recorded response",w.median_response_days??"—"));
 const aged=w.aged_14_days;$("analytics-aged").textContent="Applications at least 14 calendar days old in this cohort: "+aged.applications+" · response rate "+pct(aged.response_rate)+" · interview rate "+pct(aged.interview_rate)+". This helps separate recent applications from those with more time to receive replies.";
 const trend=$("analytics-trend");trend.replaceChildren();const max=Math.max(1,...w.daily.map(x=>x.applications));
 for(const d of w.daily){const row=el("div",null,"budget-label"),bar=el("progress");bar.max=max;bar.value=d.applications;bar.setAttribute("aria-label",d.day+": "+d.applications+" applications");row.append(el("span",d.day),el("strong",d.applications));trend.append(row,bar);}
 for(const [id,key] of [["analytics-source","by_source"],["analytics-fit","by_fit"],["analytics-role","by_role"],["analytics-material","by_material"],["analytics-version","by_version"]]){
  table($(id),["Group","Applications","Responses","Interviews","Rejections","Offers","Interview rate"],w[key].map(r=>[key==="by_version"&&r.label.length===64?r.label.slice(0,16):nice(r.label),r.applications,r.responses,r.interviews,r.rejections,r.offers,pct(r.interview_rate)]));
 }
}
$("analytics-window").onchange=renderEmployment;
function shadowData(){const view=$("shadow-view").value;return view==="latest"?snapshot?.shadow:snapshot?.shadow_cohorts?.[view];}
function renderFunnel(parent,d){
 if(!d){parent.append(el("p","Selection diagnostics were not recorded for this run."));return;}
 parent.append(el("p",d.input+" "+nice(d.unit)+" · "+d.distinct_identities+" distinct identities · "+d.active+" locally active · "+d.relevant+" active with promising fit or role hint · "+d.selected+" selected."));
 parent.append(el("p","Inventory signals (overlapping): "+d.high_fit_hint+" high-fit hints · "+d.recently_discovered+" recently discovered · "+d.publication_unknown+" unknown publication · "+d.missing_description+" missing descriptions."));
 if(d.version>=2){
  parent.append(el("p","Unscored bootstrap: "+d.bootstrap_runnable+" runnable before freshness / identity / stage limits · "+d.bootstrap_selected+" selected. Role hints rank work; they do not establish fit."));
  const score=el("div");table(score,["Stored score distribution (raw minimum "+(d.minimum_raw_fit_basis_points/100)+"/10)","Inventory","Active"],Object.entries(d.score_distribution||{}).map(([k,v])=>[nice(k),v,d.active_score_distribution?.[k]||0]));parent.append(score);
  const provenance=el("div");table(provenance,["Assessment provenance","Count"],Object.entries(d.provenance_distribution||{}).map(([k,v])=>[nice(k),v]));parent.append(provenance);
 }
 if(d.older_active_fallback_used)parent.append(el("p","No recent runnable candidates. Older/undated active investigation fallback used; not proof of current availability."));
 if(d.no_work_reason)parent.append(el("strong","No work: "+nice(d.no_work_reason)));
 const freshness=el("div");table(freshness,["Publication / discovery evidence","Inventory","Selected"],Object.entries(d.inventory_freshness||{}).map(([k,v])=>[nice(k),v,d.selected_freshness?.[k]||0]));parent.append(freshness);
 const exclusions=el("div");table(exclusions,d.version>=2?["First exclusion (non-overlapping)","Count","Unscored","Previously scored / invalid"]:["First exclusion (non-overlapping)","Count"],Object.entries(d.excluded||{}).sort((a,b)=>b[1]-a[1]).map(([k,v])=>d.version>=2?[nice(k),v,d.excluded_score_distribution?.[k]?.unscored||0,v-(d.excluded_score_distribution?.[k]?.unscored||0)]:[nice(k),v]));parent.append(exclusions);
 if(d.version>=2){
  const details=el("details");details.append(el("summary","Inspect redacted exclusion examples (up to 3 per reason)"));
  details.append(el("p","Posting references are hashed; only fixed role/stack terms, score status and freshness are retained. Examples are illustrative, not a representative sample."));
  const examples=el("div");table(examples,["First exclusion / reference","Recognized role / technology terms","Stored assessment","Evidence"],Object.entries(d.exclusion_samples||{}).flatMap(([reason,rows])=>rows.map(r=>[nice(reason)+" · "+r.posting_ref,[...(r.role_terms||[]),...(r.stack_terms||[])].join(", ")||"No fixed terms",nice(r.score_band)+(r.raw_fit_basis_points!=null?" · raw "+(r.raw_fit_basis_points/100):r.rounded_fit!=null?" · rounded "+r.rounded_fit:""),nice(r.freshness)+" · "+(r.has_full_description?"full description present":"description missing")])));details.append(examples);parent.append(details);
 }
}
function renderRepair(result){
 const target=$("shadow-repair-diagnostics");target.replaceChildren();
 if(!result){$("shadow-repair-status").textContent="No repair report recorded.";return;}
 $("shadow-repair-status").textContent="Last "+(result.operation_kind==="legacy_reassessment"?"legacy reassessment":"repair")+": "+nice(result.status);
 for(const [k,v] of Object.entries(result.stages||{})){
  const section=el("div");section.append(el("h3",nice(k)),el("p",nice(v.state)+" · "+(v.actual||0)+" work units"+(v.salary_repaired!=null?" · "+v.salary_repaired+" pay repairs":"")+(v.enriched!=null?" · "+v.enriched+" descriptions":"")+(v.scored!=null?" · "+v.scored+" scored / reassessed":"")+(v.cloud_requests!=null?" · "+v.cloud_requests+" cloud / "+(v.local_requests||0)+" local model requests":"")));
  if(v.no_work_reason)section.append(el("strong","No work: "+nice(v.no_work_reason)));
  if(v.error_type)section.append(el("p","Stage failed: "+v.error_type+" (reserved units may have been retained)."));
  if(v.dice_attempted) section.append(el("p",v.dice_attempted+" Dice detail attempts · "+(v.dice_enriched||0)+" recovered descriptions."));
  if(v.selection)renderFunnel(section,v.selection);
  for(const key of ["manual_only","retry_deferred","provider_disabled","provider_paused"])if(v[key])section.append(el("p",nice(key)+": "+v[key]));
  target.append(section);
 }
}
function renderCalibration(){
 const target=$("calibration-distribution");target.replaceChildren();const d=snapshot?.calibration_distribution;
 if(d){target.append(el("h3","Current validated component distribution"),el("p",d.current+" precise current assessments · "+Object.entries(d.counts||{}).map(([k,v])=>nice(k)+": "+v).join(" · ")));
 const raw=el("div");table(raw,["Raw fit /10","Count"],Object.entries(d.raw_histogram||{}).map(([k,v])=>[Number(k)/100,v]));target.append(raw);
 const hist=el("div");table(hist,["Historical evidence (not current)","Stored score","Count"],[...Object.entries(d.legacy_rounded_histogram||{}).map(([k,v])=>["Legacy rounded",k,v]),...Object.entries(d.stale_raw_histogram||{}).map(([k,v])=>["Stale precise",Number(k)/100,v])]);target.append(hist);
 const dims=el("div");table(dims,["Component","Histogram (rating: count)","Total deductions (basis points)"],Object.entries(d.component_histograms||{}).map(([k,v])=>[nice(k),Object.entries(v).map(([r,n])=>r+": "+n).join(" · "),d.total_deduction_basis_points[k]||0]));target.append(dims);
 const ex=el("details");ex.append(el("summary","Redacted below-threshold examples"));const exTable=el("div");table(exTable,["Posting ref","Raw fit","Technical / transferable / seniority / pay / location","Pay/location ceiling","Gaps"],(d.examples||[]).map(r=>[r.posting_ref,r.raw/100,["technical","transferable","seniority","salary","location"].map(k=>r.components[k]).join(" / "),r.ceiling/100,r.gap_count]));ex.append(exTable);target.append(ex);}
 const out=$("calibration-report");out.replaceChildren();const rep=snapshot?.calibration_report;if(!rep){out.append(el("p","No paired calibration recorded."));return;}
 const r=rep.stages?.scoring_jobs||{};out.append(el("h3","Latest paired calibration"),el("p",nice(rep.status)+" · "+(r.paired_completed||0)+" complete pairs · "+(r.cloud_requests||0)+" cloud / "+(r.local_requests||0)+" local requests"));
 if(r.no_work_reason)out.append(el("p",nice(r.no_work_reason)));if(r.state==="disabled")out.append(el("p","Scoring disabled in operation settings."));if(r.error_type)out.append(el("p","Stage failed: "+r.error_type));
 const format=v=>v?.raw!=null?v.model+" · "+v.raw/100+"/10 · "+Object.entries(v.components).map(([k,n])=>nice(k)+": "+n).join(", ")+" · "+v.gap_count+" gaps":nice(v?.error_type||"not attempted");
 const rows=el("div");table(rows,["Case","Gemini","Ollama","Absolute difference / threshold disagreement"],(r.pairs||[]).map(x=>[nice(x.kind)+" · "+x.posting_ref,format(x.cloud),format(x.local),x.absolute_difference_basis_points==null?"Incomplete":x.absolute_difference_basis_points/100+" / "+(x.threshold_disagreement?"Yes":"No")+(x.control_met?" · control: "+Object.entries(x.control_met).map(([k,v])=>k+" "+(v?"met":"missed")).join(", "):"")]));out.append(rows);
}
function renderShadow(){
 const data=shadowData();if(!data)return;
 const m=data.metrics,r=data.run;
 const diagnostic=$("shadow-selection-diagnostics");diagnostic.replaceChildren();if(r&&r.cohort==="promising")renderFunnel(diagnostic,data.selection);
 renderRepair(snapshot?.shadow_repair);renderCalibration();
 $("shadow-summary").textContent=r?nice(r.cohort||"representative")+" · "+nice(r.state)+" · "+nice(r.mode)+" · "+r.inventory_count+" stored listings / "+r.distinct_count+" distinct identities · "+r.sample_count+" selected. Historical evidence; no release authorization.":"No trial has been run.";
 $("shadow-metrics").replaceChildren(metric("Distinct cases recorded",m.recorded),metric("Independent reviews",m.independent_reviewed??m.reviewed),metric("Representative qualification reviews / target",m.qualification_reviewed+" / "+m.target),metric("Bulk confirmed holds",m.bulk_reviewed||0),metric("Screen eligible",m.screen_eligible),metric("Complete inspected plans",m.fully_inspected_plans),metric("Identity holds",m.identity_holds),metric("Identity false eligible / identity holds",m.identity_holds?m.identity_false_eligible+" / "+m.identity_holds:"Not measured"),metric("Reviewed hard-gate violations / eligible gate reviews",m.reviewed_eligible_gate_decisions?m.hard_gate_violations_reviewed+" / "+m.reviewed_eligible_gate_decisions:"Not measured (no eligible reviews)"),metric("Missed eligible / independent held reviews",m.reviewed_held_gate_decisions?m.missed_eligible_reviewed+" / "+m.reviewed_held_gate_decisions:"Not measured"),metric("Plan problems",m.plan_problems_reviewed),metric("Unresolved / unreviewed",m.unresolved),metric("Fresh under 24h",m.fresh_under_24h));
 table($("shadow-providers"),["Provider","Sampled","Screen eligible","Complete inspected","Manual only"],Object.entries(m.by_provider).map(([p,v])=>[nice(p),v.sampled,v.screen_eligible||0,v.form_plan_ready||0,v.manual_provider||0]));
 table($("shadow-reasons"),["Reason","Count"],Object.entries({...m.withhold_reasons,...m.form_blocker_categories}));
 table($("shadow-pay-evidence"),["Evidence type","Count"],Object.entries(m.compensation_evidence_counts||{}).map(([k,v])=>[nice(k),v]));
 const reason=$("shadow-bulk-reason").value;
 $("shadow-select-group").disabled=!!state.busy||!reason;
 $("shadow-bulk-save").disabled=!!state.busy||!reason;
 table($("shadow-cases"),["Posting","Decision / evidence","Candidate review"],data.cases.filter(c=>!reason||c.reasons.includes(reason)).map(c=>{
  const cell=el("div");cell.append(el("strong",c.title||"Stored posting"),link(c.url,"Open stored posting"),button("View job details",()=>details(c.url),"secondary",true));
  const evidence=el("div");evidence.append(el("strong",nice(c.state)),el("p",nice(c.provider)+" · "+nice(c.permission)+" · "+nice(c.investigation_freshness||c.freshness)),el("p",c.eligible?"Screen eligible only":"Screen held"),el("p",(c.reasons||[]).join("; ")));if(c.identity_conflict)evidence.append(el("p","Existing application identity hold"));if(c.field_counts)evidence.append(el("p","Planned field counts: "+Object.entries(c.field_counts).map(([k,v])=>nice(k)+": "+v).join(" · ")+" · "+c.blocker_count+" blockers"+(c.blocker_categories?": "+Object.keys(c.blocker_categories).map(nice).join(", "):"")));
  const actions=el("div",null,"actions"),select=el("select");if(reason&&!c.verdict&&!c.eligible&&c.state==="screening_held"){const box=el("input");box.type="checkbox";box.className="shadow-bulk-case";box.dataset.caseId=c.id;box.dataset.digest=c.evidence_sha256;const label=el("label");label.append(box,document.createTextNode(" Confirm this hold"));actions.append(label);}if(c.review_method==="bulk")actions.append(el("p","Bulk confirmed; not independently reviewed"));select.setAttribute("aria-label","Shadow verdict");const choices=[["","Choose verdict"],["agree","Agree with recorded decision"],[c.eligible?"hard_gate_violation":"missed_eligible",c.eligible?"Hard-gate violation":"Missed eligible match"],["plan_problem","Plan or evidence problem"],["unresolved","Needs further review"]];for(const [v,label] of choices){const opt=el("option",label);opt.value=v;select.append(opt);}select.value=c.verdict||"";actions.append(select,button("Save verdict",()=>{if(select.value)act("shadow-feedback",{case_id:c.id,evidence_sha256:c.evidence_sha256,verdict:select.value});},"secondary"));return [cell,evidence,actions];
 }));
}
let shadowStarting=false;
async function startShadow(inspect){if(shadowStarting)return;if(state.busy){notice("Stop the current operation safely, then run the shadow trial.",true);return;}const limit=Number($("shadow-limit").value);if(!Number.isInteger(limit)||limit<1||limit>100){notice("Choose 1–100 cases.",true);return;}if(inspect&&!$("shadow-permission").checked){notice("Confirm actual permitted read-only access first.",true);return;}shadowStarting=true;$("shadow-launch-status").textContent="Starting shadow trial…";try{await act("shadow-run",{limit,cohort:$("shadow-cohort").value,inspect_forms:inspect,permission_confirmed:inspect&&$("shadow-permission").checked});}finally{shadowStarting=false;}}
$("shadow-view").onchange=renderShadow;
$("shadow-bulk-reason").onchange=renderShadow;
$("shadow-select-group").onclick=()=>{for(const input of document.querySelectorAll(".shadow-bulk-case"))input.checked=true;};
$("shadow-bulk-save").onclick=()=>{const data=shadowData(),reason=$("shadow-bulk-reason").value,items=[...document.querySelectorAll(".shadow-bulk-case:checked")].map(x=>({case_id:x.dataset.caseId,evidence_sha256:x.dataset.digest}));if(!items.length||!data?.run)return notice("Select at least one held case.",true);if(confirm("Confirm "+items.length+" selected cases have this sufficient hold? This is not independent validation or approval to apply."))act("shadow-bulk-feedback",{run_id:data.run.id,reason,items,confirmed:true});};
$("legacy-reassess").onclick=()=>{const limit=Number($("legacy-limit").value);if(!Number.isInteger(limit)||limit<1||limit>25)return notice("Choose 1–25.",true);if(confirm("Reassess recent stale scores using configured model routing and preserve prior scores?"))act("legacy-reassessment",{limit,confirmed:true});};
$("calibration-run").onclick=()=>{const limit=Number($("calibration-limit").value);if(!Number.isInteger(limit)||limit<2||limit>10||!$("calibration-consent").checked)return notice("Choose 2–10 cases and confirm cloud consent.",true);$("calibration-consent").checked=false;act("scoring-calibration",{limit,confirmed:true});};
$("shadow-repair").onclick=()=>{const limit=Number($("shadow-repair-limit").value);if(!Number.isInteger(limit)||limit<1||limit>25)return notice("Choose 1–25 per stage.",true);if(confirm("Repair up to "+limit+" postings per stage using permitted retrieval (including enabled Dice details) and configured scoring? Existing evidence is retained; no applications will be submitted."))act("shadow-repair",{limit,confirmed:true});};
$("shadow-run").onclick=()=>startShadow(false);
$("shadow-inspect").onclick=()=>startShadow(true);
$("shadow-stop").onclick=()=>act("stop");
function renderSnapshot(){if(!snapshot)return;const report=snapshot.report||{},inv=report.inventory||{},q=report.review||{},counts=q.counts||{},apps=report.applications||{};
 $("metrics").replaceChildren(metric("Known postings",inv.total),metric("Scored postings",inv.scored),metric("Awaiting scoring",inv.score_ready),metric("Need full descriptions",inv.needs_description),metric("Excluded unscored",inv.excluded_unscored),metric("Matches to review",counts.match_review),metric("Documents to review",counts.documents_review),metric("Ready for manual application",(counts.ready_to_apply||0)+(counts.manual||0)),metric("Recorded applied jobs",inv.applied));
 $("queue-count").textContent=counts.match_review||0;$("queue-summary").textContent=(q.shown||0)+" shown · "+(q.preference_count||0)+" rated postings · "+(q.incomplete_count||0)+" incomplete listings · "+(q.closed_postings||[]).length+" closed · "+(q.archive_count||0)+" archived · "+(q.automatic_duplicate_count||0)+" duplicate listings (show saved decisions to inspect)";$("budgets").replaceChildren();for(const [k,v] of Object.entries(report.budgets||{})){const row=el("div",null,"budget-label");row.append(el("span",nice(k)),el("small",v.limit==null?v.used+" · no daily ceiling":v.used+" / "+v.limit));$("budgets").append(row);if(v.limit!=null&&v.limit>0){const p=el("progress");p.max=v.limit;p.value=Math.min(v.used,p.max);p.setAttribute("aria-label",nice(k));$("budgets").append(p);}}
 const sa=report.scoring_activity||{};const diag=$("scoring-activity");diag.replaceChildren();for(const [k,label] of [["successful","Successful assessments"],["failed","Failed or stale assessments"],["unclassified","Failed-stage work (unclassified)"],["interrupted","Interrupted reservations (unverified)"],["in_flight","In-flight reserved work"],["retry_deferred","Postings in retry cooldown"],["cloud_requests","Cloud requests (recorded)"],["local_requests","Local requests (recorded)"]]){const row=el("div",null,"budget-label");row.append(el("span",label),el("strong",sa[k]??0));diag.append(row);}diag.append(el("small","Request counts include retries and fallback calls; older or interrupted stages may lack request records."));
 $("next").replaceChildren();for(const [k,text] of [["inspection","Ready for form inspection"],["manual","Manual application routes"],["match_review","Matches to review"],["materials_needed","Approved jobs to prepare"],["documents_review","Documents to review"],["ready_to_apply","Ready to apply"],["answer_approval_needed","Require approved answers"],["route_approval_needed","Require employer permission"],["held","Held applications"]]){const row=el("div",null,"budget-label");row.append(el("span",text),el("strong",counts[k]||0));$("next").append(row);}
 table($("runs"),["Started","State"],(snapshot.runs||[]).map(r=>[r.started,nice(r.state)]));
 table($("source-list"),["Provider","Mode","Registered","Attempted ever","Success in 24h","New jobs"],(report.discovery?.registry||[]).map(r=>[r.provider,nice(r.mode),r.registered,r.attempted,r.succeeded_last_day,r.new_jobs]));
 $("yield-note").textContent="Stored postings by source · matches scored at least "+(report.discovery?.match_threshold??"configured threshold")+"/10. Historical counts include closed or rejected postings; discovery date is not publication date.";
 table($("source-yield"),["Source","Known","Scored","Matches","Match rate","Awaiting score","Incomplete","Applied"],(report.discovery?.inventory_yield||[]).map(x=>[x.source,x.known,x.scored,x.matches,x.match_rate==null?"Not scored":x.match_rate+"%",x.pending,x.incomplete,x.applied]));
 const dc=q.dice_details_counts||{};$("dice-incomplete-count").textContent="Dice details: "+(dc.available||0)+" available · "+(dc.queued||0)+" queued · "+(dc.failed||0)+" failed (select to retry).";
 const incomplete=$("dice-only").checked?q.dice_incomplete_sample:q.incomplete_sample;
 table($("incomplete"),["Posting & excerpt","Source","Location / pay","Next action"],(incomplete||[]).map(j=>{
 const a=el("div",null,"actions");
 if(j.dice_details){const b=button(j.dice_details==="queued"?"Description queued":j.dice_details==="failed"?"Retry full description":"Fetch full description",()=>act("dice-details",{url:j.url,posting_hash:j.posting_hash,confirmed:true}),"primary","review");if(j.dice_details==="queued")b.disabled=true;a.append(b);}
 a.append(button("View job & documents",()=>details(j.url),"secondary",true),
 button("Add description",()=>{const description=prompt("Paste the full job description (not a summary)");if(description){const approve=confirm("Approve this exact description for tailoring now? Cancel saves the description for normal scoring.");act("description",{url:j.url,posting_hash:j.posting_hash,description,approve});}},"secondary","review"),
 button(j.approved?"Provisionally approved":"Approve provisionally",()=>decide(j,"approve"),"secondary","review"),
 button("Mark as applied",()=>markApplied(j),"secondary","review"),
 button("Reject with feedback",()=>openFeedback(j,true),"secondary","review"),button("Reject job",()=>decide(j,"dismiss"),"secondary","review"),button("Mark as duplicate",()=>openDuplicate(j),"secondary","review"),button("Posting closed",()=>closePosting(j),"secondary","review"),...availabilityButtons(j));
 const preview=el("div");preview.append(link(j.application_url||j.url,j.title),el("p",j.description||"No source excerpt"),el("small",[(j.preflight?.title_hits||[]).concat(j.preflight?.description_hits||[]).join(", "),freshnessText(j)].filter(Boolean).join(" · ")));return [preview,j.site,[j.location,j.salary||"Salary not disclosed"].filter(Boolean).join(" · "),a];
 }));
 table($("dice-tracking"),["Selected posting","Retrieval / assessment status","Fit","Actions"],(q.dice_tracking||[]).map(j=>{const actions=el("div",null,"actions");actions.append(button("View job & documents",()=>details(j.url),"secondary",true),link(j.url,"Open posting"));if(j.can_retry)actions.append(button("Retry full description",()=>act("dice-details",{url:j.url,posting_hash:j.posting_hash,confirmed:true}),"secondary","review"));if(j.has_description&&j.status.startsWith("Scored below"))actions.append(button("Approve for preparation",()=>decide(j,"approve"),"secondary","review"));return [j.title,j.status+(j.legacy?" (older stored listing; selection unknown)":""),j.fit_score==null?"Not scored":j.fit_score+"/10",actions];}));
 renderPurpose(q,apps);if(!$("inventory").hidden){renderJobs();renderAdaptive();}renderHistory();if(!$("analytics").hidden)renderEmployment();if(!$("shadow").hidden)renderShadow();
}
async function duplicateSearch(){
 if(!duplicateJob)return;
 const original=duplicateJob;
 try{
  const data=await api("duplicate-search",{url:original.url,term:$("duplicate-term").value});
  if(duplicateJob!==original)return;
  const results=$("duplicate-results");results.replaceChildren();
  for(const j of data.jobs||[]){
   const panel=el("article",null,"job");
   panel.append(el("h3",j.title||"Untitled"),el("p",[j.company?j.company+" ("+j.company_basis+")":"Employer unknown",j.site,j.location,j.salary||"Pay unknown"].filter(Boolean).join(" · ")),el("p",(j.statuses||[]).join(" · ")),el("p","Duplicate confidence: "+j.confidence+"% (rule-based)"),el("p","Match evidence: "+(j.reasons||[]).join("; ")),el("p",(j.warnings||[]).join("; ")),
    link(j.application_url||j.url,"Open original posting"),
    button("It's this one",async()=>{
      if(await act("duplicate",{url:original.url,target:j.url,posting_hash:original.posting_hash,target_hash:j.posting_hash,confirmed:true})){$("duplicate-dialog").close();duplicateJob=null;}
    },"primary","review"));
   if(j.group_size>1)panel.append(el("p",j.group_size+" linked listings"+(j.same_identity?" · Already linked":"")));
   results.append(panel);
  }
  if(!results.children.length)empty(results,"No results. Try a shorter title or the employer name.");
 }catch(e){notice(e.message,true);}
}
function openDuplicate(j){duplicateJob=j;$("duplicate-title").textContent=[j.title||"Posting",j.company,j.salary,j.location].filter(Boolean).join(" · ");$("duplicate-term").value="";$("duplicate-results").replaceChildren();$("duplicate-dialog").showModal();duplicateSearch();}
$("close-duplicate").onclick=()=>{$("duplicate-dialog").close();duplicateJob=null;};
$("duplicate-search").onclick=duplicateSearch;
$("duplicate-term").onkeydown=e=>{if(e.key==="Enter")duplicateSearch();};
function assessmentText(raw){
 if(!raw)return "Not scored";
 const lines=raw.split("\n");
 const provider=lines[0].match(/^\[([^\]]+)\]$/);
 if(!provider)return "Earlier assessment (legacy format; may be incomplete). Request reassessment for a complete result.\n\n"+raw;
 const keywords=lines[1]||"";
 const summary=[],sections=[];
 for(const l of lines.slice(2)){
   if(l.startsWith("Career context: ")){sections.push("CAREER CONTEXT SUPPLIED\n"+l.slice("Career context: ".length));continue;}
   const match=l.match(/^(Components|Gaps|Flags): (.*)$/);
   if(!match){summary.push(l);continue;}
   try{
    const v=JSON.parse(match[2]);
    if(match[1]==="Components")sections.push("SCORE BREAKDOWN\n"+Object.entries(v).map(([k,n])=>nice(k)+": "+n+"/10").join("\n"));
    else sections.push((match[1]==="Gaps"?"QUALIFICATION GAPS":"ELIGIBILITY / REVIEW FLAGS")+"\n"+(v.length?v.map(x=>"• "+x).join("\n"):"None reported"));
   }catch{sections.push(l);}
 }
 return ["MATCHING SKILLS\n"+(keywords||"None reported"),"ASSESSMENT\n"+summary.join("\n"),...sections,"Scoring model: "+provider[1]].join("\n\n");
}
function markApplied(j){if(!confirm("Did you actually submit this application?"))return;const used=j.state==="ready_to_apply"&&j.bundle_id&&confirm("Did you submit the exact approved JobGetter documents without edits? Cancel records the application with unknown/external documents.");return act("manual",{url:j.url,confirmed:true,posting_hash:j.posting_hash,used_bundle_id:used?j.bundle_id:null});}
function decide(j,decision,until){return act("decision",{url:j.url,posting_hash:j.posting_hash,decision,until});}
function closePosting(j){
 if(confirm("Mark this posting unavailable? Its fit score and preferences will be preserved."))act("availability",{action:"close",url:j.url,posting_hash:j.posting_hash,confirmed:true});
}
function freshnessText(j){
 const f=j.freshness;if(!f)return "Posting age unknown";
 const age=f.age_hours==null?"Age unknown":f.age_hours<24&&f.age_basis==="posted"&&f.bucket==="just_posted"?"Just posted ("+Math.floor(f.age_hours)+"h ago)":f.bucket==="posted_today"?"Posted today (date only)":(f.age_basis==="posted"?"Posted ":"First seen ")+Math.floor(f.age_hours/24)+"d ago"+(f.age_basis==="first_seen"?" (publication unknown)":"");
 return age+" · "+nice(f.availability)+(f.last_verified_at?" · Verified "+f.last_verified_at.slice(0,10):"")+(f.adjustment?" · Priority "+(f.adjustment>0?"+":"")+f.adjustment:"")+(f.verification_requested?" · Revalidation queued":"");
}
function autonomyText(a){
 if(!a)return "Autonomy eligibility unavailable";
 return (a.eligible?"Autonomy eligible — screening only, not authorized to submit":"Autonomy held — "+(a.reasons||[]).join("; "))+(a.raw_fit_basis_points==null?"":" · Raw fit "+(a.raw_fit_basis_points/100).toFixed(2)+"/10");
}
function availabilityButtons(j,archived=false){
 const save=action=>act("availability",{action,url:j.url,posting_hash:j.posting_hash,confirmed:true});
 const result=[];
 if(!archived)result.push(button("Expire",()=>{if(confirm("Archive this posting without changing its score or rejection feedback?"))save("expire");},"secondary","review"));
 result.push(button(j.freshness?.verification_requested?"Revalidation queued":"Revalidate",()=>{if(confirm("Queue a read-only availability check where supported? Start continuous search or run once to process it. For unsupported sources, open the posting and use Confirm active."))save("revalidate");},"secondary","review"));
 result.push(button("Confirm active",()=>{if(confirm("Have you opened this exact requisition and confirmed it is still accepting applications?"))save("confirm_active");},"secondary","review"));
 return result;
}
function regenerate(j){
 const guidance=prompt("Optional revision guidance. Only verified career facts can be used. Leave blank for a new draft.");
 if(guidance!==null)act("regenerate",{url:j.url,posting_hash:j.posting_hash,guidance,confirmed:true});
}
async function openMaterialFolder(d){
 try{const result=await api("material-folder",{url:d.url,bundle_id:d.bundle_id});
 notice(result.status==="opened"?"Opened application folder: "+result.path:"Application folder: "+result.path);

 }catch(e){notice(e.message,true);}
}
function materialModeLabel(mode){
 return ({original:"Original résumé fallback",reordered:"Approved bullet reordering",creative:"AI-tailored draft",creative_cover:"Original résumé + tailored cover letter"})[mode]||"Prepared documents";
}
function provenanceText(d){
 if(!d.provenance)return "";
 const p=d.provenance;
 const format=(text,refs)=>text+"\nEvidence: "+refs.map(r=>r+": "+(p.evidence[r]?.statement||"Unavailable")+(p.evidence[r]?.context?" ("+p.evidence[r].context+")":"")).join("; ");
 return "\nFACT REVIEW (model checked; confirm personally)\n"+[
 ...p.plan.rewrites.map(r=>format(r.text,[r.id])),
 ...p.plan.profile.map(r=>format(r.text,r.refs)),
 ...p.plan.cover.map(r=>format(r.text,r.refs))
 ].join("\n\n");
}
async function beginApplication(j){
 if(!confirm("Open the approved application documents and employer posting? This records a start, not a submission."))return;
 try{const r=await api("begin-application",{url:j.url,posting_hash:j.posting_hash,bundle_id:j.bundle_id,confirmed:true});notice("Application started. "+(r.folder_status==="opened"?"Folder opened. ":"Folder: "+r.path+" · ")+(r.browser_opened?"Posting opened.":"Use Open posting if the browser did not open."));await poll();}catch(e){notice(e.message,true);}
}
async function applicationReference(j){
 try{const r=await api("application-reference",{url:j.url,posting_hash:j.posting_hash});const root=$("reference-answers");root.replaceChildren();for(const a of r.answers){const panel=el("article",null,"job");panel.append(el("h3",a.question),el("p",a.answer||"Requires your answer"),el("p",a.basis));if(a.answer)panel.append(button("Copy answer",async()=>{try{await navigator.clipboard.writeText(a.answer);notice("Answer copied.");}catch(e){notice(e.message,true);}},"secondary",true));root.append(panel);} $("reference-dialog").showModal();}catch(e){notice(e.message,true);}
}
function handoffOutcome(j,outcome){
 const note=prompt("Optional note about this outcome (do not include sensitive information).");
 if(note!==null)act("handoff-outcome",{url:j.url,posting_hash:j.posting_hash,outcome,note,confirmed:true});
}
$("close-reference").onclick=()=>$("reference-dialog").close();
function purposeCard(j){
 const card=el("article",null,"job purpose-card"),top=el("div",null,"job-top"),left=el("div");
 left.append(el("h3",j.title||"Untitled posting"),el("p",[j.company,j.location,j.salary||"Pay not disclosed",j.site].filter(Boolean).join(" · ")),el("small",freshnessText(j)));
 const fit=j.professional_fit;
 top.append(left,el("span",fit?(fit.basis_points/100).toFixed(2)+"/10 professional fit":j.score==null?"Unscored":j.score+"/10 review score","score"));
 card.append(top);
 return card;
}
function renderPurpose(q,apps){
 const counts=q.counts||{},sample=key=>q.state_samples?.[key]||(q.jobs||[]).filter(j=>j.state===key);
 const target=$("purpose-jobs"),attention=$("attention-jobs");
 target.replaceChildren();attention.replaceChildren();
 const matches=sample("match_review");
 $("purpose-status").textContent=(counts.match_review||0)+" matches to review"+(matches.length<(counts.match_review||0)?" · showing "+matches.length+" at a time":"")+". "+(counts.materials_needed||0)+" approved jobs awaiting preparation.";
 for(const j of matches){
  const card=purposeCard(j),actions=el("div",null,"actions");
  const summary=(j.assessment_summary||"").split("\n").filter(l=>!/^\[|^(Components|Gaps|Flags|Career context):/.test(l)).join(" ").slice(0,600);
  if(summary)card.append(el("p",summary));
  card.append(el("p",j.autonomy?.eligible?"Meets autonomy screening; automatic submission is off.":"Automatic application held. Your Yes records manual intent only."));
  actions.append(button("Yes, apply",()=>act("review-choice",{url:j.url,posting_hash:j.posting_hash,choice:"yes"}),"primary","review"),button("No",()=>openFeedback(j,true),"danger","review"),button("Later",()=>act("review-choice",{url:j.url,posting_hash:j.posting_hash,choice:"later"}),"secondary","review"),button("View details",()=>details(j.url),"secondary",true));
  const more=el("details");more.append(el("summary","Other actions"),el("p",autonomyText(j.autonomy)),link(j.application_url||j.url,"Open posting"),button("Mark as duplicate",()=>openDuplicate(j),"secondary","review"),button("Posting closed",()=>closePosting(j),"secondary","review"),button("Mark as applied",()=>markApplied(j),"secondary","review"));
  card.append(actions,more);target.append(card);
 }
 if(!matches.length)empty(target,"No matches waiting for a decision. Start continuous search to find and score new jobs.");
 const keys=["documents_review","ready_to_apply","inspection","manual","answer_approval_needed","route_approval_needed"];
 const incomplete=(q.incomplete_sample||[]).filter(j=>j.approved);
 const failed=(q.dice_tracking||[]).filter(j=>j.can_retry);
 const total=keys.reduce((n,k)=>n+(counts[k]||0),0)+(apps.unresolved||[]).length;
 $("attention-count").textContent=total||"";
 for(const key of keys)for(const j of sample(key)){
  const card=purposeCard(j),actions=el("div",null,"actions");
  card.append(el("p",j.reason));
  if((key==="ready_to_apply"&&j.guarded_ready||key==="inspection")&&state.busy)card.append(el("small","Stop continuous search safely before starting final submission review."));
  if(key==="documents_review")actions.append(button("Review documents",()=>details(j.url),"primary",true));
  else if(key==="ready_to_apply"||key==="inspection"){
   if(j.guarded_ready||key==="inspection")actions.append(button("Review & submit",()=>act("application",{url:j.url,submit:true}),"primary"));
   else actions.append(button("Open application",()=>beginApplication(j),"primary","review"));
  }else if(key==="answer_approval_needed"||key==="route_approval_needed")actions.append(button("Review settings",()=>setPage("settings"),"primary",true));
  else actions.append(link(j.application_url||j.url,"Open posting"));
  actions.append(button("View details",()=>details(j.url),"secondary",true),button("Mark as applied",()=>markApplied(j),"secondary","review"),button("Posting closed",()=>closePosting(j),"secondary","review"),button("No",()=>openFeedback(j,true),"secondary","review"));
  card.append(actions);attention.append(card);
 }
 if(counts.materials_needed){const card=el("article",null,"panel");card.append(el("h2","Preparing approved jobs"),el("p",counts.materials_needed+" waiting. Continuous search prepares them using approved source files."),button("Prepare now",()=>act("run",{materials_only:true}),"primary"),button("Check résumé approval",()=>setPage("settings"),"secondary",true));attention.append(card);}
 for(const j of incomplete){const card=purposeCard(j);card.append(el("p","Approved provisionally; full description still needed."),button("Add description",()=>{const description=prompt("Paste the full job description");if(description)act("description",{url:j.url,posting_hash:j.posting_hash,description,approve:true});},"primary","review"),button("View details",()=>details(j.url),"secondary",true));if(j.dice_details&&j.dice_details!=="queued")card.append(button("Fetch full description",()=>act("dice-details",{url:j.url,posting_hash:j.posting_hash,confirmed:true}),"secondary","review"));attention.append(card);}
 for(const j of failed){const card=purposeCard(j);card.append(el("p","Selected description recovery needs retry."),button("Retry full description",()=>act("dice-details",{url:j.url,posting_hash:j.posting_hash,confirmed:true}),"secondary","review"));attention.append(card);}
 if(!attention.children.length)empty(attention,"Nothing needs your attention right now.");
}
$("diagnostic-export").onclick=async()=>{try{const res=await fetch("/api/diagnostic-bundle",{headers:{"X-JobGetter-Session":token},cache:"no-store"});if(!res.ok)throw Error("Diagnostic export unavailable.");const url=URL.createObjectURL(await res.blob()),a=el("a");a.href=url;a.download="jobgetter-diagnostics.zip";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){notice(e.message,true);}};
function renderJobs(){if(!snapshot)return;const q=snapshot.report.review||{},term=$("search").value.toLowerCase(),filter=$("filter").value;
 $("jobs").replaceChildren();let matches=((filter&&q.state_samples?.[filter])||q.jobs||[]).filter(j=>(!filter||j.state===filter)&&[j.title,j.site,j.location,j.salary].join(" ").toLowerCase().includes(term));
 if($("show-archive").checked)matches=[];
 for(const j of matches){const card=el("article",null,"job"),top=el("div",null,"job-top"),left=el("div");left.append(el("h3",j.title||"Untitled posting"),el("p",[j.company,j.site,j.location,j.salary||"Salary not disclosed"].filter(Boolean).join(" · ")));top.append(left,el("span",j.score==null?"Unscored":j.score+"/10 fit","score"));if(j.preference){const adj=j.preference.adjustment;left.append(el("p","Preference: "+(adj>0?"+":"")+adj+" · "+j.preference.reason+(j.preference.feedback?" · "+nice(j.preference.feedback.rating):"")));}const actions=el("div",null,"actions");actions.append(button("View job & documents",()=>details(j.url),"secondary",true),link(j.application_url||j.url,"Open posting"));if(j.posting_hash)actions.append(button("Match feedback",()=>openFeedback(j),"secondary","review"),button("Mark as duplicate",()=>openDuplicate(j),"secondary","review"),button(j.rescore_pending?"Reassessment queued":"Reassess fit",()=>act("rescore",{url:j.url,posting_hash:j.posting_hash}),"secondary","review"));
 if(j.state==="match_review")actions.append(button("Approve for tailoring",()=>decide(j,"approve"),"primary","review"));
 if(j.state==="materials_needed")actions.append(button("Prepare approved jobs",()=>act("run",{materials_only:true}),"primary"));
 if(j.state==="ready_to_apply")actions.append(button(j.handoff?.state==="started"?"Resume application":"Begin application",()=>beginApplication(j),"primary","review"));
 if(j.bundle_id)actions.append(button("Application answers",()=>applicationReference(j),"secondary",true));
 if(j.state==="documents_review")actions.append(button("Review documents",()=>details(j.url),"primary",true));
 if(j.bundle_id){actions.append(button("Open application folder",()=>openMaterialFolder(j),"primary",true));if(j.state!=="documents_review")actions.append(button("Copy cover letter",()=>copyCover(j),"secondary",true));}
 if(j.bundle_id||j.state==="materials_needed")actions.append(button(j.regeneration_pending?"Regeneration queued":"Regenerate tailored documents",()=>regenerate(j),"secondary"));
 if(j.state==="inspection"){actions.append(button("Inspect form",()=>act("application",{url:j.url,submit:false})),button("Review & submit",()=>act("application",{url:j.url,submit:true}),"primary"));}if(j.direct_route)actions.append(button("Refresh posting",()=>{if(confirm("Refresh this exact requisition? Its old assessment is retained in history and it must be rescored and prepared again."))act("refresh-posting",{url:j.url,confirmed:true});}));
 if(j.bundle_id)actions.append(button("Application blocked",()=>handoffOutcome(j,"blocked"),"secondary","review"));
 actions.append(button("Mark as applied",()=>markApplied(j),"secondary","review"),button("Posting closed",()=>closePosting(j),"secondary","review"),button("Reject with feedback",()=>openFeedback(j,true),"secondary","review"),button("Reject job",()=>decide(j,"dismiss"),"secondary","review"),button("Review later",()=>{const d=prompt("Defer until (YYYY-MM-DD)");if(d)decide(j,"defer",d);},"secondary","review"));actions.append(...availabilityButtons(j));card.append(top,el("span",nice(j.state),"tag"),el("p",j.reason),el("p",autonomyText(j.autonomy)),el("small",j.provider_qualification?j.provider_qualification.label+" · "+j.provider_qualification.reason:"Application provider not assessed"),el("small",freshnessText(j)));if(j.discovered_at)card.append(el("small","Discovered "+j.discovered_at.slice(0,10)+" (not publication date)"));if(j.material_mode)card.append(el("span",materialModeLabel(j.material_mode),"tag"));if(j.handoff)card.append(el("p","Application progress: "+nice(j.handoff.state)+(j.handoff.note?" · "+j.handoff.note:"")));card.append(actions);$("jobs").append(card);}
 if(!matches.length&&!$("show-archive").checked)empty($("jobs"),"No matching jobs in the current review snapshot.");
 if($("show-archive").checked){
 const box=el("article",null,"panel");box.append(el("h2","Expired / archived postings ("+(q.archive_count||0)+")"),el("p","Age-based archives are not confirmed closed. Scores, feedback and posting history are retained. Showing up to 500 most recently archived."));
 for(const j of (q.archived_postings||[]).filter(j=>[j.title,j.site].join(" ").toLowerCase().includes(term))){
 const card=el("article",null,"job"),actions=el("div",null,"actions");
 card.append(el("h3",j.title||j.url),el("p",nice(j.freshness?.archive_reason)+" · "+(j.fit_score==null?"Unscored":j.fit_score+"/10 fit")),el("small",freshnessText(j)));
 actions.append(link(j.application_url||j.url,"Open posting"),button("View job & documents",()=>details(j.url),"secondary",true),button("Match feedback",()=>openFeedback(j),"secondary","review"),...availabilityButtons(j,true),button("Posting closed",()=>closePosting(j),"secondary","review"));
 card.append(actions);box.append(card);
 }$("jobs").append(box);}

 if($("show-deferred").checked){const box=el("article",null,"panel");box.append(el("h2","Saved review decisions"));for(const j of snapshot.decisions||[]){const row=el("div",null,"budget-label");row.append(el("span",(j.title||j.job_url)+" · "+nice(j.decision)+(j.until_day?" until "+j.until_day:"")),button("Restore",()=>act("decision",{url:j.job_url,decision:"restore"}),"secondary","review"));box.append(row);}for(const d of q.automatic_duplicates||[]){const row=el("div",null,"budget-label");row.append(el("span","Same job identity · suppressed listing"),link(d.duplicate_url,"Suppressed listing"),link(d.canonical_url,"Retained listing"),button("View suppressed job",()=>details(d.duplicate_url),"secondary",true));box.append(row);}for(const d of q.manual_duplicates||[]){const row=el("div",null,"budget-label");row.append(el("span",(d.title||d.duplicate_url)+" → "+(d.canonical_title||d.canonical_url)+" · Duplicate"),link(d.canonical_url,"Linked listing"),button("Undo association",()=>act("duplicate",{url:d.duplicate_url,target:d.canonical_url,confirmed:true,restore:true}),"secondary","review"));box.append(row);}for(const j of q.closed_postings||[]){const row=el("div",null,"budget-label");row.append(el("span",(j.title||j.job_url)+" · Posting closed · "+(j.fit_score==null?"Unscored":j.fit_score+"/10 fit")),link(j.job_url,"Posting"),button("Match feedback",()=>openFeedback({...j,url:j.job_url}),"secondary","review"),button("Reopen posting",()=>{if(confirm("Have you verified this exact requisition is accepting applications again?"))act("availability",{action:"reopen",url:j.job_url,posting_hash:j.posting_hash,confirmed:true});},"secondary","review"));box.append(row);}$("jobs").append(box);}
}
const reasonLabels={salary:"Insufficient compensation",location:"Location or work arrangement",stack:"Wrong technology stack",seniority:"Wrong seniority",role:"Wrong type of work",misleading:"Misleading title",industry:"Employer or industry preference",other:"Other"};
function openFeedback(j,reject=false){feedbackJob=j;$("feedback-rating").parentElement.hidden=reject;$("save-feedback").hidden=reject;$("feedback-title").textContent=j.title||"Posting";$("feedback-rating").value=reject?"poor":j.preference?.feedback?.rating||"good";const target=$("feedback-reasons");target.replaceChildren();for(const [key,label] of Object.entries(reasonLabels)){const row=el("label"),input=el("input");input.type="checkbox";input.value=key;input.checked=(j.preference?.feedback?.reasons||[]).includes(key);row.append(input,document.createTextNode(" "+label));target.append(row);}$("feedback-note").value=j.preference?.feedback?.note||"";$("match-feedback").showModal();}
$("close-feedback").onclick=()=>{$("match-feedback").close();feedbackJob=null;};
async function saveFeedback(reject=false){if(reject&&!["poor","irrelevant"].includes($("feedback-rating").value)){$("feedback-rating").value="poor";}if(!feedbackJob||(state.busy&&!["daily","continuous"].includes(state.kind)))return;try{await api("match-feedback",{url:feedbackJob.url,posting_hash:feedbackJob.posting_hash,rating:$("feedback-rating").value,note:$("feedback-note").value,reasons:[...$("feedback-reasons").querySelectorAll("input:checked")].map(x=>x.value),reject});$("match-feedback").close();feedbackJob=null;lastResult=null;await poll();}catch(e){notice(e.message,true);}}
$("save-feedback").onclick=()=>saveFeedback(false);$("reject-feedback").onclick=()=>saveFeedback(true);
function renderHistory(){if(!snapshot)return;const term=$("history-search").value.toLowerCase(),holds=snapshot.report.applications?.unresolved||[];
 table($("holds"),["Attempt","Posting","Status","Reconcile"],holds.map(h=>{const a=el("div",null,"actions");if(["uncertain","reserved_recovered"].includes(h.state)){for(const [label,outcome] of [["Confirmed applied","applied"],["Confirmed not submitted","not-submitted"]])a.append(button(label,()=>{if(confirm("Confirm the actual employer outcome, not an assumption?"))act("reconcile",{id:h.id,outcome,confirmed:true});}));}else a.append(el("span","Recovery required"));return [h.id,link(h.job_url,"Open posting"),nice(h.state),a];}));
 const rows=[...(snapshot.history||[]).map(x=>({title:x.title||x.job_url,url:x.job_url,state:x.state,at:x.updated_at,evidence:x.evidence})),...(snapshot.legacy||[]).map(x=>({title:x.title||x.url,url:x.url,state:"legacy applied",at:x.applied_at,evidence:x.verification_confidence}))];
 const events=snapshot.report.review?.handoff_history||[];
 table($("handoff-history"),["Posting","Manual progress","Updated","Note"],events.filter(x=>[x.title,x.state,x.note].join(" ").toLowerCase().includes(term)).map(x=>[link(x.job_url,x.title||x.job_url),nice(x.state),x.at,x.note||""]));
 table($("history-list"),["Posting","State","Updated","Evidence","Outcome"],rows.filter(x=>[x.title,x.state,x.evidence].join(" ").toLowerCase().includes(term)).map(x=>{const a=el("div",null,"actions");if(["submitted","manual_applied","legacy applied"].includes(x.state))for(const [label,outcome] of [["Interview requested","interview_requested"],["Employer rejected","employer_rejected"],["Offer received","offer_received"],["Other employer response","employer_response"]])a.append(button(label,async()=>{try{const d=await api("job-detail",{url:x.url});handoffOutcome(d,outcome);}catch(e){notice(e.message,true);}},"secondary","review"));return [link(x.url,x.title),nice(x.state),x.at,x.evidence||"Not recorded",a];}));
}
async function copyCover(d){try{const res=await fetch("/api/material-file",{method:"POST",headers:{"X-JobGetter-Session":token,"Content-Type":"application/json"},body:JSON.stringify({url:d.url,bundle_id:d.bundle_id,name:"cover.txt"}),cache:"no-store"});if(!res.ok)throw Error("Materials changed or unavailable; reopen details.");await navigator.clipboard.writeText(await res.text());notice("Cover letter copied.");}catch(e){notice(e.message,true);}}
async function details(url){try{const d=await api("job-detail",{url});const actions=$("detail-actions");actions.replaceChildren();if(d.bundle_id)actions.append(button("Open application folder",()=>openMaterialFolder(d),"primary",true));if(d.cover)actions.append(button("Copy cover letter",async()=>{try{const res=await fetch("/api/material-file",{method:"POST",headers:{"X-JobGetter-Session":token,"Content-Type":"application/json"},body:JSON.stringify({url:d.url,bundle_id:d.bundle_id,name:"cover.txt"}),cache:"no-store"});if(!res.ok)throw Error("Materials changed or unavailable; reopen details.");await navigator.clipboard.writeText(await res.text());notice("Cover letter copied.");}catch(e){notice(e.message,true);}},"secondary",true));const review=snapshot?.report?.review||{};const job=Object.values(review.state_samples||{}).flat().concat(review.jobs||[]).find(j=>j.url===d.url);if(d.possible_duplicates?.length){const hints=el("div",null,"panel");hints.append(el("strong","Possible similar postings (not confirmed duplicates)"));for(const x of d.possible_duplicates)hints.append(el("p",[x.title,x.company,x.site,x.location,x.salary,(x.statuses||[]).join(", ")].filter(Boolean).join(" · ")),link(x.url,"Compare posting"));hints.append(button("Compare for duplicate",()=>{$("details").close();openDuplicate(job||d);},"secondary","review"));actions.append(hints);}
 if(job?.state==="documents_review"&&d.bundle_id===job.bundle_id)actions.append(button("Approve documents",()=>{if(confirm("I reviewed the exact resume and cover letter and approve their use.")){ $("details").close();act("document-approval",{url:d.url,posting_hash:job.posting_hash,bundle_id:d.bundle_id,confirmed:true});}},"primary","review"));
 if(d.material_mode)actions.append(el("span",materialModeLabel(d.material_mode),"tag"));$("detail-title").textContent=d.title||"Job details";$("detail-content").textContent=[d.location,d.salary||"Salary not disclosed","\nPOSTING\n"+(d.full_description||(d.description?"INCOMPLETE SOURCE EXCERPT (not a verified full posting):\n"+d.description:"No description")),d.identity_disposition?"\nJOB IDENTITY: "+nice(d.identity_disposition[0]):"",d.identity_feedback?"\nSHARED MATCH FEEDBACK: "+nice(d.identity_feedback.rating)+" · "+d.identity_feedback.note:"",d.shared_description?"\nLINKED LISTING DESCRIPTION (source: "+d.shared_description.url+"; not used as this posting's verified evidence)\n"+d.shared_description.description:"","\nAUTONOMY SCREENING\n"+autonomyText(d.autonomy),"\nFIT ASSESSMENT\n"+assessmentText(d.score_reasoning),d.resume?"\nPREPARED RESUME TEXT — REVIEW BEFORE USE\n"+d.resume:"",d.cover?"\nPREPARED COVER\n"+d.cover:"",provenanceText(d)].join("\n");$("details").showModal();}catch(e){notice(e.message,true);}}
function careerContent(){
 return {category:$("career-category").value,kind:$("career-kind").value,statement:$("career-statement").value,context:$("career-context").value,evidence:$("career-evidence").value};
}
function careerButtons(){
 const disabled=!!state.busy||careerSaving;
 for(const id of ["career-import","career-new","career-mode","career-draft","career-approve"])$(id).disabled=disabled;
}
function renderCareer(){
 if(!careerData)return;
 const facts=careerData.facts,term=$("career-search").value.toLowerCase(),filter=$("career-filter").value,list=$("career-list");
 $("career-count").textContent=facts.filter(f=>f.status==="approved").length+" approved · "+facts.filter(f=>f.status==="draft").length+" drafts · "+facts.filter(f=>f.status==="retired").length+" retired";
 list.replaceChildren();
 for(const fact of facts){
  const c=fact.content;
  if(filter&&fact.status!==filter)continue;
  if(term&&![fact.id,c.statement,c.context,c.category,c.kind].join(" ").toLowerCase().includes(term))continue;
  const card=el("article",null,"job"),actions=el("div",null,"actions");
  card.append(el("h3",c.statement),el("p",[nice(fact.status),nice(c.category),nice(c.kind),fact.id+"@"+fact.revision].join(" · ")));
  if(c.context)card.append(el("p",c.context));
  actions.append(button("Review / edit",()=>editCareer(fact),"secondary",true));
  if(fact.status!=="retired")actions.append(button("Retire fact",()=>{if(confirm("Retire this fact? It will not be supplied to future models; previous revisions and materials remain."))writeCareer({action:"retire",id:fact.id,expected_revision:fact.revision,confirmed:true});}));
  card.append(actions);list.append(card);
 }
 if(!list.children.length)empty(list,"No matching facts. Import résumé bullets or add your own.");
 careerButtons();
}
function setCareer(data){
 careerData=data;$("career-local").checked=data.local_only;renderCareer();
}
async function loadCareer(){
 const seq=++careerLoadSequence;
 try{const data=await api("career");if(seq===careerLoadSequence&&!careerSaving)setCareer(data);}
 catch(e){notice(e.message,true);}
}
async function writeCareer(body){
 if(careerSaving||state.busy)return false;
 careerSaving=true;++careerLoadSequence;careerButtons();
 try{const data=await api("career",body);setCareer(data);notice(body.action==="import"?"Imported "+data.result.added+" draft facts. Review and approve them individually.":"Career knowledge saved.");return true;}
 catch(e){notice(e.message,true);return false;}
 finally{careerSaving=false;careerButtons();renderCareer();}
}
async function editCareer(fact){
 careerEditing=fact;
 const c=fact?.content||{category:"experience",kind:"unclassified",statement:"",context:"",evidence:""};
 for(const k of Object.keys(c))$("career-"+k).value=c[k];
 $("career-attest").checked=false;
 $("career-editor-title").textContent=fact?fact.id+" · revision "+fact.revision:"New career fact";
 $("career-history").textContent="";
 $("career-editor").showModal();careerButtons();
 if(fact){
  try{const result=await api("career-history",{id:fact.id});
   if(careerEditing===fact&&$("career-editor").open)$("career-history").textContent=result.revisions.map(r=>"Revision "+r.revision+" · "+r.status+" · "+r.changed_at+"\n"+r.content.statement+"\n"+r.content.context+"\nFactual basis: "+r.content.evidence+"\nSource: "+JSON.stringify(r.source)).join("\n\n");
  }catch(e){notice(e.message,true);}
 }
}
async function saveCareer(approve){
 if(approve&&!$("career-attest").checked){notice("Confirm the exact fact before approving.",true);return;}
 if(await writeCareer({action:approve?"approve":"draft",id:careerEditing?.id??null,expected_revision:careerEditing?.revision??null,confirmed:approve,content:careerContent()}))$("career-editor").close();
}
$("career-reload").onclick=loadCareer;
$("career-import").onclick=()=>writeCareer({action:"import"});
$("career-new").onclick=()=>editCareer(null);
$("career-mode").onclick=()=>{if(careerData)writeCareer({action:"mode",revision:careerData.revision,local_only:$("career-local").checked});};
$("career-search").oninput=renderCareer;$("career-filter").onchange=renderCareer;
$("career-close").onclick=()=>$("career-editor").close();
$("career-draft").onclick=()=>saveCareer(false);$("career-approve").onclick=()=>saveCareer(true);
function discoveryButtons(){
 const disabled=!!state.busy||discoverySaving;
 $("discover-only").disabled=disabled;
 $("import-posting").disabled=discoverySaving||(state.busy&&!["daily","continuous"].includes(state.kind));
 for(const id of ["jobspy-controls","feed-controls","employer-controls"])for(const b of $(id).querySelectorAll("button"))b.disabled=disabled;
 for(const id of ["register-employer","save-search-terms"])$(id).disabled=disabled;
}
function discoveryDate(ts){return ts?new Date(ts*1000).toLocaleString():"Never";}
function renderDiscovery(){
 if(!discoveryData)return;
 $("jobspy-status").textContent=discoveryData.installed?"JobSpy installed ("+discoveryData.version+").":"JobSpy is not installed in this release. The normal Windows installer includes the discovery extras.";
 if(discoveryData.legacy_opt_in)$("jobspy-status").append(el("p","Legacy blanket opt-in is paused until permission is recorded for individual boards."));
 const root=$("jobspy-controls");root.replaceChildren();
 for(const source of discoveryData.sources){
  const card=el("article",null,"job"),actions=el("div",null,"actions");
  const status=source.paused_until?"Paused until "+discoveryDate(source.paused_until):!source.permission_recorded?"Permission not recorded":!source.enabled?"Disabled by configuration":!discoveryData.installed?"Dependency missing":"Configured (not proof of access)";
  card.append(el("h3",nice(source.name)),el("p",status),el("p","Last result: "+nice(source.last_status||"not attempted")+" · New jobs: "+source.new_total+" · Last success: "+discoveryDate(source.last_success)));
  if(source.basis)card.append(el("p","Recorded permission: "+source.basis));
  actions.append(link(source.website,"Open board manually"),link(source.rules,"Review access rules"),button(source.permission_recorded?"Disable / revoke permission":"Record permission and enable",()=>configureDiscovery(source),"secondary"));
  card.append(actions);root.append(card);
 }
 const select=$("import-source"),previous=select.value;
 select.replaceChildren();
 for(const s of discoveryData.manual_sources){const option=el("option",nice(s.name));option.value=s.name;select.append(option);}
 if(discoveryData.manual_sources.some(s=>s.name===previous))select.value=previous;
 updateImportLink();renderExpansion();discoveryButtons();
}
let termsLoaded=false,termsDirty=false;
function renderExpansion(){
 const e=discoveryData?.expansion;if(!e)return;
 const feeds=$("feed-controls");feeds.replaceChildren();
 for(const f of e.feeds){
  const card=el("article",null,"job"),actions=el("div",null,"actions");
  card.append(el("h3",nice(f.name)),el("p",f.enabled?"Enabled":f.credentials_ready?"Disabled":"Credentials missing"));
  if(f.required_variables.length)card.append(el("p","Required local environment variables: "+f.required_variables.join(", ")));
  actions.append(link(f.docs,"API documentation / registration"),button(f.enabled?"Disable feed":"Enable feed",()=>{if(!f.enabled&&!f.credentials_ready){notice("Set the required local environment variables and restart.",true);return;}if(confirm((f.enabled?"Disable ":"Enable ")+nice(f.name)+" for future discovery?"))saveExpansion({action:"toggle_feed",source:f.name,enabled:!f.enabled,confirmed:true});},"secondary"));
  card.append(actions);feeds.append(card);
 }
 const employers=$("employer-controls");employers.replaceChildren();
 if(e.legacy_provider_approvals.length)employers.append(el("p","Existing provider-wide approvals retained: "+e.legacy_provider_approvals.join(", ")+". Removing an employer-specific permission does not override these."));
 for(const item of e.employers){
  const card=el("article",null,"job"),actions=el("div",null,"actions");
  card.append(el("h3",item.name),el("p",nice(item.provider)+" · "+item.token+" · "+nice(item.mode)),el("p","Last result: "+nice(item.last_status||"not attempted")+" · New: "+item.new_total));
  if(item.docs)actions.append(link(item.docs,"Provider information"));
  if(item.permission_recorded)actions.append(button("Revoke employer permission",()=>{if(confirm("Remove this employer-specific permission? Existing provider-wide approvals still apply."))saveExpansion({action:"revoke_employer",provider:item.provider,token:item.token,confirmed:true});},"secondary"));
  card.append(actions);employers.append(card);
 }
 if(!termsLoaded||!termsDirty){$("search-terms").value=e.queries.join("\n");termsLoaded=true;}
}
async function saveExpansion(body){
 if(state.busy||discoverySaving||!discoveryData)return false;
 discoverySaving=true;discoveryButtons();
 try{await api("discovery-controls",{revision:discoveryData.revision,...body});notice("Discovery configuration saved. Applies on the next run.");if(body.action==="queries")termsDirty=false;await loadDiscovery();return true;}
 catch(e){notice(e.message,true);return false;}
 finally{discoverySaving=false;discoveryButtons();}
}
$("register-employer").onclick=async()=>{
 if(!$("employer-confirm").checked){notice("Confirm the employer source first.",true);return;}
 if(await saveExpansion({action:"register_employer",url:$("employer-url").value,name:$("employer-name").value,basis:$("employer-basis").value,confirmed:true})){
  for(const id of ["employer-url","employer-name","employer-basis"])$(id).value="";
  $("employer-confirm").checked=false;
 }
};
$("search-terms").oninput=()=>{termsDirty=true;};
$("save-search-terms").onclick=()=>{const queries=$("search-terms").value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);if(confirm("Replace the current search keywords? Existing jobs and location settings are preserved."))saveExpansion({action:"queries",queries,confirmed:true});};
function updateImportLink(){
 const source=discoveryData?.manual_sources.find(s=>s.name===$("import-source").value);
 $("import-source-link").replaceChildren(...(source?[link(source.website,"Open source website")]:[]));
}
async function loadDiscovery(){
 const seq=++discoverySeq;
 try{const result=await api("discovery-controls");if(seq===discoverySeq){discoveryData=result;renderDiscovery();}}catch(e){notice(e.message,true);}
}
async function configureDiscovery(source){
 if(state.busy||discoverySaving||!discoveryData)return;
 const enable=!source.permission_recorded;
 const basis=enable?prompt("Describe the actual permission or published rule that allows this automated access. Do not enter credentials."):"";
 if(basis===null)return;
 if(enable&&basis.trim().length<12){notice("Record the actual source permission first.",true);return;}
 if(!confirm(enable?"Confirm you have permission from the source for automated retrieval. A personal login is not sufficient.":"Disable this JobSpy board?"))return;
 discoverySaving=true;discoveryButtons();
 try{await api("discovery-controls",{revision:discoveryData.revision,source:source.name,enabled:enable,basis,confirmed:true});notice("Source settings saved. No search started.");await loadDiscovery();}
 catch(e){notice(e.message,true);}
 finally{discoverySaving=false;discoveryButtons();}
}
$("reload-discovery").onclick=loadDiscovery;
$("discover-only").onclick=()=>act("run",{discovery_only:true});
$("import-source").onchange=updateImportLink;
$("import-posting").onclick=async()=>{
 if((state.busy&&!["daily","continuous"].includes(state.kind))||!$("import-confirm").checked){notice("Review and confirm the imported posting first.",true);return;}
 const body={source:$("import-source").value,title:$("import-title").value,url:$("import-url").value,application_url:$("import-application-url").value,location:$("import-location").value,salary:$("import-salary").value,description:$("import-description").value,full:$("import-full").checked,confirmed:true};
 if(!body.title.trim()||!body.url.trim()){notice("Title and posting URL are required.",true);return;}
 if(body.full&&body.description.trim().length<=200){notice("Paste the full description or uncheck the full-description box.",true);return;}
 if(await act("import-posting",body)){$("import-confirm").checked=false;notice("Import started. Check the result before clearing the form.");}
};
async function loadSettings(){try{const d=await api("settings");revision=d.revision;const a=d.autonomy;$("autonomy-settings").textContent=a?"Raw fit ≥ "+(a.minimum_raw_fit_basis_points/100).toFixed(2)+"/10 · Remote salary $"+a.minimum_remote_annual_salary.toLocaleString()+" · Contract $"+a.minimum_remote_contract_hourly+"/hr · 1099 $"+a.minimum_remote_1099_hourly+"/hr · Future maximum "+a.maximum_daily_applications+"/day · Undisclosed pay excluded. On-site rates require approval. Configure locally in searches.yaml (jobgetter.autonomy).":"Autonomy policy invalid; screening held.";$("settings-fields").replaceChildren();for(const [k,v] of Object.entries(d.values)){const row=el("label",null,"settings-row");row.append(el("span",({discovery_runs:"Discovery enabled (0 = off)",enrichment_jobs:"Enrichment per run",scoring_jobs:"Scoring per run",material_jobs:"Document bundles per run",application_attempts:"Reviewed application attempts per day"})[k]||nice(k)));const input=el("input");input.type="number";input.min=["min_score","review_items","discovery_interval_minutes","fresh_hours","fresh_days","aging_days","stale_days","archive_days","verified_days","old_verified_days"].includes(k)?1:0;input.max=d.maxima[k];input.step=1;input.value=v;input.dataset.key=k;row.append(input);$("settings-fields").append(row);}}catch(e){notice(e.message,true);}}
async function loadSource(){try{source=await api("source");$("source-text").textContent=source.available?source.text:"Original resume.txt and resume.pdf are required in the configured data directory.";$("source-confirm").checked=false;$("source-pdf").disabled=!source.available;$("approve-source").disabled=!source.available;}catch(e){notice(e.message,true);}}
function showReview(r){if(!r){if($("review-dialog").open)$("review-dialog").close();pending=null;$("review-content").textContent="";$("review-reply").value="";return;}if(pending===r.id)return;pending=r.id;$("review-content").textContent=r.lines.join("\n\n");$("review-prompt").textContent=r.prompt;$("review-reply").value="";if(!$("review-dialog").open)$("review-dialog").showModal();}
let submissionControl=null;
function showSubmissionControl(value){submissionControl=value;const b=$("submission-control");b.textContent=value?.paused?"Resume reviewed submissions":"Emergency pause submissions";b.title=value?.paused?"Submissions paused. Resume never enables unattended submission.":value?"Reviewed submissions available; unattended submissions disabled.":"Submission status unknown; emergency pause remains available.";}
async function refreshSubmissionControl(){try{showSubmissionControl(await api("submission-control"));}catch{showSubmissionControl(null);}}
$("submission-control").onclick=async()=>{const paused=!submissionControl?.paused;if(!confirm(paused?"Pause all guarded submissions now? Already authorized requests cannot be recalled.":"Resume human-reviewed submissions only? Unattended submission stays disabled."))return;try{showSubmissionControl(await api("submission-control",{paused,generation:submissionControl?.generation,confirmed:true}));notice(paused?"Submissions paused.":"Reviewed submissions resumed.");}catch(e){notice(e.message,true);await refreshSubmissionControl();}};
async function poll(){if(polling)return;polling=true;try{const oldBusy=state.busy;state=await api("status");await refreshSubmissionControl();snapshot=state.snapshot;const key=JSON.stringify(snapshot);if(key!==rendered||oldBusy!==state.busy){rendered=key;renderSnapshot();}$("activity").hidden=!state.busy;$("activity-title").textContent=nice(state.kind||"Working");const c=state.continuous;$("continuous-status").textContent=c?c.reason+" · "+c.cycles+" cycles"+(c.phase==="waiting"?" · next check in up to "+c.next_check_seconds+"s":"")+(c.attempts?" · "+(c.attempts.scoring_jobs||0)+" scoring attempts · "+(c.attempts.material_jobs||0)+" material attempts this session":""):"Not running.";$("progress").textContent=(state.messages||[]).join("\n")||(state.stop_requested?"Stop requested; waiting for safe boundary.":"Working…");careerButtons();discoveryButtons();if(oldBusy!==state.busy&&careerData)renderCareer();if(oldBusy&&!state.busy&&!$("sources").hidden)loadDiscovery();$("continuous-start").disabled=state.busy;$("start").disabled=state.busy;$("score-pending").disabled=state.busy;$("prepare").disabled=state.busy;$("refresh").disabled=state.busy;$("stop").hidden=!state.busy;$("stop").disabled=state.stop_requested;for(const id of ["save-settings","load-source","load-answers","approve-answers","recover"])$(id).disabled=state.busy;$("shadow-repair").disabled=!!state.busy;$("legacy-reassess").disabled=!!state.busy;$("calibration-run").disabled=!!state.busy; $("shadow-run").disabled=!!state.busy||shadowStarting;$("shadow-inspect").disabled=!!state.busy||shadowStarting;$("shadow-stop").hidden=!state.busy;$("shadow-stop").disabled=!!state.stop_requested;$("shadow-launch-status").textContent=state.busy?(state.kind==="shadow"?"Shadow trial running. Progress is shown above.":state.stop_requested?"Waiting for the current operation to stop safely.":"Another operation is running ("+nice(state.kind)+"). Stop it safely before starting a trial."):"Ready to run a local trial; no applications will be submitted.";$("approve-source").disabled=state.busy||!source?.available;showReview(state.review);const resultKey=JSON.stringify([state.kind,state.result]);if(!state.busy&&state.result&&(oldBusy||resultKey!==lastResult)){lastResult=resultKey;notice("Result: "+nice(state.result.status)+(state.result.reason?" · "+state.result.reason:"")+(state.result.blockers?.length?" · "+state.result.blockers.join("; "):""),["uncertain","review_required"].includes(state.result.status));if(state.kind==="shadow_repair")renderRepair(state.result);if(state.kind==="settings")loadSettings();}}catch(e){notice(e.message+" · Reopen the private launcher URL if needed.",true);}finally{polling=false;}}
document.querySelectorAll(".nav").forEach(n=>n.addEventListener("click",()=>setPage(n.dataset.page)));
$("refresh").onclick=()=>act("refresh");$("continuous-start").onclick=()=>act("run",{continuous:true});$("start").onclick=()=>act("run");$("score-pending").onclick=()=>act("run",{scoring_only:true});$("prepare").onclick=()=>act("run",{materials_only:true});$("stop").onclick=()=>act("stop");
$("search").oninput=renderJobs;$("filter").onchange=renderJobs;$("show-deferred").onchange=renderJobs;$("show-archive").onchange=renderJobs;$("history-search").oninput=renderHistory;$("close-detail").onclick=()=>$("details").close();
$("recover").onclick=()=>{if(confirm("Confirm no other application process is active. Recover interrupted attempts?"))act("recover",{confirmed:true});};
$("save-settings").onclick=()=>{const inputs=[...$("settings-fields").querySelectorAll("input")];if(!inputs.length||inputs.some(i=>!i.value||!i.checkValidity())){notice("Enter valid limits.",true);return;}act("settings",{revision,values:Object.fromEntries(inputs.map(i=>[i.dataset.key,Number(i.value)]))});};
$("load-source").onclick=loadSource;$("source-pdf").onclick=async()=>{try{const res=await fetch("/api/source-pdf",{headers:{"X-JobGetter-Session":token},cache:"no-store"});if(!res.ok)throw Error("Original PDF unavailable");const url=URL.createObjectURL(await res.blob()),a=el("a");a.href=url;a.download="original-resume.pdf";a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);}catch(e){notice(e.message,true);}};
$("approve-source").onclick=()=>{if(!source?.available||!$("source-confirm").checked){notice("Review and attest to both files first.",true);return;}act("source",{confirmed:true,text_hash:source.text_hash,pdf_hash:source.pdf_hash,style:$("cover-style").value});$("source-confirm").checked=false;};
$("load-answers").onclick=async()=>{try{const d=await api("answers");$("answers").value=JSON.stringify(d.data,null,2);$("answer-confirm").checked=false;}catch(e){notice(e.message,true);}};
$("approve-answers").onclick=()=>{try{if(!$("answer-confirm").checked)throw Error("Attest to the reviewed answers and permissions first.");const data=JSON.parse($("answers").value);act("answers",{confirmed:true,data});$("answer-confirm").checked=false;}catch(e){notice(e.message,true);}};
$("confirm-review").onclick=()=>{if(pending)act("confirm",{id:pending,reply:$("review-reply").value});};$("cancel-review").onclick=()=>{if(pending)act("confirm",{id:pending,reply:""});};$("review-dialog").addEventListener("cancel",e=>{e.preventDefault();if(pending)act("confirm",{id:pending,reply:""});});
(async()=>{await poll();if(token&&!state.busy&&!snapshot)await act("refresh");setInterval(poll,1200);})();
