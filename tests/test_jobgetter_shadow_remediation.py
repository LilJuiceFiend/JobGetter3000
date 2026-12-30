"""Pass 8.6.2: synthetic data only, no live model or employer requests."""
from datetime import UTC, datetime, timedelta

import pytest

from applypilot import autonomy, shadow, shadow_repair, operations_review, jobgetter_policy
from applypilot.apply import ledger, workflow
from applypilot.materials import posting_hash
from test_jobgetter_autonomy import db, insert, score, get, POLICY, RESUME
from test_jobgetter_shadow import local_context

FRESH = datetime.now(UTC).isoformat()
OLD = (datetime.now(UTC)-timedelta(days=20)).isoformat()


@pytest.mark.parametrize("loc", ["United States (Remote)", "Remote (U.S.)", "Fully remote — USA",
                                  "U.S. / Remote", "100% Remote, United States of America",
                                  "Remote anywhere in the United States", "Remote within the US", "Remote (US only)"])
def test_nationwide_scope(loc):
    assert autonomy.geography({"location":loc,"full_description":"No travel required."}) is None


@pytest.mark.parametrize("desc", ["Must reside in Texas.", "Only in California.", "Candidates based in New York.",
                                  "Remote from select states.", "Hybrid twice weekly.", "Travel monthly."])
def test_scope_never_overrides_restrictions(desc):
    assert autonomy.geography({"location":"United States (Remote)","full_description":desc})


def test_no_inferred_remote_or_geography():
    assert autonomy.geography({"location":"United States","full_description":"Clients in all 50 states."})
    assert autonomy.geography({"location":"Remote","full_description":"Software development."})
    assert autonomy.geography({"location":"Remote US - California","full_description":"C#."})


@pytest.mark.parametrize("text,expected",[
    ("Base salary: $120,000-$140,000/year", "$120,000-$140,000/year"),
    ("Annual base salary: $120,000-$140,000", "$120,000-$140,000/year"),
    ("Annual base salary:\n$120,000-$140,000", "$120,000-$140,000/year"),
    ("Salary range: $120k-$140k",None),
    ("Compensation: competitive",None),
    ("Base salary: $120,000-$140,000/year\nBonus $5000",None),
    ("Salary: CAD120000/year",None),
])
def test_repair_only_explicit_supported_salary(text,expected):
    job={"salary":None,"title":"Software Engineer","full_description":text}
    assert shadow_repair.salary_candidate(job)==expected


def test_repair_preserves_score_and_history(db,tmp_path):
    j=score(db,insert(db, salary=None, full_description="Full-time C#.\nAnnual base salary: $120000-$140000",
                      posted_at=FRESH))
    shadow_repair.initialize(db)
    old_fit=j["fit_provenance"]
    old=posting_hash(j)
    shadow.run(db,{},limit=1,evidence_class="synthetic",material_root=tmp_path,answer_root=tmp_path)
    r=shadow.report(db)
    assert r["metrics"]["compensation_evidence_counts"]=={"extractable_labelled_rate":1}
    assert shadow_repair.repair_salary(db,j,shadow_repair.salary_candidate(j))
    now=get(db)
    assert now["salary"]=="$120000-$140000/year" and now["fit_provenance"]==old_fit
    assert posting_hash(now)!=old
    assert shadow_repair.STALE in autonomy.evaluate(db,now,autonomy.DEFAULTS,POLICY,autonomy.current_context(db))["reasons"]
    assert shadow.report(db,r["run"]["id"])["cases"]==r["cases"]
    assert db.execute("SELECT before_salary,after_salary FROM jobgetter_shadow_repairs").fetchone()[0] is None
    assert db.execute("SELECT COUNT(*) FROM jobgetter_application_attempts").fetchone()[0]==0
    score(db,now)
    prior=db.execute("SELECT posting_sha256,fit_provenance FROM jobgetter_score_history ORDER BY id DESC LIMIT 1").fetchone()
    assert prior[0]==old and prior[1]==old_fit


