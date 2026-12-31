"""Private GUI regressions using synthetic data only."""
import os
import socket
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from applypilot import jobgetter_gui as gui
from applypilot.gui_controller import Controller, BusyError

PORT=8765
ORIGIN=f"http://127.0.0.1:{PORT}"
TOKEN="test-session-token"
HEADERS={"X-JobGetter-Session":TOKEN,"Origin":ORIGIN}


class FakeController:
    def __init__(self):
        self.actions=[]
        self.data={"busy":False,"kind":None,"messages":[],"result":None,"review":None,"stop_requested":False,
                   "snapshot":{"report":{"inventory":{"total":42,"scored":20,"applied":1},"budgets":{},
                   "review":{"counts":{"inspection":1},"shown":1,"jobs":[{"url":"https://example.invalid/1",
                   "title":"<script>not executable</script>","site":"Fixture","score":9,"state":"inspection",
                   "reason":"Eligible for inspection","location":"Remote","salary":"$120k"}]},
                   "applications":{"unresolved":[]},"discovery":{"registry":[]}},"runs":[],"history":[],"legacy":[],"decisions":[]}}
    def status(self): return self.data
    def run_daily(self): self.actions.append(("run",))
    def application(self,url,submit): self.actions.append(("application",url,submit))
    def respond(self,nonce,reply): self.actions.append(("confirm",nonce,reply))
    def stop(self): self.actions.append(("stop",))


def test_api_guards_and_explicit_submission():
    ctl=FakeController()
    client=TestClient(gui.create_app(TOKEN,PORT,ctl),base_url=ORIGIN)
    assert client.get("/").status_code==200
    assert client.get("/api/status").status_code==401
    assert client.get("/api/status",headers={**HEADERS,"Host":"evil.invalid"}).status_code==403
    assert client.get("/api/status",headers=HEADERS).json()["snapshot"]["report"]["inventory"]["total"]==42
    assert client.post("/api/run",json={},headers={"X-JobGetter-Session":TOKEN,"Origin":"https://evil.invalid"}).status_code==403
    assert client.post("/api/run",json={},headers={"X-JobGetter-Session":TOKEN}).status_code==403
    assert client.post("/api/run",content="{}",headers={**HEADERS,"Content-Type":"text/plain"}).status_code==415
    assert client.post("/api/application",json={"url":"x","submit":"true"},headers=HEADERS).status_code==400
    assert not ctl.actions
    assert client.post("/api/run",json={},headers=HEADERS).status_code==200
    assert client.post("/api/application",json={"url":"https://example.invalid/1","submit":False},headers=HEADERS).status_code==200
    assert ctl.actions==[("run",),("application","https://example.invalid/1",False)]
    response=client.get("/",headers=HEADERS)
    assert response.headers["Cache-Control"]=="no-store"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert client.get("/docs").status_code==404
    assert client.get("/assets/../jobgetter_gui.py").status_code==404


def test_controller_busy_and_cancel():
    ctl=Controller()
    gate=threading.Event()
    ctl.start("fixture",lambda:gate.wait(3),refresh=False)
    try:
        with pytest.raises(BusyError):
            ctl.start("second",lambda:None,refresh=False)
        ctl.stop()
        assert ctl.status()["stop_requested"]
    finally:
        gate.set()
        ctl.thread.join(4)
    assert not ctl.status()["busy"]


def test_confirmation_nonce_is_single_use_and_expires():
    ctl=Controller()
    ctl.review={"id":"first","expires_at":time.time()+5,"lines":[]}
    with pytest.raises(BusyError):
        ctl.respond("wrong","SUBMIT 123")
    ctl.respond("first","SUBMIT 123")
    assert ctl.reply=="SUBMIT 123" and ctl.answer_event.is_set()
    with pytest.raises(BusyError):
        ctl.respond("first","SUBMIT 123")
    ctl.answer_event.clear()
    ctl.review={"id":"expired","expires_at":time.time()-1}
    with pytest.raises(BusyError):
        ctl.respond("expired","SUBMIT 123")


