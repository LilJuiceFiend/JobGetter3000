"""Job lifecycle regression tests: synthetic jobs, deterministic clocks and mock HTTP."""
from datetime import datetime, timezone, timedelta
import sqlite3
import httpx
import pytest
from applypilot import lifecycle as life, listing_verification as verify, availability, operations_review as review, database
from applypilot.materials import posting_hash
from applypilot.jobgetter_policy import load_policy
from applypilot.discovery.public_ats import store_feed
from test_jobgetter_pass4 import POST, URL, DESC, insert

NOW=datetime(2026,12,28,20,tzinfo=timezone.utc)

def ago(days=0,hours=0):
    return (NOW-timedelta(days=days,hours=hours)).isoformat()

@pytest.fixture
def db(tmp_path,monkeypatch):
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    path=tmp_path/"life.db"
    conn=database.init_db(path)
    yield conn
    database.close_connection(path)

def job(db,url=URL):
    return dict(db.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone())

def test_freshness_boundaries_and_unknown():
    f=lambda p:life.freshness({"url":URL,"posted_at":p,"discovered_at":ago(hours=2)},cfg={},now=NOW)
    assert f(ago(hours=23))["adjustment"]==1.5
    assert f(ago(hours=24))["adjustment"]==0.5
    assert f("2026-12-28")["bucket"]=="posted_today"
    assert f("2026-12-28")["adjustment"]==1
    assert f(None)["adjustment"]==0 and f(None)["age_basis"]=="first_seen"
    assert f(ago(days=14))["adjustment"]==-0.5
    assert f(ago(days=30))["adjustment"]==-1
    assert f(ago(days=60))["adjustment"]==-1.5
    assert life.posting_date("Yesterday",NOW) is None
    assert life.posting_date(NOW.timestamp()*1000,NOW)==NOW.isoformat()

def test_migrate_and_archive_without_losing_score_or_feedback(tmp_path):
    path=tmp_path/"legacy.db"
    with sqlite3.connect(path) as old:
        old.execute("CREATE TABLE jobs(url TEXT PRIMARY KEY,discovered_at TEXT,fit_score INTEGER)")
        old.execute("INSERT INTO jobs VALUES(?,?,9)",(URL,ago(days=40)))
    db=database.init_db(path)
    try:
        before=job(db)
        digest=posting_hash(before)
        assert before["posted_at"] is None
        assert life.sweep(db,{},NOW)==1
        after=job(db)
        assert after["fit_score"]==9 and posting_hash(after)==digest
        assert after["archive_reason"]=="age_unverified"
        assert not availability.closed(db,after) and availability.inactive(db,after)
        assert database.ensure_columns(db)==[]
    finally:
        database.close_connection(path)

def test_old_jobs_verified_and_manual_archives_sticky(db):
    insert(db,{**POST,"posted_at":ago(days=65),"discovered_at":ago(days=65)})
    life.observe(db,URL,verified=True,now=NOW-timedelta(days=2))
    db.commit()
    assert life.sweep(db,{},NOW)==0
    assert life.sweep(db,{},NOW+timedelta(days=2))==1
    life.observe(db,URL,verified=True,now=NOW)
    assert job(db)["archived_at"] is None
    life.archive(db,job(db),NOW)
    life.observe(db,URL,verified=True,now=NOW)
    assert job(db)["archive_reason"]=="manual"
    life.mark_active(db,URL,NOW.isoformat(),manual=True)
    assert job(db)["archived_at"] is None
    db.commit()

def test_search_sighting_is_not_verification_and_never_resets_age(db):
    insert(db,{**POST,"posted_at":ago(days=35),"discovered_at":ago(days=35)})
    life.observe(db,URL,ago(hours=2),now=NOW)
    db.commit()
    assert job(db)["posted_at"]==ago(days=35)
    assert job(db)["last_seen_at"]==NOW.isoformat() and job(db)["last_verified_at"] is None
    assert life.sweep(db,{},NOW)==1
    life.observe(db,URL,ago(hours=1),verified=True,now=NOW)
    assert job(db)["archived_at"] is None
    assert job(db)["fit_score"]==9

