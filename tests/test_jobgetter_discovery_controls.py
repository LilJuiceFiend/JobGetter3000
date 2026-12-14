"""Offline discovery control regressions; no live board requests."""
import pytest
from applypilot.discovery import controls,registry
from applypilot.discovery.board_adapters import available_boards,permitted_jobspy,JOBSPY
from applypilot.database import init_db,close_connection
from applypilot.jobgetter_policy import Policy

@pytest.fixture
def db(tmp_path):
    path=tmp_path/"jobs.db"
    conn=init_db(path)
    yield conn
    close_connection(path)

def test_permission_is_source_specific_and_revocable(db):
    cfg={"boards":["indeed","linkedin"],"jobgetter":{"allow_jobspy":True,"operations":{"min_score":8}}}
    assert not available_boards(cfg)&JOBSPY
    assert controls.status(db,cfg)["legacy_opt_in"]
    with pytest.raises(ValueError):
        controls.configure(cfg,"indeed",True,"",True)
    with pytest.raises(ValueError):
        controls.configure(cfg,"indeed",True,"Fixture source authorization",False)
    controls.configure(cfg,"indeed",True,"Fixture source authorization",True)
    assert available_boards(cfg)&JOBSPY=={"indeed"}
    assert cfg["jobgetter"]["operations"]=={"min_score":8}
    controls.configure(cfg,"linkedin",True,"Fixture source authorization",True)
    assert permitted_jobspy(cfg)=={"indeed","linkedin"}
    controls.configure(cfg,"indeed",False,"",True)
    assert available_boards(cfg)&JOBSPY=={"linkedin"}
    controls.configure(cfg,"linkedin",False,"",True)
    assert not available_boards(cfg)&JOBSPY
    assert not cfg["jobgetter"]["allow_jobspy"]

def test_status_keeps_pause_and_result_separate_from_permission(db):
    cfg={}
    controls.configure(cfg,"indeed",True,"Fixture source authorization",True)
    registry.initialize(db)
    registry.register(db,"indeed","default","Indeed","fixture","jobspy_opt_in")
    db.commit()
    import time
    now=time.time()
    assert registry.claim(db,"indeed","default",now)
    registry.finish(db,"indeed","default","blocked",now=now)
    item=next(s for s in controls.status(db,cfg)["sources"] if s["name"]=="indeed")
    assert item["permission_recorded"] and item["enabled"]
    assert item["paused_until"]>now and item["last_status"]=="blocked"
    assert not registry.due(db,1,now=now,board_names=["indeed"])

def test_manual_import_preserves_duplicate_and_description_scope(db):
    body={"source":"linkedin","url":"https://example.invalid/jobs/123",
          "application_url":"https://boards.greenhouse.io/example/jobs/123",
          "title":"C# Software Developer","location":"Remote US","salary":"$120k",
          "description":"Develop ASP.NET Core web APIs and maintain C# services. "*6,
          "full":True,"confirmed":True}
    assert controls.import_posting(db,body,Policy())["new"]==1
    assert controls.import_posting(db,body,Policy())["existing"]==1
    row=db.execute("SELECT * FROM jobs").fetchone()
    assert row["full_description"]==body["description"].strip()
    assert row["fit_score"] is None
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==1
    assert db.execute("SELECT COUNT(*) FROM discovery_sources WHERE provider='greenhouse' AND token='example'").fetchone()[0]==1
    excerpt={**body,"url":"https://example.invalid/jobs/456","application_url":"","full":False}
    assert controls.import_posting(db,excerpt,Policy())["new"]==1
    assert db.execute("SELECT full_description FROM jobs WHERE url=?",(excerpt["url"],)).fetchone()[0] is None
    with pytest.raises(ValueError):
        controls.import_posting(db,{**body,"url":"file:///etc/passwd"},Policy())
    with pytest.raises(ValueError):
        controls.import_posting(db,{**body,"confirmed":False},Policy())

def test_discovery_only_does_not_use_model_or_material_budget(db,tmp_path,monkeypatch):
    from applypilot import operations,operations_budget
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    called=[]
    def discover(n):
        called.append(n)
        return {"actual":1,"errors":0}
    def unexpected(n):
        pytest.fail("Non-discovery stage was called")
    cfg={"jobgetter":{"operations":{"discovery_runs":2}}}
    stages={"discovery_runs":discover,"scoring_jobs":unexpected,"material_jobs":unexpected,"enrichment_jobs":unexpected}
    report,_=operations.run(db,cfg,tmp_path/"ops",stages=stages,notify=lambda _:None,discovery_only=True)
    assert called==[1]
    assert set(report["stages"])=={"discovery_runs"}
    assert operations_budget.usage(db,cfg)["scoring_jobs"]["used"]==0
    assert operations_budget.usage(db,cfg)["material_jobs"]["used"]==0

def test_source_settings_require_private_session_and_fresh_revision(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from applypilot import jobgetter_gui as gui
    from applypilot.gui_controller import Controller
    import yaml
    path=tmp_path/"searches.yaml"
    path.write_text("queries: [{query: 'C#'}]\njobgetter: {operations: {min_score: 8}}\n")
    original=path.read_bytes()
    monkeypatch.setattr(gui,"SEARCH_CONFIG_PATH",path)
    monkeypatch.setattr(gui,"load_search_config",lambda:yaml.safe_load(path.read_text()))
    monkeypatch.setattr(gui.operations,"operation_root",lambda:tmp_path/"ops")
    ctl=Controller()
    headers={"X-JobGetter-Session":"token","Origin":"http://127.0.0.1:8765"}
    body={"revision":gui.config_revision(),"source":"indeed","enabled":True,"basis":"Fixture source authorization","confirmed":True}
    with TestClient(gui.create_app("token",8765,ctl),base_url=headers["Origin"]) as client:
        assert client.post("/api/discovery-controls",json=body).status_code==401
        assert client.post("/api/discovery-controls",json={**body,"confirmed":False},headers=headers).status_code==400
        assert client.post("/api/discovery-controls",json=body,headers=headers).status_code==200
        assert client.post("/api/discovery-controls",json=body,headers=headers).status_code==400
    saved=yaml.safe_load(path.read_text())
    assert saved["queries"]==[{"query":"C#"}]
    assert saved["jobgetter"]["operations"]=={"min_score":8}
    assert available_boards(saved)&JOBSPY=={"indeed"}
    assert list((tmp_path/"ops"/"config-backups").glob("*.yaml"))[0].read_bytes()==original