def test_settings_preserve_other_values_and_reject_stale(tmp_path,monkeypatch):
    import yaml
    from applypilot import operations_budget
    path=tmp_path/"searches.yaml"
    original=b"# original\nqueries:\n  - query: 'C#'\njobgetter:\n  allow_jobspy: false\n"
    path.write_bytes(original)
    monkeypatch.setattr(gui,"SEARCH_CONFIG_PATH",path)
    monkeypatch.setattr(gui,"load_search_config",lambda:yaml.safe_load(path.read_text()))
    monkeypatch.setattr(gui.operations,"operation_root",lambda:tmp_path/"ops")
    revision=gui.config_revision()
    values={**operations_budget.DEFAULTS,"min_score":9}
    gui.save_settings(values,revision)
    saved=yaml.safe_load(path.read_text())
    assert saved["queries"]==[{"query":"C#"}] and saved["jobgetter"]["allow_jobspy"] is False
    assert saved["jobgetter"]["operations"]["min_score"]==9
    assert list((tmp_path/"ops"/"config-backups").glob("*.yaml"))[0].read_bytes()==original
    with pytest.raises(ValueError):
        gui.save_settings(values,revision)


def test_browser_dashboard_controls():
    if os.getenv("JOBGETTER_BROWSER_TEST")!="1":
        pytest.skip("Chromium optional outside CI")
    import uvicorn
    from playwright.sync_api import sync_playwright,expect
    ctl=FakeController()
    sock=socket.socket()
    sock.bind(("127.0.0.1",0))
    sock.listen(64)
    port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(gui.create_app(TOKEN,port,ctl),host="127.0.0.1",port=port,
                                         access_log=False,log_level="warning"))
    thread=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started: break
            time.sleep(.05)
        assert server.started
        with sync_playwright() as p:
            browser=p.chromium.launch()
            try:
                page=browser.new_page()
                page.goto(f"http://127.0.0.1:{port}/#session={TOKEN}")
                expect(page.locator("#purpose-status")).to_contain_text("0 matches to review")
                assert page.locator("#queue").is_visible()
                assert page.locator("#overview").is_hidden()
                assert page.locator("button[data-page=overview]").is_hidden()
                assert "#session" not in page.url
                page.get_by_role("button",name="Needs attention").click()
                page.locator("#attention-jobs").get_by_role("heading",name="<script>not executable</script>").wait_for()
                page.get_by_text("Advanced engineering",exact=True).click()
                page.get_by_role("button",name="Pipeline diagnostics",exact=True).click()
                page.get_by_text("Known postings",exact=True).wait_for()
                assert page.locator(".metric strong").first.inner_text()=="42"
                page.get_by_role("button",name="Full job inventory",exact=True).click()
                page.locator("#jobs").get_by_role("heading",name="<script>not executable</script>").wait_for()
                page.get_by_role("button",name="Inspect form").click()
                for _ in range(20):
                    if ctl.actions: break
                    time.sleep(.05)
                assert ctl.actions==[("application","https://example.invalid/1",False)]
                ctl.data["review"]={"id":"fixture","lines":["Review actual answers"],"prompt":"Type SUBMIT 123",
                                    "expires_at":time.time()+180}
                page.get_by_role("dialog").filter(has_text="Authorize one application").wait_for()
                page.locator("#review-reply").fill("SUBMIT 123")
                page.get_by_role("button",name="Authorize submission").click()
                for _ in range(20):
                    if len(ctl.actions)>1: break
                    time.sleep(.05)
                assert ctl.actions[-1]==("confirm","fixture","SUBMIT 123")
                ctl.data["review"]=None
                ctl.start=lambda kind,work:ctl.actions.append((kind,))
                ctl.data.update(busy=True,kind="continuous")
                page.get_by_role("button",name="Shadow trials & calibration",exact=True).click()
                page.get_by_text("Another operation is running (continuous).",exact=False).wait_for()
                assert page.get_by_role("button",name="Run local shadow trial").is_disabled()
                page.get_by_role("button",name="Stop current operation safely").click()
                page.wait_for_timeout(250)
                assert ctl.actions[-1]==("stop",)
                ctl.data.update(busy=False,kind=None)
                page.get_by_role("button",name="Run local shadow trial").click()
                page.wait_for_timeout(250)
                assert ctl.actions[-1]==("shadow",)

            finally:
                browser.close()
    finally:
        server.should_exit=True
        thread.join(5)
        sock.close()


def test_refresh_posting_requires_explicit_confirmation():
    ctl=FakeController()
    ctl.short_action=lambda kind, action: ctl.actions.append((kind,))
    client=TestClient(gui.create_app(TOKEN,PORT,ctl),base_url=ORIGIN)
    assert client.post("/api/refresh-posting",json={"url":"x"},headers=HEADERS).status_code==400
    assert not ctl.actions
    assert client.post("/api/refresh-posting",json={"url":"https://example.invalid/1","confirmed":True},headers=HEADERS).status_code==200
    assert ctl.actions==[("refresh_posting",)]


