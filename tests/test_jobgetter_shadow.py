"""Synthetic-only shadow evidence; no employer traffic or production data."""
import json
from datetime import UTC, datetime

import httpx
import pytest

from applypilot import autonomy, config, jobgetter_policy, shadow
from applypilot.apply import approved_answers, ledger, workflow
from applypilot.apply.safe_routes import route_for
from applypilot.materials import run_materials
from test_jobgetter_autonomy import db, insert, score, POLICY, RESUME
from test_jobgetter_pass3 import approved, make_pdf  # pytest fixtures
from test_jobgetter_simulator import Request

URL = "https://job-boards.greenhouse.io/synthetic_shadow/jobs/99999999999999999998"
DESC = "Full-time C# development. No travel required. " * 4


@pytest.fixture(autouse=True)
def local_context(monkeypatch, tmp_path):
    monkeypatch.setattr(jobgetter_policy, "load_policy", lambda: POLICY)
    monkeypatch.setattr(autonomy, "current_context", lambda _: {
        "local": autonomy.candidate_context(RESUME, None, None, "local")})
    monkeypatch.setattr(config, "SEARCH_CONFIG_PATH", tmp_path / "searches.yaml")
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    (tmp_path / "searches.yaml").write_text("{}")


def run(db, tmp_path, **kwargs):
    return shadow.run(db, {}, material_root=tmp_path, answer_root=tmp_path,
                      evidence_class="synthetic", **kwargs)


def test_local_sample_held_manual_fresh_and_identity_dedupe(db, tmp_path, monkeypatch):
    # Use distinct roles to keep fuzzy suggestions from collapsing the fixture sample.
    a=score(db,insert(db,url=URL,title="Billing Software Engineer",full_description=DESC,
                       posted_at=datetime.now(UTC).isoformat()))
    insert(db,url=URL.replace("job-boards.","boards."),title="Billing Software Engineer",
           full_description=DESC,application_url=URL)
    b=score(db,insert(db,url="https://sample.myworkdayjobs.com/careers/123",
                       title="Database Architect",full_description="Database design. No travel required."))
    c=score(db,insert(db,url="https://example.invalid/underpaid",title="UI Engineer",
                      salary="$90000/year",full_description="User interface design."))
    d=score(db,insert(db,url="https://example.invalid/held",title="DevOps Engineer",
                      full_description="Maintain Kubernetes systems."))
    ledger.manual_applied(db,d)
    def forbidden(*a,**k):
        pytest.fail("Shadow mode tried to submit or inspect without permission")
    monkeypatch.setattr(shadow,"_inspect",forbidden)
    monkeypatch.setattr(workflow,"inspect_or_submit",forbidden)
    monkeypatch.setattr(ledger,"reserve",forbidden)
    before=[tuple(r) for r in db.execute("SELECT * FROM jobs ORDER BY url")]
    attempts=[tuple(r) for r in db.execute("SELECT * FROM jobgetter_application_attempts")]
    result=run(db,tmp_path)
    assert result["recorded"]==4 and result["qualification_reviewed"]==0
    report=shadow.report(db)
    assert report["run"]["inventory_count"]==5 and report["run"]["distinct_count"]==4
    cases={c["url"]:c for c in report["cases"]}
    assert cases[a["url"]]["priority_under_24h"]
    assert cases[b["url"]]["state"]=="manual_provider"
    assert cases[c["url"]]["state"]=="screening_held"
    assert cases[d["url"]]["identity_conflict"]
    assert report["metrics"]["identity_holds"]==1
    assert not report["metrics"]["release_authorized"]
    assert before==[tuple(r) for r in db.execute("SELECT * FROM jobs ORDER BY url")]
    assert attempts==[tuple(r) for r in db.execute("SELECT * FROM jobgetter_application_attempts")]
    assert db.execute("SELECT COUNT(*) FROM jobgetter_application_receipts").fetchone()[0]==0


