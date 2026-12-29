"""Pass 4 regression fixtures: no real employers, applications or personal data."""
from pathlib import Path
import json
import pytest
import httpx

from applypilot.apply import approved_answers as aa, authority, ledger, workflow
from applypilot.apply.safe_routes import route_for, approved_route, application_keys, current_posting, exact_form_action
from applypilot.apply.native_browser import build_plan, confirmation, NativeBrowser
from applypilot.database import init_db, close_connection
from applypilot.jobgetter_policy import Policy
from applypilot.materials_claims import draft_claims
from applypilot.materials import cover_text
from test_jobgetter_pass3 import approved, make_pdf, JOB, TEXT
from applypilot.materials import run_materials

URL="https://job-boards.greenhouse.io/example/jobs/12345"
DESC="Develop and support C# APIs for billing systems. " * 10
POST={"url":URL,"title":"Software Developer","site":"greenhouse:example",
      "location":"Remote US","salary":None,"full_description":DESC,"application_url":URL,"fit_score":9}
ROUTE=route_for(URL)
ANSWERS={"version":1,"facts":{"first_name":"Example","last_name":"Candidate","email":"example@example.invalid",
          "authorized_us":True,"sponsorship_us":False},"approved_routes":["greenhouse:example"],"job_answers":{}}


@pytest.fixture
def db(tmp_path):
    path=tmp_path/"jobs.db"
    conn=init_db(path)
    workflow.setup(conn)
    yield conn
    close_connection(path)


def insert(db, job=POST):
    cols=list(job)
    db.execute("INSERT INTO jobs("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",tuple(job.values()))
    db.commit()


def reserve_fixture(db,job=POST,bundle="bundle",route=ROUTE.key):
    stored=workflow.job_for(db,job["url"])
    binding=authority.new_binding(authority.status(db)["generation"],stored,"fixture-inputs")
    return ledger.reserve(db,stored,bundle,route,binding=binding),binding


def test_exact_routes_and_host_boundaries():
    assert route_for("https://boards.greenhouse.io/example/jobs/12345?gh_src=x")==ROUTE
    assert route_for("https://job-boards.greenhouse.io.evil.example/example/jobs/12345") is None
    assert route_for("https://user@job-boards.greenhouse.io/example/jobs/12345") is None
    assert route_for("https://jobs.lever.co/example/12345678-1234-1234-1234-123456789abc/apply").provider=="lever"
    assert exact_form_action(URL+"/apply",ROUTE)
    assert not exact_form_action(URL+"/apply?other=job",ROUTE)
    assert not exact_form_action(URL.replace("12345","12346")+"/apply",ROUTE)
    with pytest.raises(ValueError):
        approved_route(POST,[])
    with pytest.raises(ValueError):
        approved_route({**POST,"application_url":URL.replace("12345","12346")},["greenhouse:example"])


def test_ledger_atomic_duplicates_uncertain_and_reconcile(db):
    insert(db)
    aid,_=reserve_fixture(db)
    alias={**POST,"url":"https://boards.greenhouse.io/example/jobs/12345?source=elsewhere"}
    assert ledger.find_conflict(db,alias)
    with pytest.raises(ValueError):
        ledger.reserve(db,alias,None,ROUTE.key)
    ledger.transition(db,aid,"submitting")
    with pytest.raises(ValueError):
        ledger.transition(db,aid,"submitted")
    assert ledger.recover(db)==1
    assert ledger.report(db)["counts"]=={"uncertain":1}
    assert ledger.find_conflict(db,POST)
    ledger.transition(db,aid,"confirmed_not_submitted",evidence="user_attestation")
    assert not ledger.find_conflict(db,POST)
    second,binding=reserve_fixture(db)
    ledger.transition(db,second,"submitting")
    authority.claim_post(db,second,binding["token"],"fixture-inputs",ROUTE.key)
    ledger.transition(db,second,"submitted",evidence="provider_confirmation")
    assert db.execute("SELECT applied_at FROM jobs").fetchone()[0]
    assert ledger.find_conflict(db,alias)


def test_manual_application_history_before_discovery(db):
    aid=ledger.manual_applied(db,{"url":URL})
    assert ledger.report(db)["counts"]=={"manual_applied":1}
    insert(db)
    assert ledger.find_conflict(db,POST)


def test_approved_answers_no_inference_and_no_sensitive_data(tmp_path):
    draft=aa.draft({"personal":{"full_name":"Example Candidate","password":"secret","email":"x@y.invalid"},
                    "work_authorization":{"legally_authorized_to_work":True}})
    assert "password" not in draft["facts"] and "authorized_us" not in draft["facts"]
    aid=aa.approve(tmp_path,ANSWERS)
    assert aa.load(tmp_path)[0]==aid
    assert aa.answer("Are you legally authorized to work in the United States?",ANSWERS,ROUTE)=="Yes"
    assert aa.answer("Years of Kubernetes experience?",ANSWERS,ROUTE) is None
    assert aa.answer("Disability status",ANSWERS,ROUTE) is None
    with pytest.raises(ValueError):
        aa.approve(tmp_path,{**ANSWERS,"facts":{**ANSWERS["facts"],"password":"secret"}})


def test_live_verification_fixed_provider_url_and_title():
    calls=[]
    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200,json={"id":12345,"title":"Software Developer",
            "absolute_url":URL,"location":{"name":"Remote US"},"content":DESC})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        live,decision,digest=current_posting(client,ROUTE,POST,Policy())
        assert live["full_description"]==DESC.strip()
        assert calls[0].startswith("https://boards-api.greenhouse.io/v1/boards/example/jobs/12345?")
        with pytest.raises(ValueError):
            current_posting(client,ROUTE,{**POST,"title":"Something else"},Policy())