def test_material_download_is_private_exact_and_stale_safe(tmp_path,monkeypatch):
    from applypilot import database
    data=b"synthetic PDF bytes"
    path=tmp_path/"resume.pdf"
    path.write_bytes(data)
    job={"url":"https://example.invalid/job/1"}
    monkeypatch.setattr(database,"get_connection",lambda:object())
    monkeypatch.setattr(gui.workflow,"job_for",lambda conn,url:job)
    monkeypatch.setattr(gui,"latest_valid",lambda conn,root,job:{
        "bundle_id":"current","paths":{"resume.pdf":path},
        "manifest":{"files":{"resume.pdf":gui.sha(data)}}})
    client=TestClient(gui.create_app(TOKEN,PORT,FakeController()),base_url=ORIGIN)
    body={"url":job["url"],"bundle_id":"current","name":"resume.pdf"}
    assert client.post("/api/material-file",json=body).status_code==401
    assert client.post("/api/material-file",json=body,headers={**HEADERS,"Origin":"https://evil.invalid"}).status_code==403
    assert client.post("/api/material-file",json={**body,"name":"../resume.pdf"},headers=HEADERS).status_code==400
    assert client.post("/api/material-file",json={**body,"bundle_id":"old"},headers=HEADERS).status_code==400
    result=client.post("/api/material-file",json=body,headers=HEADERS)
    assert result.status_code==200 and result.content==data
    assert result.headers["Content-Disposition"]=='attachment; filename="resume.pdf"'
    assert result.headers["Cache-Control"]=="no-store"
    path.write_bytes(b"altered")
    assert client.post("/api/material-file",json=body,headers=HEADERS).status_code==400