def test_feedback_is_bound_to_evidence_and_correctable(db,tmp_path):
    score(db,insert(db))
    run(db,tmp_path)
    case=shadow.report(db)["cases"][0]
    with pytest.raises(ValueError):
        shadow.review(db,case["id"],"wrong","agree")
    with pytest.raises(ValueError):
        shadow.review(db,case["id"],case["evidence_sha256"],"missed_eligible")
    shadow.review(db,case["id"],case["evidence_sha256"],"hard_gate_violation")
    r=shadow.report(db)
    assert r["metrics"]["hard_gate_violations_reviewed"]==1
    assert r["metrics"]["reviewed"]==1 and r["metrics"]["qualification_reviewed"]==0
    shadow.review(db,case["id"],case["evidence_sha256"],"unresolved")
    assert shadow.report(db)["metrics"]["reviewed"]==0
    assert db.execute("SELECT COUNT(*) FROM jobgetter_shadow_feedback").fetchone()[0]==2
    assert db.execute("SELECT COUNT(*) FROM jobgetter_review_decisions").fetchone()[0]==0
    run(db,tmp_path)
    assert shadow.report(db)["metrics"]["reviewed"]==0
    assert len(shadow.report(db)["history"])==2


def test_target_not_fabricated_and_stop(db,tmp_path):
    assert run(db,tmp_path)["recorded"]==0
    assert shadow.report(db)["metrics"]["target"]==100
    for i in range(105):
        insert(db,url=f"https://example.invalid/job/{i}",title=f"Unscored job {i}")
    with pytest.raises(ValueError):
        run(db,tmp_path,limit=101)
    with pytest.raises(ValueError):
        run(db,tmp_path,inspect_forms=True)
    r=run(db,tmp_path,limit=100,stop_requested=lambda: True)
    assert r["status"]=="stopped" and r["recorded"]==0
    r=run(db,tmp_path,limit=100)
    assert r["recorded"]==100 and r["reviewed"]==0
    assert r["fully_inspected_plans"]==0
    assert shadow.report(db)["run"]["distinct_count"]==105


def test_read_only_inspection_builds_redacted_plan(db,tmp_path,approved,monkeypatch):
    url="https://jobs.lever.co/synthetic_shadow/99999999-9999-4999-9999-999999999999"
    route=route_for(url)
    job=score(db,insert(db,url=url,application_url=route.form_url,site="lever:synthetic_shadow",
                        location="US remote",salary="USD120000-USD140000/year",full_description=DESC.strip()))
    root=approved[0]
    assert run_materials(8,1,db,root,make_pdf)["approved"]==1
    answers={"version":1,"facts":{"first_name":"SensitiveCandidate","email":"secret@example.invalid"},
             "approved_routes":[route.permission],"job_answers":{}}
    approved_answers.approve(tmp_path,answers)
    # Real source-verified materials, real planner, synthetic exact posting/form.
    from test_jobgetter_pass4 import field
    form={"forms":[{"index":0,"method":"post","action":route.form_url,"target":"","encoding":"multipart/form-data",
                    "noValidate":False,"visible":True,"fields":[
                    field(0,"First name","text",name="first_name"),
                    field(1,"Email","email",name="email"),
                    field(2,"Resume","file",name="resume",accept=".pdf"),
                    field(3,"","submit",buttonText="Submit application",name="",required=False)]}],
          "challenge":False,"text":"synthetic","frameCount":0,"headings":[]}
    calls=[]
    def handler(req):
        calls.append((req.method,str(req.url).split("?")[0]))
        assert req.method=="GET" and str(req.url).split("?")[0]==route.api_url
        return httpx.Response(200,json={"id":route.requisition,"text":job["title"],
                    "hostedUrl":url,"applyUrl":route.form_url,"categories":{"location":"US"},
                    "workplaceType":"remote","salaryRange":{"currency":"USD","min":120000,"max":140000,"interval":"year"},
                    "descriptionPlain":DESC.strip()})
    Client=httpx.Client
    monkeypatch.setattr(shadow.httpx,"Client",lambda **kwargs:Client(transport=httpx.MockTransport(handler),**kwargs))
    class Browser:
        def __init__(self,route,headless): assert route.form_url==url+"/apply"
        def __enter__(self): return self
        def __exit__(self,*_): pass
        def inspect(self): return form
        def fill(self,*_): pytest.fail("Shadow filled fields")
        def submit(self,*_): pytest.fail("Shadow submitted")
    monkeypatch.setattr(shadow,"ShadowBrowser",Browser)
    r=shadow.run(db,{},material_root=root,answer_root=tmp_path,evidence_class="synthetic",
                 inspect_forms=True,permission_confirmed=True)
    assert r["fully_inspected_plans"]==1
    case=shadow.report(db)["cases"][0]
    assert case["field_counts"]=={"text":2,"file":1} and case["blocker_count"]==0
    assert calls==[("GET",route.api_url)]
    serialized=json.dumps(shadow.report(db))
    assert "SensitiveCandidate" not in serialized and "secret@example.invalid" not in serialized
    assert "First name" not in serialized and "resume.pdf" not in serialized
    assert db.execute("SELECT COUNT(*) FROM jobgetter_application_attempts").fetchone()[0]==0
    assert db.execute("SELECT COUNT(*) FROM jobgetter_application_identities").fetchone()[0]==0


