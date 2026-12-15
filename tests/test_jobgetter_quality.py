"""Offline discovery-quality tests. No employer or model calls."""
import httpx
import pytest
from datetime import datetime,timezone
from applypilot.database import init_db,close_connection
from applypilot.discovery import quality
from applypilot.jobgetter_policy import Policy
from applypilot import operations_enrichment as enrichment
from test_jobgetter_pass4 import POST,insert

@pytest.fixture
def db(tmp_path,monkeypatch):
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    path=tmp_path/"quality.db"
    conn=init_db(path)
    yield conn
    close_connection(path)

def test_preliminary_rank_never_changes_fit_or_drops_unmatched_jobs():
    cfg={"queries":[{"query":"C# Developer"},{"query":".NET Engineer"}]}
    policy=Policy(salary_floor=100000,salary_target=120000)
    first={"url":"https://example.invalid/1","title":"C# .NET Developer","location":"Remote US","salary":"$120k-$140k","discovered_at":"2026-12-12","fit_score":None}
    second={"url":"https://example.invalid/2","title":"Software Engineer","location":"Remote US","salary":None,"discovered_at":"2026-12-13","fit_score":None}
    now=datetime(2026,12,14,tzinfo=timezone.utc)
    signal=quality.signals(first,cfg,policy,now)
    assert signal["title_hits"]==[".net","c#"]
    assert signal["discovered_days_ago"]==2
    assert quality.rank_pending([second,first],cfg,policy)==[first,second]
    assert first["fit_score"] is None and second["fit_score"] is None

def test_source_yield_distinguishes_scored_from_incomplete(db):
    for i,(site,score,description) in enumerate([
        ("greenhouse:one",9,"text"),
        ("greenhouse:two",6,"text"),
        ("dice",None,None),
        ("dice",None,"text"),
    ]):
        insert(db,{"url":f"https://example.invalid/{i}","title":"Developer","site":site,
                   "fit_score":score,"full_description":description})
    data={r["source"]:r for r in quality.source_yield(db,8)}
    assert data["greenhouse"]["known"]==2
    assert data["greenhouse"]["match_rate"]==50.0
    assert data["dice"]["match_rate"] is None
    assert data["dice"]["incomplete"]==1 and data["dice"]["pending"]==1

def test_similar_title_is_only_suggestion(db):
    a={**POST,"url":"https://example.invalid/a","application_url":None}
    b={**POST,"url":"https://example.invalid/b","application_url":None}
    insert(db,a);insert(db,b)
    assert quality.similar(db,a)[0]["url"]==b["url"]
    assert db.execute("SELECT COUNT(*) FROM jobs WHERE jobgetter_state='duplicate'").fetchone()[0]==0

def test_failed_direct_enrichment_defers_only_exact_posting(db,monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config,"load_search_config",lambda:{"jobgetter":{"dice":False}})
    monkeypatch.setattr(enrichment,"load_policy",lambda:Policy())
    a={**POST,"full_description":None,"fit_score":None}
    b={**a,"url":POST["url"].replace("12345","12346"),"application_url":POST["url"].replace("12345","12346")}
    insert(db,a);insert(db,b)
    calls=[]
    def fetch(client,route,job,policy):
        calls.append(job["url"])
        if job["url"]==a["url"]:
            raise httpx.HTTPStatusError("not found",request=httpx.Request("GET",route.api_url),
                                       response=httpx.Response(404))
        return {**job,"full_description":"C# work. "*40},None,None
    monkeypatch.setattr(enrichment,"current_posting",fetch)
    with httpx.Client(transport=httpx.MockTransport(lambda _:pytest.fail("Unexpected request"))) as client:
        first=enrichment.enrich(db,10,client,sleep=lambda _:None)
        second=enrichment.enrich(db,10,client,sleep=lambda _:None)
    assert first["errors"]==1 and first["enriched"]==1
    assert second["attempted"]==0 and second["retry_deferred"]==1
    assert calls.count(a["url"])==1 and calls.count(b["url"])==1
    assert db.execute("SELECT full_description FROM jobs WHERE url=?",(a["url"],)).fetchone()[0] is None