def test_integrated_browser_review_manual_handoff_and_restart(tmp_path,monkeypatch):
    """Real server, browser, controller, SQLite, approved PDFs; no employer calls."""
    if os.getenv("JOBGETTER_BROWSER_TEST")!="1":
        pytest.skip("Chromium optional outside CI")
    import uvicorn
    from playwright.sync_api import sync_playwright,expect
    from applypilot import config,database,operations,gui_controller,jobgetter_policy
    from applypilot.materials import run_materials
    from applypilot.materials_claims import snapshot
    from test_jobgetter_pass3 import TEXT,make_pdf
    from test_jobgetter_pass4 import insert,POST
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    monkeypatch.setattr(config,"APP_DIR",tmp_path)
    monkeypatch.setattr(operations,"APP_DIR",tmp_path)
    monkeypatch.setattr(database,"DB_PATH",tmp_path/"jobs.db")
    monkeypatch.setattr(gui_controller,"load_search_config",lambda:{})
    monkeypatch.setattr(config,"load_search_config",lambda:{})
    monkeypatch.setattr(jobgetter_policy,"load_policy",lambda:jobgetter_policy.Policy())
    txt=tmp_path/"resume.txt"
    pdf=tmp_path/"resume.pdf"
    txt.write_text(TEXT,encoding="utf-8")
    pdf.write_bytes(make_pdf(TEXT))
    monkeypatch.setattr(gui,"RESUME_PATH",txt)
    monkeypatch.setattr(gui,"RESUME_PDF_PATH",pdf)
    root=gui.root_path()
    conn=database.init_db()
    url="https://example.invalid/job/manual"
    other="https://example.invalid/job/other"
    insert(conn,{**POST,"url":url,"application_url":None,"title":"C# API Developer","fit_score":8})
    insert(conn,{**POST,"url":other,"application_url":None,"title":"DevOps Engineer","fit_score":9})
    insert(conn,{"url":"https://example.invalid/job/excerpt","title":"Incomplete role","description":"Only a source excerpt"})
    snapshot(root,txt,pdf)
    assert run_materials(8,20,conn,root,make_pdf)["approved"]==2
    # Fresh, unprepared matches exercise the simplified review, independent of
    # the existing prepared/manual jobs covered by the original test.
    decisions={
        "yes":("https://example.invalid/job/yes","C# Backend Engineer"),
        "no":("https://example.invalid/job/no","COBOL Platform Engineer"),
        "later":("https://example.invalid/job/later","SQL Database Engineer"),
    }
    for key,(candidate_url,title) in decisions.items():
        insert(conn,{**POST,"url":candidate_url,"application_url":None,
                     "title":title,"fit_score":8,"salary":"$125000/year"})
    database.close_connection()
    from applypilot import operations_review
    prepared=[]
    def fixture_prepare(**kwargs):
        # Exercise the actual worker dispatch and local material path, without
        # calling any discovery, scoring, model or employer service.
        assert kwargs["materials_only"] and not kwargs["scoring_only"] and not kwargs["discovery_only"]
        db=database.init_db()
        stats=run_materials(8,20,db,root,make_pdf,
                            job_filter=lambda job:operations_review.approved(db,job))
        prepared.append(stats["approved"])
        return {"state":"complete","run_id":"fixture-preparation"},None
    monkeypatch.setattr(operations,"run",fixture_prepare)
    ctl=Controller()
    ctl.refresh()
    database.close_connection()
    sock=socket.socket()
    sock.bind(("127.0.0.1",0))
    sock.listen(64)
    port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(gui.create_app(TOKEN,port,ctl),host="127.0.0.1",port=port,
                                         access_log=False,log_level="warning"))
    thread=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started: break
            time.sleep(.05)
        assert server.started
        with sync_playwright() as p:
            browser=p.chromium.launch()
            try:
                page=browser.new_page(accept_downloads=True,viewport={"width":1280,"height":900})
                errors=[]
                page.on("pageerror",lambda e:errors.append(str(e)))
                # Abort all non-local requests, including accidental navigation.
                page.route("**/*",lambda route:route.continue_() if route.request.url.startswith(f"http://127.0.0.1:{port}/") else route.abort())
                page.goto(f"http://127.0.0.1:{port}/#session={TOKEN}")
                expect(page.locator("#purpose-status")).to_contain_text("3 matches to review")
                assert page.locator("#queue").is_visible()
                assert page.locator("#overview").is_hidden()
                page.get_by_text("Advanced engineering",exact=True).click()
                page.get_by_role("button",name="Pipeline diagnostics",exact=True).click()
                page.get_by_text("Known postings",exact=True).wait_for()
                page.get_by_role("button",name="Full job inventory",exact=True).click()
                cards=page.locator("#jobs article.job")
                cards.first.get_by_role("heading",name="DevOps Engineer").wait_for()
                target=cards.filter(has_text="C# API Developer")
                target.get_by_role("button",name="Match feedback").click()
                page.locator("#feedback-rating").select_option("excellent")
                page.locator("#feedback-note").fill("Preferred backend work")
                page.get_by_role("button",name="Save feedback").click()
                cards.first.get_by_role("heading",name="C# API Developer").wait_for(timeout=15000)
                target.get_by_role("button",name="View job & documents").click()
                page.locator("#details").wait_for()
                with page.expect_response(lambda response: response.url.endswith("/api/material-folder")) as info:
                    page.locator("#detail-actions").get_by_role("button",name="Open application folder",exact=True).click()
                response=info.value
                assert response.ok
                assert (Path(response.json()["path"])/"resume.pdf").read_bytes()==pdf.read_bytes()
                page.locator("#close-detail").click()
                page.locator("#incomplete").get_by_role("button",name="View job & documents").click()
                page.locator("#detail-content").get_by_text("Only a source excerpt",exact=False).wait_for()
                page.locator("#close-detail").click()
                # This is a synthetic user attestation only, not a browser submission.
                page.once("dialog",lambda dialog:dialog.accept())
                target.get_by_role("button",name="Mark as applied").click()
                target.wait_for(state="detached",timeout=15000)
                excerpt=page.locator("#incomplete tr").filter(has_text="Incomplete role")
                page.once("dialog",lambda dialog:dialog.dismiss())
                excerpt.get_by_role("button",name="Mark as applied",exact=True).click()
                assert excerpt.is_visible()
                page.once("dialog",lambda dialog:dialog.accept())
                excerpt.get_by_role("button",name="Mark as applied",exact=True).click()
                excerpt.wait_for(state="detached",timeout=15000)
                page.get_by_role("button",name="Applications",exact=True).click()
                page.locator("#history-list").get_by_text("Incomplete role",exact=True).wait_for()
                page.locator("#history-list").get_by_text("C# API Developer").wait_for()
                page.get_by_role("button",name="Employment analytics",exact=True).click()
                page.locator("#analytics-metrics").get_by_text("Applications",exact=True).wait_for()
                assert page.locator("#analytics-metrics .metric").first.get_by_text("2",exact=True).is_visible()

                # Review the new matches through the primary workflow. Check the
                # actual request payloads and persisted transitions, not just labels.
                page.get_by_role("button",name="Job review").click()
                matches=page.locator("#purpose-jobs article.job")
                def candidate(key):
                    return matches.filter(has=page.get_by_role("heading",name=decisions[key][1],exact=True))
                expect(matches).to_have_count(3)
                requests=[]
                page.on("request",lambda req:requests.append(req.url) if req.method=="POST" else None)
                with page.expect_request(lambda req:req.url.endswith("/api/review-choice")) as info:
                    candidate("later").get_by_role("button",name="Later",exact=True).click()
                assert info.value.post_data_json["choice"]=="later"
                assert info.value.post_data_json["url"]==decisions["later"][0]
                candidate("later").wait_for(state="detached",timeout=15000)
                candidate("no").get_by_role("button",name="No",exact=True).click()
                expect(page.locator("#feedback-rating")).to_be_hidden()
                expect(page.locator("#save-feedback")).to_be_hidden()
                page.get_by_label("Wrong technology stack",exact=True).check()
                page.locator("#feedback-note").fill("Not my stack")
                with page.expect_request(lambda req:req.url.endswith("/api/match-feedback")) as info:
                    page.get_by_role("button",name="Reject with feedback",exact=True).click()
                payload=info.value.post_data_json
                assert payload["reject"] is True and payload["rating"]=="poor"
                assert payload["reasons"]==["stack"] and payload["note"]=="Not my stack"
                candidate("no").wait_for(state="detached",timeout=15000)
                with page.expect_request(lambda req:req.url.endswith("/api/review-choice")) as info:
                    candidate("yes").get_by_role("button",name="Yes, apply",exact=True).click()
                assert info.value.post_data_json["choice"]=="yes"
                assert info.value.post_data_json["url"]==decisions["yes"][0]
                candidate("yes").wait_for(state="detached",timeout=15000)
                expect(page.locator("#continuous-start")).to_be_enabled(timeout=15000)
                page.get_by_role("button",name="Needs attention").click()
                approved=page.locator("#attention-jobs article.job").filter(has_text=decisions["yes"][1])
                approved.get_by_role("button",name="Review documents",exact=True).wait_for(timeout=15000)
                assert prepared==[1]
                assert not any(url.endswith(("/api/application","/api/confirm","/api/manual")) for url in requests)
                page.get_by_role("button",name="Full job inventory",exact=True).click()
                page.locator("#show-deferred").check()
                page.get_by_text(decisions["later"][1]+" · defer",exact=False).wait_for()
                page.get_by_text(decisions["no"][1]+" · dismiss",exact=False).wait_for()
                assert not errors
            finally:
                browser.close()
    finally:
        server.should_exit=True
        thread.join(5)
        if ctl.thread: ctl.thread.join(5)
        sock.close()
    # Reopen database and independently rebuild a fresh controller snapshot.
    fresh=Controller()
    fresh.refresh()
    data=fresh.status()["snapshot"]
    assert data["report"]["applications"]["counts"]=={"manual_applied":2}
    assert data["report"]["review"]["preference_count"]==2
    assert not any(j["url"]==url for j in data["report"]["review"]["jobs"])
    conn=database.get_connection()
    row=conn.execute("SELECT fit_score,verification_confidence FROM jobs WHERE url=?",(url,)).fetchone()
    assert tuple(row)==(8,"user_attestation")
    assert conn.execute("SELECT COUNT(*) FROM jobgetter_application_attempts").fetchone()[0]==2
    from applypilot.operations_budget import day
    from datetime import date,timedelta
    from applypilot.materials import posting_hash
    from applypilot.apply.workflow import job_for
    expected={"yes":("approve",None),"no":("dismiss",None),
              "later":("defer",(date.fromisoformat(day())+timedelta(days=1)).isoformat())}
    for key,(candidate_url,_) in decisions.items():
        job=job_for(conn,candidate_url)
        row=conn.execute("SELECT decision,until_day FROM jobgetter_review_decisions WHERE job_url=? AND posting_sha256=?",
                         (candidate_url,posting_hash(job))).fetchone()
        assert tuple(row)==expected[key]
        assert job["fit_score"]==8 and not job["applied_at"]
    assert tuple(conn.execute("SELECT rating,note FROM jobgetter_match_feedback WHERE job_url=?",
                              (decisions["no"][0],)).fetchone())==("poor","Not my stack")
    excerpt_row=conn.execute("SELECT fit_score,full_description,applied_at FROM jobs WHERE url=?",("https://example.invalid/job/excerpt",)).fetchone()
    assert excerpt_row[0] is None and excerpt_row[1] is None and excerpt_row[2]
    assert not any(j["url"].endswith("/excerpt") for j in data["report"]["review"]["incomplete_sample"])
    database.close_connection()