def test_shadow_browser_cannot_post_even_if_flags_set():
    route=route_for(URL)
    browser=shadow.ShadowBrowser(route,headless=True)
    browser.allow_post=True
    browser.authorize_post=lambda:pytest.fail("Reached authority")
    class Routed:
        def __init__(self,method,url):
            self.request=Request(method,url)
            self.blocked=False
        def abort(self): self.blocked=True
        def fetch(self,**_): pytest.fail("Forbidden transport")
    for method,url in [("POST",URL+"/apply"),("PUT",URL),("GET",URL+"/other"),("GET","https://outside.invalid")]:
        r=Routed(method,url)
        browser._intercept(r)
        assert r.blocked
    with pytest.raises(RuntimeError): browser.fill(None,None)
    with pytest.raises(RuntimeError): browser.submit(None)
    assert browser.post_count==0


def test_gui_shadow_endpoints_require_session_permission_and_no_submit():
    from fastapi.testclient import TestClient
    from test_jobgetter_gui import ORIGIN, PORT, TOKEN, HEADERS, FakeController
    from applypilot.jobgetter_gui import create_app
    class Controller(FakeController):
        def start(self, kind, work):
            self.actions.append(kind)
        def short_action(self, kind, work):
            self.actions.append(kind)
    ctl=Controller()
    client=TestClient(create_app(TOKEN,PORT,ctl),base_url=ORIGIN)
    assert client.post("/api/shadow-run",json={}).status_code==401
    assert client.post("/api/shadow-run",headers=HEADERS,json={"inspect_forms":True}).status_code==400
    assert client.post("/api/shadow-run",headers=HEADERS,json={"limit":101}).status_code==400
    assert client.post("/api/shadow-run",headers=HEADERS,json={"submit":True}).status_code==400
    assert not ctl.actions
    assert client.post("/api/shadow-run",headers=HEADERS,json={"limit":100}).status_code==200
    assert client.post("/api/shadow-run",headers=HEADERS,json={
        "limit":1,"inspect_forms":True,"permission_confirmed":True}).status_code==200
    assert client.post("/api/shadow-feedback",headers=HEADERS,json={
        "case_id":"fixture","evidence_sha256":"fixture","verdict":"agree"}).status_code==200
    assert ctl.actions==["shadow","shadow","shadow_feedback"]


def test_quota_ledger_and_submission_pause_unchanged(db,tmp_path):
    from applypilot import operations_budget
    from applypilot.apply import authority
    score(db,insert(db))
    operations_budget.initialize(db)
    before=[tuple(r) for r in db.execute("SELECT * FROM jobgetter_daily_budget")]
    pause=authority.set_paused(db,True)
    run(db,tmp_path)
    assert authority.status(db)==pause
    assert before==[tuple(r) for r in db.execute("SELECT * FROM jobgetter_daily_budget")]
    assert db.execute("SELECT COUNT(*) FROM jobgetter_submission_authority").fetchone()[0]==0
    assert shadow.report(db)["metrics"]["hard_gate_violation_rate"] is None


def test_stale_case_requires_unresolved_or_new_trial(db,tmp_path):
    j=score(db,insert(db))
    run(db,tmp_path)
    case=shadow.report(db)["cases"][0]
    db.execute("UPDATE jobs SET salary='$60000/year' WHERE url=?",(j["url"],))
    db.commit()
    with pytest.raises(ValueError,match="changed"):
        shadow.review(db,case["id"],case["evidence_sha256"],"agree")
    assert shadow.review(db,case["id"],case["evidence_sha256"],"unresolved")["status"]=="shadow_feedback_saved"