def test_promising_cohort_does_not_count_old_unknown_or_protected(db,tmp_path):
    first=score(db,insert(db,url="https://example.invalid/fresh",title="Software developer",posted_at=FRESH))
    score(db,insert(db,url="https://example.invalid/old",title="Data Engineer",posted_at=OLD))
    score(db,insert(db,url="https://example.invalid/unknown",title="QA Analyst",posted_at=None))
    held=score(db,insert(db,url="https://example.invalid/held",title="Team lead",posted_at=FRESH))
    ledger.manual_applied(db,held)
    args={"material_root":tmp_path,"answer_root":tmp_path}
    shadow.run(db,{},cohort="representative",**args)
    old=shadow.report(db)["run"]["id"]
    shadow.run(db,{},cohort="promising",**args)
    r=shadow.report(db)
    assert r["run"]["cohort"]=="promising" and [c["url"] for c in r["cases"]]==[first["url"]]
    assert shadow.report(db,cohort="representative")["run"]["id"]==old
    c=r["cases"][0]
    shadow.review(db,c["id"],c["evidence_sha256"],"agree")
    assert shadow.report(db)["metrics"]["qualification_reviewed"]==0
    assert shadow.report(db)["metrics"]["independent_reviewed"]==1


def test_bulk_atomic_holds_not_independent(db,tmp_path):
    for i,title in enumerate(("Data engineer","Software engineer")):
        score(db,insert(db,url=f"https://example.invalid/{i}",title=title,salary="$90000/year"))
    shadow.run(db,{},material_root=tmp_path,answer_root=tmp_path)
    r=shadow.report(db)
    reason="Disclosed lower compensation bound below autonomy minimum"
    items=[{"case_id":c["id"],"evidence_sha256":c["evidence_sha256"]} for c in r["cases"]]
    invalid=[items[0],{**items[1],"evidence_sha256":"stale"}]
    with pytest.raises(ValueError):
        shadow.review_bulk(db,r["run"]["id"],reason,invalid,True,{})
    assert db.execute("SELECT COUNT(*) FROM jobgetter_shadow_feedback").fetchone()[0]==0
    assert shadow.review_bulk(db,r["run"]["id"],reason,items,True,{})["count"]==2
    m=shadow.report(db)["metrics"]
    assert m["bulk_reviewed"]==2 and m["reviewed"]==2 and m["qualification_reviewed"]==0
    assert m["eligible_gate_validation"]=="not_measured" and m["hard_gate_violation_rate"] is None
    with pytest.raises(ValueError):
        shadow.review_bulk(db,r["run"]["id"],reason,items,True,{})
    assert not db.execute("SELECT 1 FROM jobgetter_review_decisions").fetchone()
    shadow.review(db,items[0]["case_id"],items[0]["evidence_sha256"],"agree")
    assert shadow.report(db)["metrics"]["qualification_reviewed"]==1


def test_repair_selection_only_promising_and_no_duplicate_or_dismissed(db):
    a=insert(db,url="https://example.invalid/a",title="C# developer",company="Acme",posted_at=FRESH,fit_score=10)
    insert(db,url="https://example.invalid/b",title="C# Developer",company="ACME",posted_at=FRESH,fit_score=9,location="US remote")
    d=insert(db,url="https://example.invalid/d",title="C# architect",posted_at=FRESH,fit_score=10)
    operations_review.decide(db,d["url"],"dismiss",expected_hash=posting_hash(d))
    insert(db,url="https://example.invalid/old",title="Old developer",posted_at=OLD,fit_score=10)
    insert(db,url="https://example.invalid/low",title="Low developer",posted_at=FRESH,fit_score=5)
    insert(db,url="https://example.invalid/under",title="Underpaid developer",posted_at=FRESH,fit_score=10,salary="$60000/year")
    selected=shadow_repair.candidates(db,{},POLICY,autonomy.DEFAULTS,autonomy.current_context(db),stage="scoring",limit=25)
    # Remote wording variants still group; a dismissed or old job is never selected.
    assert [j["url"] for j in selected]==[a["url"]]