def test_applied_history_not_archived_and_archives_leave_both_queues(db,tmp_path):
    now=datetime.now(timezone.utc)
    stale=(now-timedelta(days=40)).isoformat()
    today=(now-timedelta(hours=1)).isoformat()
    insert(db,{**POST,"discovered_at":stale})
    incomplete="https://example.invalid/incomplete"
    insert(db,{**POST,"url":incomplete,"application_url":incomplete,"full_description":None,"fit_score":None,"discovered_at":stale})
    applied="https://example.invalid/applied"
    insert(db,{**POST,"url":applied,"application_url":applied,"applied_at":today,"discovered_at":stale})
    new="https://example.invalid/new"
    older="https://example.invalid/older"
    insert(db,{**POST,"url":new,"application_url":new,"fit_score":8,"posted_at":today,"discovered_at":today})
    insert(db,{**POST,"url":older,"application_url":older,"fit_score":9,"posted_at":(now-timedelta(days=10)).isoformat(),"discovered_at":today})
    q=review.queue(db,8,60,tmp_path/"m",tmp_path/"a",cfg={})
    assert [j["url"] for j in q["jobs"]]==[new,older]
    assert q["incomplete_count"]==0 and q["archive_count"]==2
    assert job(db,applied)["archived_at"] is None
    assert job(db,new)["fit_score"]==8 and job(db,URL)["fit_score"]==9

@pytest.mark.parametrize("code,expected",[(404,"unreachable"),(429,"unreachable"),(410,"closed"),(200,"active")])
def test_exact_employer_revalidation(db,code,expected):
    insert(db,{**POST,"posted_at":ago(days=40),"discovered_at":ago(days=40)})
    life.sweep(db,{},NOW)
    assert verify.request(db,job(db),{})=="verification_queued"
    db.commit()
    def fake(req):
        assert req.url.host=="boards-api.greenhouse.io"
        return httpx.Response(code,json={"id":12345,"absolute_url":URL,"title":POST["title"],
            "location":{"name":"Remote US"},"content":DESC})
    with httpx.Client(transport=httpx.MockTransport(fake)) as client:
        result=verify.process(db,{},5,client=client,now=NOW,sleep=lambda _:None)
        assert result[expected]==1
        assert verify.process(db,{},5,client=client,now=NOW,sleep=lambda _:None)["actual"]==0
    j=job(db)
    assert availability.closed(db,j)==(code==410)
    assert availability.inactive(db,j)==(code!=200)
    assert j["fit_score"]==9
    if code==429:
        assert db.execute("SELECT until FROM discovery_provider_pause WHERE provider='greenhouse'").fetchone()[0]>NOW.timestamp()

def test_unsupported_or_disabled_requires_manual_check(db):
    insert(db,{**POST,"url":"https://example.invalid/job/1","application_url":None})
    assert verify.request(db,job(db,"https://example.invalid/job/1"),{})=="manual_verification_required"
    assert verify.route(POST,{"jobgetter":{"direct_feeds":False}}) is None
    assert verify.route({**POST,"application_url":URL.replace("12345","12346")},{}) is None

def test_archive_preserves_feedback_and_rejection_decision(db):
    from applypilot import preferences
    insert(db,{**POST,"discovered_at":ago(days=40)})
    review.initialize(db)
    before=job(db)
    digest=posting_hash(before)
    preferences.record(db,before,"poor","Wrong stack",expected_hash=digest)
    review.decide(db,URL,"dismiss",expected_hash=digest)
    life.sweep(db,{},NOW)
    assert job(db)["archived_at"]
    assert preferences.load(db)[0][URL]["note"]=="Wrong stack"
    assert db.execute("SELECT decision FROM jobgetter_review_decisions WHERE job_url=?",(URL,)).fetchone()[0]=="dismiss"
    life.observe(db,URL,verified=True,now=NOW)
    db.commit()
    assert job(db)["archived_at"] is None
    assert db.execute("SELECT decision FROM jobgetter_review_decisions WHERE job_url=?",(URL,)).fetchone()[0]=="dismiss"
    assert posting_hash(job(db))==digest

def test_feed_observation_keeps_original_discovery_and_score(db):
    insert(db,{**POST,"posted_at":ago(days=35),"discovered_at":ago(days=35)})
    life.sweep(db,{},NOW)
    row={**POST,"posted_at":ago(hours=1)}
    store_feed(db,[row],load_policy(),verify_employer=False)
    assert job(db)["archived_at"] and job(db)["posted_at"]==ago(days=35)
    store_feed(db,[row],load_policy(),verify_employer=True)
    assert job(db)["archived_at"] is None
    assert job(db)["discovered_at"]==ago(days=35) and job(db)["fit_score"]==9
