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
    from playwright.sync_api import sync_playwright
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
                page.get_by_text("Known postings",exact=True).wait_for()
                assert page.locator(".metric strong").first.inner_text()=="42"
                assert "#session" not in page.url
                page.get_by_role("button",name="Job review").click()
                page.get_by_role("heading",name="<script>not executable</script>").wait_for()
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