def field(index,label,kind,**kwargs):
    return {"index":index,"tag":"input","type":kind,"label":label,"name":label,"required":True,
            "disabled":False,"readonly":False,"visible":True,"multiple":False,"accept":"",
            "value":"","checked":False,"options":[],"submitOverride":False,"buttonText":"",**kwargs}


def form_snapshot(extra=()):
    fields=[field(0,"First name","text"),field(1,"Email","email"),
            field(2,"Resume","file",accept=".pdf"),
            field(3,"","submit",buttonText="Submit application"),*extra]
    return {"forms":[{"index":0,"method":"post","action":URL+"/apply","target":"",
                      "encoding":"multipart/form-data","noValidate":False,"visible":True,"fields":fields}],
            "challenge":False,"text":"Application for Software Developer","headings":[],"frameCount":0}


def test_field_plan_and_unknown_questions(tmp_path):
    pdf=tmp_path/"resume.pdf"
    pdf.write_bytes(b"fixture")
    cover=tmp_path/"cover.txt"
    cover.write_text("Hello",encoding="utf-8")
    bundle={"paths":{"resume.pdf":pdf,"cover.txt":cover}}
    plan=build_plan(form_snapshot(),ROUTE,ANSWERS,bundle)
    assert not plan["blockers"]
    assert len(plan["operations"])==3
    snap=form_snapshot([field(4,"Years of Kubernetes experience?","number")])
    assert build_plan(snap,ROUTE,ANSWERS,bundle)["blockers"]
    snap=form_snapshot([field(4,"I agree to the privacy policy","checkbox")])
    assert build_plan(snap,ROUTE,ANSWERS,bundle)["blockers"]
    snap=form_snapshot()
    snap["forms"][0]["action"]="https://evil.example/upload"
    assert build_plan(snap,ROUTE,ANSWERS,bundle)["blockers"]


def test_positive_confirmation_not_generic_thanks():
    assert confirmation({"forms":[],"headings":["Thank you for applying!"],"text":""})
    assert not confirmation({"forms":[],"headings":["Thank you!"],"text":""})
    assert not confirmation({"forms":[],"headings":["Thank you for applying"],"text":"Submission failed"})
    assert not confirmation({"forms":[{"visible":True}],"headings":["Thank you for applying"],"text":""})


