"""Offline Dice MCP detail fixtures; no real requests."""
import json
from types import SimpleNamespace
import pytest
from applypilot.discovery import dice_details as details
from applypilot.discovery import registry
from applypilot.database import init_db,close_connection
from applypilot.materials import posting_hash
from applypilot import operations_review
from applypilot.apply import workflow

GUID="12345678-1234-1234-1234-123456789abc"
URL="https://www.dice.com/job-detail/"+GUID
DESC="Develop and maintain ASP.NET Core APIs and SQL Server systems. "*10

@pytest.fixture
def db(tmp_path,monkeypatch):
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    path=tmp_path/"jobs.db"
    conn=init_db(path)
    workflow.setup(conn)
    operations_review.initialize(conn)
    details.initialize(conn)
    registry.initialize(conn)
    yield conn
    close_connection(path)

def insert(db,url=URL,site="dice"):
    db.execute("INSERT INTO jobs(url,title,site,location,description,application_url) VALUES(?,?,?,?,?,?)",
               (url,"C# Developer",site,"Remote US","Short summary",url))
    db.commit()
    return dict(db.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone())

def test_only_exact_dice_urls_have_guid():
    assert details.guid_for({"site":"dice","url":URL+"?source=search"})==GUID
    assert details.guid_for({"site":"dice","url":URL.replace("www.dice.com","www.dice.com.evil.invalid")}) is None
    assert details.guid_for({"site":"dice","url":URL.replace("https://","https://user@")}) is None
    assert details.guid_for({"site":"other","url":URL}) is None

def test_mcp_payload_validation():
    result=SimpleNamespace(isError=False,structuredContent={"description":DESC,"skills":[]},content=[])
    assert "ASP.NET Core" in details.unpack_detail(result)
    result.structuredContent=None
    result.content=[SimpleNamespace(type="text",text=json.dumps({"description":DESC}))]
    assert details.unpack_detail(result)
    result.structuredContent={"description":"short"}
    with pytest.raises(details.DetailError):
        details.unpack_detail(result)
    result.isError=True
    result.content=[SimpleNamespace(text="HTTP 429 Too Many Requests")]
    with pytest.raises(details.DetailError) as exc:
        details.unpack_detail(result)
    assert exc.value.restricted

def test_only_selected_posting_is_fetched(db):
    chosen=insert(db)
    other=insert(db,URL[:-1]+"d")
    calls=[]
    def fetch(guid):
        calls.append(guid)
        return DESC
    assert details.process(db,10,fetcher=fetch,sleep=lambda _:None)["attempted"]==0
    details.request(db,URL,posting_hash(chosen))
    assert details.state(db,chosen)=="queued"
    stats=details.process(db,1,fetcher=fetch,sleep=lambda _:None)
    assert stats=={"attempted":1,"enriched":1,"errors":0}
    assert calls==[GUID]
    assert db.execute("SELECT full_description FROM jobs WHERE url=?",(URL,)).fetchone()[0]==DESC.strip()
    assert db.execute("SELECT full_description FROM jobs WHERE url=?",(other["url"],)).fetchone()[0] is None
    assert not details.pending(db)
    current=workflow.job_for(db,URL)
    assert details.state(db,current)=="fetched"
    from applypilot.scoring.review_requests import pending,store
    assert [j["url"] for j in pending(db,0)]==[URL]
    assert details.tracking(db,8)[0]["status"]=="Description saved; awaiting scoring"
    assert store(db,current,{"score":6,"model":"fixture","keywords":"C#","reasoning":"Some gaps."},"2026-12-15")
    db.commit()
    assert details.tracking(db,8)[0]["status"]=="Scored below review threshold"

def test_failed_request_not_automatically_retried(db):
    job=insert(db)
    details.request(db,URL,posting_hash(job))
    def fail(guid):
        raise details.DetailError()
    assert details.process(db,5,fetcher=fail,sleep=lambda _:None)["errors"]==1
    assert details.state(db,job)=="failed"
    assert details.process(db,5,fetcher=fail,sleep=lambda _:None)["attempted"]==0
    details.request(db,URL,posting_hash(job))
    assert details.process(db,5,fetcher=lambda _:DESC,sleep=lambda _:None)["enriched"]==1

def test_provider_restriction_pauses_other_selected_requests(db):
    first=insert(db)
    second=insert(db,URL[:-1]+"d")
    for job in (first,second):
        details.request(db,job["url"],posting_hash(job))
    def restricted(guid):
        raise details.DetailError(restricted=True)
    stats=details.process(db,10,fetcher=restricted,sleep=lambda _:None)
    assert stats["attempted"]==1
    assert db.execute("SELECT until FROM discovery_provider_pause WHERE provider='dice'").fetchone()
    assert len(details.pending(db))==1
    statuses={j["url"]:j["status"] for j in details.tracking(db,8)}
    assert statuses[first["url"]].startswith("Retrieval failed: Provider")
    assert statuses[second["url"]]=="Queued; Dice provider cooldown"

def test_changed_posting_is_not_overwritten(db):
    job=insert(db)
    details.request(db,URL,posting_hash(job))
    def fetch(guid):
        db.execute("UPDATE jobs SET full_description=? WHERE url=?",("Manually supplied description",URL))
        db.commit()
        return DESC
    assert details.process(db,1,fetcher=fetch,sleep=lambda _:None)["enriched"]==0
    assert db.execute("SELECT full_description FROM jobs WHERE url=?",(URL,)).fetchone()[0]=="Manually supplied description"

def test_closed_or_dismissed_job_not_fetched(db):
    job=insert(db)
    details.request(db,URL,posting_hash(job))
    operations_review.decide(db,URL,"dismiss",expected_hash=posting_hash(job))
    assert not details.pending(db)
    with pytest.raises(ValueError):
        details.request(db,URL,posting_hash(job))


def test_legacy_saved_description_still_visible(db):
    job=insert(db)
    db.execute("UPDATE jobs SET full_description=? WHERE url=?",(DESC,URL))
    db.commit()
    rows=details.tracking(db,8,scoring_enabled=False)
    assert len(rows)==1 and rows[0]["legacy"]
    assert rows[0]["status"]=="Description saved; scoring disabled"