def test_daily_scoring_progress_is_forwarded_without_arbitrary_logs(monkeypatch):
    import logging
    from applypilot import gui_controller
    ctl=Controller()
    monkeypatch.setattr(ctl,"refresh",lambda:None)
    def run(**kwargs):
        logger=logging.getLogger("applypilot.scoring.batch")
        logger.info("Evaluating jobs 1-5 of 20: Example")
        logger.warning("Unrelated sensitive diagnostic")
        logging.getLogger("applypilot.jobgetter_router").info("Local model request: jobgetter")
        return {"state":"complete","run_id":"test"},None
    monkeypatch.setattr(gui_controller.operations,"run",run)
    ctl.run_daily()
    ctl.thread.join(5)
    assert not ctl.thread.is_alive()
    messages="\n".join(ctl.status()["messages"])
    assert "Evaluating jobs 1-5 of 20: Example" in messages
    assert "Local model request: jobgetter" in messages
    assert "Unrelated sensitive diagnostic" not in messages


def test_local_review_commit_while_daily_worker_is_busy(tmp_path,monkeypatch):
    from applypilot import database,gui_controller,operations_review
    from applypilot.materials import posting_hash
    from test_jobgetter_pass4 import insert,POST,URL
    monkeypatch.setattr(database,"DB_PATH",tmp_path/"jobs.db")
    conn=database.init_db()
    insert(conn)
    job=dict(conn.execute("SELECT * FROM jobs WHERE url=?",(URL,)).fetchone())
    database.close_connection()
    ctl=Controller()
    monkeypatch.setattr(ctl,"refresh_checkpoint",lambda:None)
    gate=threading.Event()
    ctl.start("daily",lambda:gate.wait(5),refresh=False)
    try:
        ctl.short_action("decision",lambda db:operations_review.decide(db,URL,"approve",expected_hash=posting_hash(job)))
        assert ctl.status()["busy"]
        conn=database.get_connection()
        assert operations_review.approved(conn,job)
        database.close_connection()
        ctl.short_action("decision",lambda db:operations_review.decide(db,URL,"dismiss",expected_hash=posting_hash(job)))
        conn=database.get_connection()
        assert not operations_review.approved(conn,job)
        database.close_connection()
        with pytest.raises(BusyError):
            ctl.short_action("source",lambda _:None)
    finally:
        gate.set()
        ctl.thread.join(5)
    assert not ctl.thread.is_alive()


