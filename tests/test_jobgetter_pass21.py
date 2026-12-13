"""Offline regressions for the growing source registry and adapters."""
import json
from pathlib import Path

import httpx
import pytest

from applypilot.database import init_db, close_connection
from applypilot.discovery import registry
from applypilot.discovery.board_adapters import normalize_dice, normalize_feed, query_slice
from applypilot.discovery.employer_adapters import normalize_bamboo, normalize_ashby, fetch_employer
from applypilot.discovery.scheduler import discover, import_listings
from applypilot.jobgetter_policy import Policy


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "jobs.db"
    conn = init_db(path)
    registry.initialize(conn)
    yield conn
    close_connection(path)


@pytest.mark.parametrize("url,expected", [
    ("https://example.wd5.myworkdayjobs.com/en-US/External/job/Boise/Developer_R123", ("workday", "example/wd5/External")),
    ("https://example.wd1.myworkdayjobs.com/Careers/job/Remote/R1", ("workday", "example/wd1/Careers")),
    ("https://example.bamboohr.com/careers/12", ("bamboohr", "example")),
    ("https://careers-example.icims.com/jobs/21/software-engineer/job", ("icims", "careers-example")),
    ("https://job-boards.greenhouse.io/example/jobs/42", ("greenhouse", "example")),
    ("https://jobs.lever.co/example/abc", ("lever", "example")),
    ("https://jobs.eu.lever.co/example/abc", ("lever_eu", "example")),
    ("https://jobs.ashbyhq.com/example/abc", ("ashby", "example")),
    ("https://jobs.smartrecruiters.com/example/123", ("smartrecruiters", "example")),
    ("https://apply.workable.com/example/j/123", ("workable", "example")),
    ("https://example.breezy.hr/p/123", ("breezy", "example")),
    ("https://example.recruitee.com/o/developer", ("recruitee", "example")),
    ("https://example.teamtailor.com/jobs/123", ("teamtailor", "example")),
    ("https://example.taleo.net/careersection/jobdetail.ftl", ("taleo", "example")),
    ("https://example.bamboohr.com.evil.example/careers", None),
    ("https://example.wd5.myworkdayjobs.com.evil.example/External", None),
    ("https://fake@jobs.lever.co/example", None),
    ("https://jobs.lever.co:8080/example", None),
    ("https://example.workday.com/home", None),
])
def test_recognize_known_public_hosts(url, expected):
    assert registry.recognize(url) == expected


def test_vendored_seed_is_persistent_and_not_verified(db):
    first = registry.seed(db, {})
    assert first >= 378
    assert registry.seed(db, {}) == 0
    assert db.execute("SELECT COUNT(*) FROM discovery_sources WHERE last_success IS NOT NULL").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM discovery_sources WHERE provider='greenhouse'").fetchone()[0] >= 263
    assert db.execute("SELECT COUNT(*) FROM discovery_sources WHERE provider='ashby' AND mode='approval_required'").fetchone()[0] >= 71
    assert not any(r["provider"] == "ashby" for r in registry.due(db, 1000, now=100))
    assert any(r["provider"] == "ashby" for r in registry.due(db, 1000, ["ashby"], now=100))


def test_discovered_board_learned_from_job_url(db):
    db.execute("INSERT INTO jobs(url,title,application_url) VALUES (?,?,?)",
               ("https://example.com/job/1", "Developer", "https://example123.bamboohr.com/careers/12"))
    db.commit()
    registry.seed(db, {})
    row = db.execute("SELECT mode,provenance FROM discovery_sources WHERE provider='bamboohr' AND token='example123'").fetchone()
    assert tuple(row) == ("approval_required", "observed job URL")


def test_cooldown_is_provider_wide_and_persistent(db):
    for provider, token in (("greenhouse", "one"), ("greenhouse", "two"), ("lever", "three")):
        registry.register(db, provider, token, None, "fixture")
    db.commit()
    assert registry.claim(db, "greenhouse", "one", 100)
    registry.finish(db, "greenhouse", "one", "rate_limited", now=100)
    assert not registry.claim(db, "greenhouse", "two", 101)
    assert registry.claim(db, "lever", "three", 101)
    registry.finish(db, "lever", "three", "ok", new=10, seen=15, now=101)
    row = db.execute("SELECT new_total,last_success,relevance FROM discovery_sources WHERE provider='lever'").fetchone()
    assert row[0] == 10 and row[1] == 101 and row[2] > 0
    assert registry.claim(db, "greenhouse", "two", 100000)


def test_seed_history_priority(db):
    registry.register(db, "greenhouse", "fixture", None, "fixture")
    db.execute("INSERT INTO jobs(url,title,site,fit_score) VALUES(?,?,?,?)",
               ("https://example.com/job/1","Developer","greenhouse:fixture",9))
    db.commit()
    registry.seed(db,{})
    assert db.execute("SELECT relevance FROM discovery_sources WHERE token='fixture'").fetchone()[0] >= 0.5


