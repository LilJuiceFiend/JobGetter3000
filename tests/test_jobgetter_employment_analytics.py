"""Employment metrics use recorded submissions, never discovery or starts."""
from datetime import datetime,timezone
import pytest
from applypilot import employment_analytics as analytics,handoff,materials,operations_review
from applypilot.apply import ledger,workflow
from applypilot.database import init_db,close_connection
from test_jobgetter_pass4 import POST,insert

@pytest.fixture
def db(tmp_path):
    path=tmp_path/"analytics.db"
    conn=init_db(path)
    workflow.setup(conn)
    operations_review.initialize(conn)
    handoff.initialize(conn)
    yield conn
    close_connection(path)

def posting(db,n,**extra):
    url="https://example.invalid/job/"+str(n)
    insert(db,{**POST,"url":url,"application_url":None,**extra})
    return workflow.job_for(db,url)

def event(db,job,state,at):
    db.execute("INSERT INTO jobgetter_handoff_events(job_url,posting_sha256,state,note,at) VALUES(?,?,?,?,?)",
               (job["url"],materials.posting_hash(job),state,"",at))
    db.commit()

def test_recorded_cohorts_and_distinct_responses(db,monkeypatch):
    first=posting(db,1,site="greenhouse:example",fit_score=9)
    second=posting(db,2,site="dice",fit_score=7)
    started=posting(db,3)
    legacy=posting(db,4,applied_at="2026-11-01T12:00:00+00:00")
    unknown=posting(db,5,applied_at="unknown")
    monkeypatch.setattr(ledger,"now",lambda:"2026-11-25T12:00:00+00:00")
    ledger.manual_applied(db,first)
    monkeypatch.setattr(ledger,"now",lambda:"2026-12-13T12:00:00+00:00")
    ledger.manual_applied(db,second)
    event(db,started,"started","2026-12-13T12:00:00+00:00")
    event(db,first,"interview_requested","2026-11-28T12:00:00+00:00")
    event(db,first,"interview_requested","2026-12-01T12:00:00+00:00")
    event(db,first,"employer_rejected","2026-12-05T12:00:00+00:00")
    event(db,second,"blocked","2026-12-13T13:00:00+00:00")
    result=analytics.report(db,datetime(2026,12,14,12,tzinfo=timezone.utc))
    month=result["windows"]["30"]
    assert (month["applications"],month["responses"],month["interviews"],month["rejections"])==(2,1,1,1)
    assert month["response_rate"]==50 and month["interview_rate"]==50
    assert month["median_response_days"]==3
    assert month["aged_14_days"]["applications"]==1
    assert month["aged_14_days"]["interview_rate"]==100
    assert result["windows"]["7"]["applications"]==1
    assert result["windows"]["all"]["applications"]==4
    assert result["windows"]["all"]["unknown_dates"]==1
    assert result["windows"]["all"]["attributed"]==2
    assert result["today"]==0
    assert sum(d["applications"] for d in month["daily"])==2

def test_material_attribution_is_explicit_and_survives_job_edits(db,monkeypatch):
    job=posting(db,1,site="dice",fit_score=8)
    bid="a"*64
    db.execute("INSERT INTO jobgetter_materials(job_url,bundle_id,approval_id,posting_sha256,mode,created_at) VALUES(?,?,?,?,?,?)",
               (job["url"],bid,"fixture",materials.posting_hash(job),"reordered","2026-12-12"))
    db.commit()
    monkeypatch.setattr(ledger,"now",lambda:"2026-12-13T12:00:00+00:00")
    aid=ledger.manual_applied(db,job,used_bundle_id=bid)
    db.execute("UPDATE jobs SET fit_score=10,site='other',title='Changed' WHERE url=?",(job["url"],))
    db.commit()
    row=db.execute("SELECT * FROM jobgetter_application_attribution WHERE attempt_id=?",(aid,)).fetchone()
    assert (row["fit_score"],row["source"],row["bundle_id"],row["material_mode"])==(8,"dice",bid,"reordered")
    result=analytics.report(db,datetime(2026,12,14,12,tzinfo=timezone.utc))["windows"]["30"]
    assert result["by_fit"][0]["label"]=="8/10"
    assert result["by_version"][0]["label"]==bid

def test_no_application_no_rate_and_uncertain_not_counted(db):
    job=posting(db,1)
    aid=ledger.reserve(db,job,None,None)
    ledger.transition(db,aid,"submitting")
    ledger.transition(db,aid,"uncertain")
    result=analytics.report(db)["windows"]["all"]
    assert result["applications"]==0
    assert result["interview_rate"] is None
    assert result["response_rate"] is None