def test_workflow_dry_run_no_fill_and_live_uncertain(db,approved,tmp_path,monkeypatch):
    import applypilot.jobgetter_policy as policy
    monkeypatch.setattr(policy,"load_policy",lambda:Policy())
    monkeypatch.setattr(workflow,"load_policy",lambda:Policy())
    insert(db)
    material_root=approved[0]
    answer_root=tmp_path/"application"
    aa.approve(answer_root,ANSWERS)
    assert run_materials(8,20,db,material_root,make_pdf)["approved"]==1
    calls=[]
    class FakeBrowser:
        def __init__(self,*args,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def inspect(self):
            calls.append("inspect")
            return form_snapshot()
        def fill(self,*args): calls.append("fill")
        def submit(self,*args):
            calls.append("submit")
            return False
    def handler(req):
        assert req.method=="GET"
        return httpx.Response(200,json={"id":12345,"title":"Software Developer",
             "absolute_url":URL,"location":{"name":"Remote US"},"content":DESC})
    kwargs={"material_root":material_root,"answer_root":answer_root,"browser_factory":FakeBrowser,
            "confirm":lambda _: "SUBMIT 12345","display":lambda _:None}
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result=workflow.inspect_or_submit(db,URL,client=client,**kwargs)
        assert result["status"]=="preview_ready" and calls==["inspect"]
        assert ledger.report(db)["counts"]=={}
        result=workflow.inspect_or_submit(db,URL,client=client,live_submit=True,**kwargs)
        assert result["status"]=="uncertain" and calls==["inspect","inspect","fill","submit"]
        with pytest.raises(ValueError):
            workflow.inspect_or_submit(db,URL,client=client,live_submit=True,**kwargs)
    assert db.execute("SELECT applied_at FROM jobs").fetchone()[0] is None


def test_cover_style_is_less_formal_and_claim_preserving():
    library=draft_claims(TEXT)
    direct,ids=cover_text(JOB,library)
    assert not direct.startswith("Dear") and "Developed C# APIs for billing." in direct
    brief,ids=cover_text(JOB,{**library,"cover_style":"brief"})
    assert not ids and "I'd welcome" in brief
    hello,_=cover_text(JOB,{**library,"cover_style":"hello"})
    assert hello.startswith("Hello,")


def test_cancel_and_confirmed_submission(db,approved,tmp_path,monkeypatch):
    import applypilot.jobgetter_policy as policy
    monkeypatch.setattr(policy,"load_policy",lambda:Policy())
    monkeypatch.setattr(workflow,"load_policy",lambda:Policy())
    insert(db)
    root=approved[0]
    answer_root=tmp_path/"answers"
    aa.approve(answer_root,ANSWERS)
    assert run_materials(8,20,db,root,make_pdf)["approved"]==1
    events=[]
    class Browser:
        def __init__(self,*a,**kw): pass
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def inspect(self): return form_snapshot()
        def fill(self,*a): events.append("fill")
        def submit(self,*a):
            assert ledger.report(db)["counts"].get("submitting")==1
            events.append("submit")
            return True
    def handler(req):
        return httpx.Response(200,json={"id":12345,"title":"Software Developer",
            "absolute_url":URL,"location":{"name":"Remote US"},"content":DESC})
    kwargs={"material_root":root,"answer_root":answer_root,"browser_factory":Browser,
            "display":lambda _:None,"live_submit":True}
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result=workflow.inspect_or_submit(db,URL,client=client,confirm=lambda _:"cancel",**kwargs)
        assert result["status"]=="cancelled" and not events
        assert not ledger.report(db)["counts"]
        result=workflow.inspect_or_submit(db,URL,client=client,confirm=lambda _:"SUBMIT 12345",**kwargs)
        assert result["status"]=="submitted" and events==["fill","submit"]
        assert ledger.report(db)["counts"]=={"submitted":1}
        assert db.execute("SELECT apply_status FROM jobs WHERE url=?",(URL,)).fetchone()[0]=="applied"


def test_network_gate_single_exact_post_and_redirect():
    browser=NativeBrowser(ROUTE,headless=True)
    class Req:
        method="POST"
        url=URL+"/apply"
        def is_navigation_request(self): return True
    class Response:
        status=307
        headers={"location":"https://evil.example/collect"}
    class Routed:
        request=Req()
        def __init__(self): self.events=[]
        def abort(self): self.events.append("abort")
        def fetch(self,**kwargs):
            assert kwargs["max_redirects"]==0
            self.events.append("fetch")
            return Response()
        def fulfill(self,**kwargs): self.events.append("fulfill")
    first=Routed()
    browser._intercept(first)
    assert first.events==["abort"] and browser.post_count==0
    browser.allow_post=True
    browser.authorize_post=lambda:None
    second=Routed()
    browser._intercept(second)
    assert second.events==["fetch","abort"] and browser.post_count==1
    third=Routed()
    browser._intercept(third)
    assert third.events==["abort"]


def test_browser_native_form_mocked_network(tmp_path):
    """Actual Chromium interaction against synthetic responses, no live employer."""
    from playwright.sync_api import Error
    import os
    from applypilot.materials_claims import sha
    if os.getenv("JOBGETTER_BROWSER_TEST")!="1":
        pytest.skip("Enable after installing Chromium; CI enables this fixture")
    pdf=tmp_path/"resume.pdf"
    pdf.write_bytes(make_pdf(TEXT))
    cover=tmp_path/"cover.txt"
    cover.write_text("Hello",encoding="utf-8")
    bundle={"paths":{"resume.pdf":pdf,"cover.txt":cover},
            "manifest":{"files":{"resume.pdf":sha(pdf.read_bytes())}}}
    html="""<html><body><h1>Example role</h1>
    <form method="post" action="https://job-boards.greenhouse.io/example/jobs/12345/apply" enctype="multipart/form-data">
    <label>First name<input name="first_name" required></label>
    <label>Email<input name="email" type="email" required></label>
    <label>Resume<input name="resume" type="file" accept=".pdf" required></label>
    <button type="submit">Submit application</button></form></body></html>"""
    class FixtureBrowser(NativeBrowser):
        def _intercept(self,routed):
            req=routed.request
            if req.url==URL and req.method=="GET":
                routed.fulfill(status=200,content_type="text/html",body=html)
            elif req.url==URL+"/apply" and req.method=="POST" and self.allow_post and not self.post_count:
                self.post_count+=1
                self.post_status=200
                routed.fulfill(status=200,content_type="text/html",body="<h1>Thank you for applying!</h1>")
            else:
                routed.abort()
    with FixtureBrowser(ROUTE,headless=True) as browser:
        snap=browser.inspect()
        plan=build_plan(snap,ROUTE,ANSWERS,bundle)
        assert not plan["blockers"]
        browser.fill(plan,bundle)
        assert browser.post_count==0
        assert browser.submit(plan)
        assert browser.post_count==1


def test_explicit_refresh_allows_changed_title_but_inspection_does_not(db, monkeypatch):
    import applypilot.apply.safe_routes as safe
    monkeypatch.setattr(safe,"load_policy",lambda:Policy())
    insert(db)
    def handler(req):
        assert req.method=="GET"
        return httpx.Response(200,json={"id":12345,"title":"Senior Software Developer",
            "absolute_url":URL,"location":{"name":"Remote US"},"content":DESC})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError,match="title differs"):
            current_posting(client,ROUTE,POST,Policy())
        result=workflow.refresh(db,URL,ANSWERS,client)
    assert result["status"]=="refreshed_rescore_required"
    row=db.execute("SELECT title,fit_score FROM jobs WHERE url=?",(URL,)).fetchone()
    assert tuple(row)==("Senior Software Developer",None)
    old=json.loads(db.execute("SELECT snapshot FROM jobgetter_posting_history WHERE job_url=?",(URL,)).fetchone()[0])
    assert old["title"]=="Software Developer" and old["fit_score"]==9


def test_public_refresh_without_submission_permission(db,monkeypatch):
    insert(db)
    monkeypatch.setattr(workflow,"load_policy",lambda:Policy())
    import applypilot.apply.safe_routes as routes
    monkeypatch.setattr(routes,"load_policy",lambda:Policy())
    def handle(req):
        assert req.method=="GET"
        return httpx.Response(200,json={"id":12345,"title":"Software Developer",
            "absolute_url":URL,"location":{"name":"Remote US"},"content":DESC})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert workflow.refresh(db,URL,{},client)["status"]=="refreshed_rescore_required"
    assert db.execute("SELECT fit_score FROM jobs").fetchone()[0] is None
    with pytest.raises(ValueError):
        approved_route(POST,[])
