"""Offline fixtures for 7.5b. No live job-board or employer calls."""
import json
import httpx
import pytest

from applypilot.database import init_db,close_connection
from applypilot.discovery import registry,expansion
from applypilot.discovery.board_adapters import available_boards,fetch_board
from applypilot.discovery.public_ats import store_feed
from applypilot.jobgetter_policy import Policy

@pytest.fixture
def db(tmp_path):
    path=tmp_path/"jobs.db"
    conn=init_db(path)
    registry.initialize(conn)
    yield conn
    close_connection(path)

def test_employer_registration_permission_and_no_arbitrary_hosts(db):
    cfg={"jobgetter":{"seed_employers":False}}
    with pytest.raises(ValueError):
        expansion.registration(cfg,"https://evil.invalid/jobs","Bad",True)
    with pytest.raises(ValueError):
        expansion.registration(cfg,"https://jobs.ashbyhq.com/example","Example",False)
    assert expansion.registration(cfg,"https://jobs.ashbyhq.com/example","Example",True)==("ashby","example")
    registry.seed(db,cfg)
    assert ("ashby","example") not in expansion.authorized(cfg)
    assert not any(r["provider"]=="ashby" for r in registry.due(db,1000,now=100))
    expansion.registration(cfg,"https://jobs.ashbyhq.com/example/123","Example",True,"Fixture documented source permission")
    registry.register(db,"ashby","another",None,"fixture")
    db.commit()
    assert expansion.authorized(cfg)=={("ashby","example")}
    rows=registry.due(db,1000,now=100,authorized=expansion.authorized(cfg))
    assert [r["token"] for r in rows if r["provider"]=="ashby"]==["example"]
    assert len(cfg["jobgetter"]["public_boards"])==1
    assert not any(r["provider"]=="ashby" for r in registry.due(db,1000,now=100,authorized=expansion.authorized(cfg),disabled=["ashby"]))
    expansion.revoke(cfg,"ashby","example")
    assert not expansion.authorized(cfg)

def test_recognition_only_registration_is_not_fetchable(db):
    cfg={"jobgetter":{"seed_employers":False}}
    expansion.registration(cfg,"https://example.icims.com/jobs/123","Example",True,"Fixture permission for source")
    registry.seed(db,cfg)
    assert not expansion.authorized(cfg)
    assert not any(r["provider"]=="icims" for r in registry.due(db,1000,now=100))
    assert expansion.snapshot(db,cfg)["employers"][0]["mode"]=="recognition_only"

def test_credentials_are_not_returned_and_toggles_preserve_other_settings(db,monkeypatch):
    monkeypatch.delenv("ADZUNA_APP_ID",raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY",raising=False)
    cfg={"jobgetter":{"operations":{"min_score":8},"public_job_feeds":False}}
    with pytest.raises(ValueError):
        expansion.toggle_board(cfg,"adzuna",True)
    monkeypatch.setenv("ADZUNA_APP_ID","private-fixture-id")
    monkeypatch.setenv("ADZUNA_APP_KEY","private-fixture-key")
    expansion.toggle_board(cfg,"adzuna",True)
    assert "adzuna" in available_boards(cfg)
    assert "private-fixture" not in json.dumps(expansion.snapshot(db,cfg))
    expansion.toggle_board(cfg,"adzuna",False)
    assert "adzuna" not in available_boards(cfg)
    expansion.toggle_board(cfg,"remoteok",True)
    assert "remoteok" in available_boards(cfg)
    assert "remotive" not in available_boards(cfg)
    assert "jobicy" not in available_boards(cfg)
    assert cfg["jobgetter"]["operations"]=={"min_score":8}

def test_search_terms_preserve_locations_and_other_configuration():
    cfg={"queries":[{"query":"old","tier":2}],"locations":[{"location":"Remote","remote":True}],"jobgetter":{"salary_floor":100000}}
    expansion.save_queries(cfg,[" C# Developer ","c# developer",".NET Engineer"])
    assert cfg["queries"]==[{"query":"C# Developer","tier":1},{"query":".NET Engineer","tier":1}]
    assert cfg["locations"]==[{"location":"Remote","remote":True}]
    assert cfg["jobgetter"]["salary_floor"]==100000
    with pytest.raises(ValueError):
        expansion.save_queries(cfg,[])

def test_jobs_every_hour_is_opt_in_bounded_and_attributed(db):
    cfg={"queries":[{"query":"C# .NET developer"}]}
    assert "jobseveryhour" not in available_boards(cfg)
    expansion.toggle_board(cfg,"jobseveryhour",True)
    assert "jobseveryhour" in available_boards(cfg)
    calls=[]
    def response(req):
        calls.append(str(req.url))
        return httpx.Response(200,json={"jobs":[
            {"url":"https://jobseveryhour.com/job/example/","title":"C# Software Developer","location":"US","remote":True,"salary":"$120K"},
            {"url":"https://evil.invalid/job/example/","title":"Software Developer","remote":True},
        ]})
    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        for attempt in (1,2,3,4):
            rows=fetch_board(client,"jobseveryhour",cfg,attempt)
            assert len(rows)==1 and rows[0]["listing_only"]
            assert not rows[0]["full_description"]
            assert rows[0]["url"].startswith("https://jobseveryhour.com/")
    assert [url.rsplit("/api/v1/",1)[-1] for url in calls]==["remote.json","skills/csharp.json","skills/dotnet.json","remote.json"]
    assert store_feed(db,rows,Policy())["new"]==1
    assert store_feed(db,rows,Policy())["existing"]==1
    assert db.execute("SELECT full_description FROM jobs").fetchone()[0] is None
    expansion.toggle_board(cfg,"jobseveryhour",False)
    assert "jobseveryhour" not in available_boards(cfg)