def test_emergency_submission_control_works_while_busy(tmp_path,monkeypatch):
    from applypilot import database
    from applypilot.operations_budget import process_lock
    monkeypatch.setattr(database,"DB_PATH",tmp_path/"fixture.db")
    ctl=FakeController()
    ctl.data["busy"]=True
    with TestClient(gui.create_app(TOKEN,PORT,ctl),base_url=ORIGIN) as client:
        with process_lock(tmp_path/"operation.lock"):
            initial=client.get("/api/submission-control",headers=HEADERS).json()
            assert not initial["paused"] and not initial["unattended_enabled"]
            assert client.post("/api/submission-control",json={"paused":True,"confirmed":True}).status_code==401
            paused=client.post("/api/submission-control",json={"paused":True,"confirmed":True},headers=HEADERS).json()
            assert paused["paused"]
            assert client.post("/api/submission-control",json={"paused":False,"confirmed":True,"generation":initial["generation"]},headers=HEADERS).status_code==400
            assert client.post("/api/submission-control",json={"paused":False,"confirmed":False,"generation":paused["generation"]},headers=HEADERS).status_code==400
            resumed=client.post("/api/submission-control",json={"paused":False,"confirmed":True,"generation":paused["generation"]},headers=HEADERS).json()
            assert not resumed["paused"] and not resumed["unattended_enabled"]
    assert not ctl.actions