def test_dice_payload_normalization_and_query_rotation():
    row = next(normalize_dice({"data":[{"detailsPageUrl":"https://www.dice.com/job-detail/123",
              "title":"C# Developer","salary":"$120k-$140k","summary":"C# APIs",
              "jobLocation":{"displayName":"US"},"workplaceTypes":["Remote"]}]}))
    assert row["url"].startswith("https://www.dice.com/") and "Remote" in row["location"]
    assert row["site"] == "dice" and row["listing_only"]
    cfg={"queries":[{"query":x} for x in ("a","b","c","d","e")]}
    assert query_slice(cfg,1,2)==["a","b"]
    assert query_slice(cfg,2,2)==["c","d"]
    assert query_slice(cfg,3,2)==["e","a"]


def test_feed_normalization():
    job = next(normalize_feed("jobicy", {"jobs":[{"url":"https://jobicy.com/jobs/example",
        "jobTitle":"Software Engineer","jobGeo":"USA","jobDescription":"<p>C#</p>"}]}))
    assert job["site"]=="jobicy" and job["full_description"]=="C#"
    assert job["location"]=="USA Remote"
    job = next(normalize_feed("adzuna", {"results":[{"redirect_url":"https://example.com/job/1",
        "title":"Software Engineer","salary_min":90000,"salary_max":100000}]}))
    assert job["salary"] is None


def test_optional_ats_normalization():
    jobs = list(normalize_bamboo("fixture", {"result":[{"id":12,"jobOpeningName":"C# Developer",
        "location":{"city":"Boise","state":"ID"},"isRemote":True}]}))
    assert jobs[0]["url"]=="https://fixture.bamboohr.com/careers/12"
    assert jobs[0]["listing_only"]
    assert list(normalize_ashby("fixture",{"jobs":[{"title":"Developer","isListed":False}]})) == []


def test_workday_only_fixed_vendor_requests():
    calls=[]
    def transport(req):
        calls.append(str(req.url))
        if req.method=="POST":
            return httpx.Response(200,json={"jobPostings":[
                {"title":"Software Engineer","locationsText":"US Remote","externalPath":"/job/Remote/Developer_R1"},
                {"title":"Software Engineer","locationsText":"US Remote","externalPath":"https://evil.example/job"}]})
        return httpx.Response(200,json={"jobPostingInfo":{"jobDescription":"<p>C#</p>"}})
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        jobs=fetch_employer(client,"workday","fixture/wd1/External",{},1,Policy(),set(),lambda _:None)
    assert len(jobs)==1 and len(calls)==2
    assert all(url.startswith("https://fixture.wd1.myworkdayjobs.com/") for url in calls)


def test_manual_import_does_not_fetch(db,tmp_path):
    path=tmp_path/"jobs.json"
    path.write_text(json.dumps([{"url":"https://www.monster.com/job-openings/example",
        "title":"Software Engineer","location":"Remote US","full_description":"C#"}]),encoding="utf-8")
    result=import_listings(db,path,"monster",Policy())
    assert result["new"]==1
    row=db.execute("SELECT site, detail_scraped_at, detail_error FROM jobs").fetchone()
    assert row[0]=="monster" and row[1] and row[2]
    assert import_listings(db,path,"monster",Policy())["existing"]==1


def test_scheduler_reports_attempts_and_stops_provider(db,monkeypatch):
    import applypilot.discovery.scheduler as scheduler
    monkeypatch.setattr(scheduler,"available_boards",lambda cfg: {"remoteok"})
    monkeypatch.setattr(scheduler,"load_policy",lambda: Policy())
    calls=[]
    def transport(req):
        calls.append(str(req.url))
        if req.url.host=="remoteok.com":
            return httpx.Response(200,json=[{"id":"1","position":"Software Engineer",
                "url":"https://remoteok.com/remote-jobs/example","location":"US","description":"C# "*100}])
        return httpx.Response(429)
    cfg={"jobgetter":{"max_employers_per_run":3,"seed_employers":False}}
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        report=discover(cfg,db,client=client,sleep=lambda _:None,clock=lambda:100000)
        second=discover(cfg,db,client=client,sleep=lambda _:None,clock=lambda:100001)
    assert report["board_attempts"]==1 and report["new"]==1
    assert report["attempted"]==report["succeeded"]+report["errors"]
    assert second["board_attempts"]==0
    assert db.execute("SELECT COUNT(*) FROM discovery_runs").fetchone()[0]==2


def test_long_excerpt_is_not_score_ready_and_can_be_upgraded(db):
    from applypilot.discovery.public_ats import store_feed
    item={"url":"https://example.com/job/123","title":"Software Engineer","location":"Remote US",
          "full_description":"C# developer summary. "*100,"site":"dice","listing_only":True,
          "description_is_excerpt":True}
    assert store_feed(db,[item],Policy())["new"]==1
    row=db.execute("SELECT description,full_description,detail_error FROM jobs").fetchone()
    assert row[0] and row[1] is None and row[2]
    assert store_feed(db,[item],Policy())["existing"]==1
    assert db.execute("SELECT full_description FROM jobs").fetchone()[0] is None
    assert store_feed(db,[{**item,"description_is_excerpt":False}],Policy())["existing"]==1
    assert db.execute("SELECT full_description FROM jobs").fetchone()[0]==item["full_description"]
