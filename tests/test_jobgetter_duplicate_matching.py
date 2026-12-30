import pytest
from applypilot import duplicates,operations_review,availability
from applypilot.apply import workflow,ledger
from applypilot.database import init_db,close_connection
from applypilot.materials import posting_hash
from applypilot.duplicate_matcher import compare,employer
from applypilot.discovery.public_ats import store_feed
from applypilot.jobgetter_policy import Policy
from test_jobgetter_pass4 import POST,insert

@pytest.fixture
def db(tmp_path):
    path=tmp_path/"duplicates.db"
    conn=init_db(path)
    workflow.setup(conn)
    operations_review.initialize(conn)
    yield conn
    close_connection(path)

def job(db,n,**fields):
    url="https://example.invalid/job/"+str(n)
    insert(db,{**POST,"url":url,"application_url":None,"title":"Senior C# Developer",
               "company":"Acme Inc","salary":"$120k-$140k","site":"dice","location":"Remote US",**fields})
    return workflow.job_for(db,url)

def test_match_history_and_link_more_than_one_alias(db):
    applied=job(db,1)
    rejected=job(db,2,title="Senior C# Software Developer")
    closed=job(db,3)
    current=job(db,4)
    later=job(db,5)
    ledger.manual_applied(db,applied)
    operations_review.decide(db,rejected["url"],"dismiss",expected_hash=posting_hash(rejected))
    availability.set_closed(db,closed["url"],posting_hash(closed))
    rows={j["url"]:j for j in duplicates.search(db,current["url"],None)}
    assert "Already applied" in rows[applied["url"]]["statuses"]
    assert "Previously rejected by you" in rows[rejected["url"]]["statuses"]
    assert "Posting closed" in rows[closed["url"]]["statuses"]
    assert "Same advertised pay" in rows[applied["url"]]["reasons"]
    for alias in (current,later):
        duplicates.mark(db,alias["url"],applied["url"],posting_hash(alias),posting_hash(applied))
        assert ledger.find_conflict(db,alias)
    assert len(duplicates.group_urls(db,applied["url"]))==3
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==5

def test_company_filter_and_conflicting_requisitions(db):
    current=job(db,1)
    other=job(db,2,company="Different Employer")
    original=job(db,3,company=None,site="greenhouse:acme")
    matches=duplicates.search(db,current["url"],"acme")
    assert original["url"] in {r["url"] for r in matches}
    assert other["url"] not in {r["url"] for r in matches}
    assert employer(original)==("acme","ATS tenant (not verified company name)")
    a={**current,"url":"https://boards.greenhouse.io/acme/jobs/123"}
    b={**current,"url":"https://boards.greenhouse.io/acme/jobs/456"}
    assert "Different requisition IDs on same employer ATS" in compare(a,b)["warnings"]

def test_company_saved_without_changing_approval_hash(db):
    current=job(db,1,company=None)
    before=posting_hash(current)
    stats=store_feed(db,[{**current,"company":"Acme"}],Policy())
    assert stats["existing"]==1
    refreshed=workflow.job_for(db,current["url"])
    assert refreshed["company"]=="Acme"
    assert posting_hash(refreshed)==before
    store_feed(db,[{**current,"company":"Conflicting name"}],Policy())
    assert workflow.job_for(db,current["url"])["company"]=="Acme"


def test_remote_city_variants_exact_and_history_protected(db):
    a=job(db,1,company="Acme, Inc.",title="Senior C# Developer",location="Remote Detroit",salary="$120k-$140k")
    b=job(db,2,company="ACME INC",title="senior c# developer",location="Remote San Francisco",salary="USD120000-USD140000/year")
    m=compare(a,b)
    assert m["confidence"]==100 and m["automatic_duplicate"]
    ledger.manual_applied(db,a)
    assert duplicates.automatic_groups(db)=={b["url"]:a["url"]}
    assert ledger.find_conflict(db,b)
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==2
    assert db.execute("SELECT COUNT(*) FROM jobgetter_manual_duplicates").fetchone()[0]==0


def test_confidence_pay_missing_overlap_and_requisition_conflict(db):
    a=job(db,1,location="Remote Detroit")
    b=job(db,2,location="Remote San Francisco",salary="$125k-$145k")
    assert compare(a,b)["confidence"]==95
    assert not compare(a,b)["automatic_duplicate"]
    assert compare(a,{**b,"salary":None})["confidence"]==85
    assert not compare(a,{**b,"salary":"competitive"})["automatic_duplicate"]
    assert compare({**a,"salary":"$60-$72/hour"},{**b,"salary":"USD60-72/hr"})["confidence"]==100
    assert not compare(a,{**b,"salary":a["salary"],"location":"San Francisco onsite"})["automatic_duplicate"]
    a={**a,"url":"https://job-boards.greenhouse.io/acme/jobs/123"}
    b={**b,"url":"https://job-boards.greenhouse.io/acme/jobs/456","salary":a["salary"]}
    assert compare(a,b)["confidence"]<100 and not compare(a,b)["automatic_duplicate"]


def test_rejected_exact_variant_suppressed_no_decision_mutation(db):
    a=job(db,1,location="Remote Detroit")
    b=job(db,2,location="Remote San Francisco")
    operations_review.decide(db,a["url"],"dismiss",expected_hash=posting_hash(a))
    assert duplicates.automatic_groups(db)=={b["url"]:a["url"]}
    assert db.execute("SELECT COUNT(*) FROM jobgetter_review_decisions").fetchone()[0]==1
    assert db.execute("SELECT jobgetter_state FROM jobs WHERE url=?",(b["url"],)).fetchone()[0]!= "duplicate"