def test_repair_retrieval_is_scoped_and_live_salary_reproducible(db,monkeypatch):
    import httpx
    from applypilot import operations_enrichment
    monkeypatch.setattr(operations_enrichment,"load_policy",lambda:POLICY)
    url="https://job-boards.greenhouse.io/example/jobs/12345"
    other="https://job-boards.greenhouse.io/example/jobs/98765"
    for u in (url,other):
        insert(db,url=u,title="C# Developer",posted_at=FRESH,full_description=None,salary=None)
    calls=[]
    desc="<p>Full-time C# development. No travel required. Develop .NET applications and maintain integrations with cloud services.</p><p>Annual base salary: $120000-$140000</p>"
    def respond(req):
        calls.append((req.method,str(req.url)))
        assert req.method=="GET" and "/12345" in str(req.url)
        return httpx.Response(200,json={"id":12345,"title":"C# Developer","absolute_url":url,
            "location":{"name":"United States (Remote)"},"content":desc})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        r=operations_enrichment.enrich(db,1,client,sleep=lambda _:None,job_urls={url},cfg={})
        assert r["enriched"]==1
        assert get(db,url)["salary"]=="$120000-$140000/year"
        assert get(db,other)["full_description"] is None
        from applypilot.apply.safe_routes import current_posting,route_for
        live,_,_=current_posting(client,route_for(url),get(db,url),POLICY)
        assert live["salary"]==get(db,url)["salary"]
    assert len(calls)==2


def test_repair_runs_only_bounded_enrichment_and_scoring(db,tmp_path,monkeypatch):
    from applypilot import config, database, operations
    from applypilot.scoring import scorer
    monkeypatch.setattr(database,"init_db",lambda:db)
    monkeypatch.setattr(operations,"operation_root",lambda:tmp_path/"operations")
    resume=tmp_path/"resume.txt"
    resume.write_text(RESUME)
    monkeypatch.setattr(config,"RESUME_PATH",resume)
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    j=insert(db,title="C# Developer",posted_at=FRESH,fit_score=10,salary=None,
             full_description="Full-time C#.\nAnnual base salary: $120000-$140000")
    second=insert(db,url="https://example.invalid/second",title="Data Architect",posted_at=FRESH,fit_score=9,
                  salary=None,full_description="Full-time.\nAnnual base salary: $120000-$140000")
    calls=[]
    def batched(conn,resume_text,jobs,*args):
        calls.extend(x["url"] for x in jobs)
        for x in jobs:
            score(conn,x)
        return {"scored":len(jobs),"errors":0,"cloud_requests":0,"local_requests":0}
    monkeypatch.setattr(scorer,"_run_batched",batched)
    monkeypatch.setattr(workflow,"inspect_or_submit",lambda *a,**k:pytest.fail("Repair reached application"))
    r=shadow_repair.run({},limit=1,notify=lambda _:None)
    assert r["status"]=="complete" and set(r["stages"])=={"enrichment_jobs","scoring_jobs"}
    assert r["stages"]["enrichment_jobs"]["salary_repaired"]==1
    assert r["stages"]["scoring_jobs"]["scored"]==1 and calls==[j["url"]]
    assert get(db,second["url"])["salary"] is None
    assert not db.execute("SELECT 1 FROM jobgetter_application_attempts").fetchone()
    assert db.execute("SELECT SUM(used) FROM jobgetter_daily_budget WHERE kind='application_attempts'").fetchone()[0] is None


def test_repair_and_bulk_api_requires_confirmation_and_rejects_submit():
    from fastapi.testclient import TestClient
    from test_jobgetter_gui import ORIGIN, PORT, TOKEN, HEADERS, FakeController
    from applypilot.jobgetter_gui import create_app
    class Controller(FakeController):
        def start(self,kind,work):
            self.actions.append(kind)
        def short_action(self,kind,work):
            self.actions.append(kind)
    ctl=Controller()
    client=TestClient(create_app(TOKEN,PORT,ctl),base_url=ORIGIN)
    assert client.post("/api/shadow-repair",json={"limit":1,"confirmed":True}).status_code==401
    for body in ({"limit":26,"confirmed":True},{"limit":1,"confirmed":False},
                 {"limit":1,"confirmed":True,"submit":True}):
        assert client.post("/api/shadow-repair",headers=HEADERS,json=body).status_code==400
    assert client.post("/api/shadow-run",headers=HEADERS,json={"cohort":"invalid"}).status_code==400
    assert client.post("/api/shadow-bulk-feedback",headers=HEADERS,json={"run_id":"x","reason":"invalid",
        "items":[],"confirmed":True}).status_code==400
    assert not ctl.actions
    assert client.post("/api/shadow-repair",headers=HEADERS,json={"limit":1,"confirmed":True}).status_code==200
    assert client.post("/api/shadow-run",headers=HEADERS,json={"cohort":"promising","limit":1}).status_code==200
    assert ctl.actions==["shadow_repair","shadow"]
