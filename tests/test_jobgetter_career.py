"""Career knowledge regressions with synthetic data only."""
import json
import pytest
from applypilot import career
from applypilot.database import init_db,close_connection
from applypilot.jobgetter_policy import Policy
from applypilot.scoring.batch import score_batch
from test_jobgetter_pass3 import approved

JOB={"title":"C# API Developer","full_description":"C# APIs, SQL and Docker","location":"Remote US"}
FACT={"statement":"Developed C# APIs for billing.","context":"Example employer, 2020-2025",
      "evidence":"Private project notes","kind":"direct","category":"experience"}


@pytest.fixture
def db(tmp_path):
    path=tmp_path/"career.db"
    conn=init_db(path)
    yield conn
    close_connection(path)


def test_draft_approval_history_and_retirement(db):
    draft=career.save(db,FACT)
    assert not career.approved_snapshot(db)["facts"]
    with pytest.raises(ValueError):
        career.save(db,FACT,draft["id"],0,approve=True)
    with pytest.raises(ValueError):
        career.save(db,{**FACT,"kind":"unclassified"},draft["id"],1,approve=True)
    approved=career.save(db,FACT,draft["id"],1,approve=True)
    assert approved["id"]==draft["id"] and approved["revision"]==2
    data=career.approved_snapshot(db)
    assert len(data["facts"])==1
    assert career.relevant(data,[JOB])[0]["id"]==draft["id"]
    assert "Private project notes" not in json.dumps(career.relevant(data,[JOB]))
    career.save(db,{**FACT,"statement":"Maintained C# APIs."},draft["id"],2)
    assert not career.approved_snapshot(db)["facts"]
    career.save(db,FACT,draft["id"],3,approve=True)
    career.save(db,None,draft["id"],4,retire=True)
    assert not career.approved_snapshot(db)["facts"]
    assert [r["status"] for r in career.history(db,draft["id"])]==["retired","approved","draft","approved","draft"]


def test_import_only_exact_drafts_and_no_reimport(db,approved):
    root=approved[0]
    assert career.import_resume(db,root)==2
    assert career.import_resume(db,root)==0
    facts=career.snapshot(db)["facts"]
    assert all(f["status"]=="draft" and f["content"]["kind"]=="unclassified" for f in facts)
    first=facts[0]
    career.save(db,None,first["id"],first["revision"],retire=True)
    assert career.import_resume(db,root)==0
    assert all(f["source"]["approval_id"]==approved[-1] for f in facts)


class FixtureRouter:
    def __init__(self,route):
        self.last_route=route
        self.local=None
        self.cloud=None
    def complete(self,task,local,cloud,validate,max_tokens):
        self.local,self.cloud=local,cloud
        raw=[{"id":0,"technical":8,"transferable":7,"seniority":7,
              "keywords":["C#"],"gaps":["Docker experience not established"],"reasoning":"Strong C# match."}]
        return validate(json.dumps(raw)),"fixture-"+self.last_route


def test_private_facts_only_local_and_mode_is_explicit(db):
    fact=career.save(db,FACT,approve=True)
    career.save(db,{**FACT,"statement":"DRAFT SECRET C#"})
    career.save(db,{**FACT,"statement":"Studied Docker","kind":"learning"},approve=True)
    data=career.approved_snapshot(db)
    router=FixtureRouter("cloud")
    result=score_batch(router,"Private original resume","Anonymous summary",[JOB],Policy(),career_data=data)[0]
    cloud=json.dumps(router.cloud)
    local=json.loads(router.local[-1]["content"])["candidate_facts"]
    assert "Anonymous summary" in cloud and "Private original resume" not in cloud
    assert FACT["statement"] not in cloud and fact["id"] not in cloud
    assert "DRAFT SECRET" not in json.dumps(local) and "Private project notes" not in json.dumps(local)
    assert any(f["kind"]=="learning" for f in local["career_facts"])
    assert "Career context:" not in result["reasoning"]
    revision=career.snapshot(db)["revision"]
    with pytest.raises(ValueError):
        career.set_mode(db,True,"stale")
    career.set_mode(db,True,revision)
    router=FixtureRouter("local")
    result=score_batch(router,"Private original resume","Anonymous summary",[JOB],Policy(),career_data=career.approved_snapshot(db))[0]
    assert router.cloud is None
    assert fact["id"]+"@1" in result["reasoning"]


def test_relevance_is_bounded_and_excludes_unrelated(db):
    career.save(db,FACT,approve=True)
    career.save(db,{**FACT,"statement":"Collected seashells.","context":""},approve=True)
    data=career.approved_snapshot(db)
    assert len(career.relevant(data,[JOB]))==1
    assert career.relevant(data,[JOB],budget=3)==[]


def test_career_api_requires_confirmation_and_private_session(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from applypilot import database,jobgetter_gui as gui
    from applypilot.gui_controller import Controller
    path=tmp_path/"api-career.db"
    database.init_db(path)
    real=database.get_connection
    monkeypatch.setattr(database,"get_connection",lambda:real(path))
    monkeypatch.setattr(gui.operations,"operation_root",lambda:tmp_path/"ops")
    ctl=Controller()
    token="test-career-token"
    origin="http://127.0.0.1:8765"
    headers={"X-JobGetter-Session":token,"Origin":origin}
    with TestClient(gui.create_app(token,8765,ctl),base_url=origin) as client:
        assert client.get("/api/career").status_code==401
        assert client.post("/api/career",json={"action":"approve","content":FACT},headers=headers).status_code==400
        assert client.get("/api/career",headers=headers).json()["facts"]==[]
        body={"action":"approve","content":FACT,"confirmed":True}
        response=client.post("/api/career",json=body,headers=headers)
        assert response.status_code==200
        fact=response.json()["facts"][0]
        assert fact["status"]=="approved"
        assert client.post("/api/career-history",json={"id":fact["id"]},headers=headers).json()["revisions"][0]["content"]==FACT
        ctl.busy=True
        assert client.post("/api/career",json=body,headers=headers).status_code==409
    database.close_connection(path)
