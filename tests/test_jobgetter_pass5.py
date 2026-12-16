"""Pass 5 offline operational regression tests."""
import json
from pathlib import Path
import pytest
import httpx
from applypilot import operations,operations_budget as b,operations_review as r
from applypilot.apply import ledger,workflow
from applypilot.database import init_db,close_connection
from applypilot.jobgetter_policy import Policy
from test_jobgetter_pass3 import approved,make_pdf
from test_jobgetter_pass4 import POST,URL,DESC,ROUTE,insert


@pytest.fixture
def db(tmp_path,monkeypatch):
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    import applypilot.jobgetter_policy as policy
    monkeypatch.setattr(policy,"load_policy",lambda:Policy())
    path=tmp_path/"jobs.db"
    conn=init_db(path)
    b.initialize(conn)
    workflow.setup(conn)
    yield conn
    close_connection(path)


def test_budget_settlement_and_restart(db):
    ident,date=b.start_run(db)
    assert b.start_stage(db,ident,date,"scoring_jobs",10,10)==10
    b.finish_stage(db,ident,date,"scoring_jobs",3,"complete",{})
    assert b.usage(db,date=date)["scoring_jobs"]["used"]==3
    assert b.start_stage(db,ident,date,"material_jobs",10,10)==10
    second,_=b.start_run(db)
    assert db.execute("SELECT state FROM jobgetter_operation_runs WHERE id=?",(ident,)).fetchone()[0]=="interrupted"
    assert b.usage(db,date=date)["material_jobs"]["used"]==10
    assert b.start_stage(db,second,date,"scoring_jobs",10,10)==7


def test_process_lock_blocks_second_process(tmp_path):
    path=tmp_path/"op.lock"
    with b.process_lock(path):
        with pytest.raises(RuntimeError):
            with b.process_lock(path):
                pass
    with b.process_lock(path):
        assert path.exists()


def test_daily_attempt_limit_in_atomic_reservation(db,monkeypatch):
    insert(db)
    monkeypatch.setattr(b,"settings",lambda cfg=None:{**b.DEFAULTS,"application_attempts":1})
    aid=ledger.reserve(db,POST,"bundle",ROUTE.key)
    ledger.transition(db,aid,"review_required")
    with pytest.raises(ValueError,match="budget"):
        ledger.reserve(db,POST,"bundle",ROUTE.key)
    assert not ledger.find_conflict(db,POST)
    assert db.execute("SELECT used FROM jobgetter_daily_budget WHERE kind='application_attempts'").fetchone()[0]==1


def test_review_decisions_bound_to_posting(db,approved,tmp_path):
    insert(db)
    root=approved[0]
    assert r.queue(db,8,60,root,tmp_path/"missing")["counts"]["match_review"]==1
    r.decide(db,URL,"dismiss")
    assert r.queue(db,8,60,root,tmp_path/"missing")["counts"]["dismissed"]==1
    db.execute("UPDATE jobs SET full_description=? WHERE url=?",(DESC+" updated",URL))
    db.commit()
    assert r.queue(db,8,60,root,tmp_path/"missing")["shown"]==1
    r.decide(db,URL,"defer","2099-01-01")
    assert r.queue(db,8,60,root,tmp_path/"missing")["counts"]["deferred"]==1
    r.decide(db,URL,"restore")
    assert r.queue(db,8,60,root,tmp_path/"missing")["shown"]==1


def test_one_shot_runner_has_no_daily_ceiling_and_never_submits(db,approved,tmp_path):
    calls=[]
    def stage(kind,actual):
        def run(n):
            calls.append((kind,n))
            return {"actual":min(actual,n),"errors":0}
        return run
    stages={kind:stage(kind,1) for kind in ("discovery_runs","enrichment_jobs","scoring_jobs","material_jobs")}
    cfg={"jobgetter":{"operations":{"discovery_runs":1,"enrichment_jobs":1,"scoring_jobs":1,"material_jobs":1}}}
    kwargs={"conn":db,"cfg":cfg,"directory":tmp_path/"ops","stages":stages,
            "material_root":approved[0],"answer_root":tmp_path/"missing","notify":lambda _:None}
    report,path=operations.run(**kwargs)
    assert report["state"]=="complete" and len(calls)==4
    assert path.is_file() and "never performed" in report["application_execution"]
    assert report["applications"]["counts"]=={}
    second,_=operations.run(**kwargs)
    assert len(calls)==8 and all(s["state"]=="complete" for s in second["stages"].values())
    assert second["budgets"]["scoring_jobs"]["used"]==2
    assert second["budgets"]["scoring_jobs"]["limit"] is None
    assert len(list((tmp_path/"ops"/"reports").glob("*.json")))==3


def test_daily_runner_failure_is_charged_and_later_stages_continue(db,approved,tmp_path):
    def fail(n): raise RuntimeError("fixture")
    def ok(n): return {"actual":0,"errors":0}
    stages={"discovery_runs":fail,"enrichment_jobs":ok,"scoring_jobs":ok,"material_jobs":ok}
    report,_=operations.run(db,{},tmp_path/"ops",stages,approved[0],tmp_path/"missing",lambda _:None)
    assert report["state"]=="partial"
    assert report["stages"]["discovery_runs"]["state"]=="failed"
    assert report["budgets"]["discovery_runs"]["used"]==1
    assert report["stages"]["scoring_jobs"]["state"]=="complete"


def test_html_report_escapes_untrusted_title_and_blocks_javascript_links():
    html=r.report_html({"review":{"jobs":[{"title":"<script>bad()</script>","url":"javascript:bad()",
                                           "score":9,"location":"US","salary":None,"reason":"manual"}]}})
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert 'href="javascript:' not in html


def test_direct_enrichment_only_known_routes(db,monkeypatch):
    from applypilot import operations_enrichment as e
    monkeypatch.setattr(e,"load_policy",lambda:Policy())
    insert(db,{**POST,"full_description":None,"fit_score":None})
    insert(db,{"url":"https://example.invalid/unknown","title":"Software Developer"})
    calls=[]
    def handle(req):
        calls.append(str(req.url))
        return httpx.Response(200,json={"id":12345,"title":"Software Developer",
             "absolute_url":URL,"location":{"name":"Remote US"},"content":DESC})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result=e.enrich(db,1,client,lambda _:None)
    assert result["enriched"]==1 and len(calls)==1
    assert calls[0].startswith("https://boards-api.greenhouse.io/")


def test_enrichment_does_not_charge_for_already_scored_incomplete_job(db,monkeypatch):
    from applypilot import operations_enrichment as e
    monkeypatch.setattr(e,"load_policy",lambda:Policy())
    insert(db,{**POST,"full_description":None,"fit_score":9})
    calls=[]
    def handle(req):
        calls.append(str(req.url))
        raise AssertionError("Already-scored row cannot be updated by enrichment")
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result=e.enrich(db,1,client,lambda _:None)
    assert result["attempted"]==0 and calls==[]


def test_preference_feedback_is_bounded_local_and_reversible(tmp_path):
    from applypilot.database import init_db,close_connection
    from applypilot import preferences
    from applypilot.materials import posting_hash
    path=tmp_path/"feedback.db"
    conn=init_db(path)
    try:
        for i,title in enumerate(("C# API Engineer","C# API Developer","C# API Specialist","DevOps Engineer")):
            conn.execute("INSERT INTO jobs(url,title,site,fit_score,full_description) VALUES(?,?,?,?,?)",
                         (f"https://example.invalid/job/{i}",title,"fixture",8,"Original description"))
        conn.commit()
        jobs=[dict(r) for r in conn.execute("SELECT * FROM jobs ORDER BY url")]
        for j in jobs[:2]:
            preferences.record(conn,j,"excellent","Local note",posting_hash(j))
        model=preferences.load(conn)
        assert preferences.rank(jobs[0],model)["adjustment"]==2
        assert 0<preferences.rank(jobs[2],model)["adjustment"]<=1.5
        assert preferences.rank(jobs[3],model)["adjustment"]==0
        assert all(r[0]==8 for r in conn.execute("SELECT fit_score FROM jobs"))
        import pytest
        with pytest.raises(ValueError):
            preferences.record(conn,jobs[0],"poor","", "stale")
        preferences.record(conn,jobs[0],"clear","",posting_hash(jobs[0]))
        assert preferences.rank(jobs[2],preferences.load(conn))["adjustment"]==0
        conn.execute("UPDATE jobs SET full_description='Changed' WHERE url=?",(jobs[1]["url"],))
        conn.commit()
        assert not preferences.load(conn)[0]
    finally:
        close_connection(path)


def test_daily_material_budget_follows_preference_without_changing_fit(db,approved,tmp_path,monkeypatch):
    from applypilot import preferences
    from applypilot.materials import posting_hash,run_materials
    first={**POST,"url":"https://example.invalid/job/first","application_url":None,"fit_score":9}
    second={**POST,"url":"https://example.invalid/job/second","application_url":None,"fit_score":8}
    insert(db,first)
    insert(db,second)
    actual=dict(db.execute("SELECT * FROM jobs WHERE url=?",(second["url"],)).fetchone())
    preferences.record(db,actual,"excellent","",posting_hash(actual))
    result=run_materials(8,1,db,approved[0],make_pdf,job_filter=lambda job:True)
    assert result["approved"]==1
    assert db.execute("SELECT job_url FROM jobgetter_materials").fetchone()[0]==second["url"]
    assert db.execute("SELECT fit_score FROM jobs WHERE url=?",(second["url"],)).fetchone()[0]==8


def test_workstation_approval_gate_and_exact_document_review(db,approved,tmp_path,monkeypatch):
    from applypilot.materials import posting_hash,run_materials
    insert(db)
    root=approved[0]
    job=dict(db.execute("SELECT * FROM jobs WHERE url=?",(URL,)).fetchone())
    r.initialize(db)
    with pytest.raises(ValueError):
        r.decide(db,URL,"approve",expected_hash="wrong")
    assert not r.approved(db,job)
    r.decide(db,URL,"approve",expected_hash=posting_hash(job))
    assert r.queue(db,8,60,root,tmp_path/"missing")["counts"]["materials_needed"]==1
    assert run_materials(8,20,db,root,make_pdf,job_filter=lambda j:r.approved(db,j))["approved"]==1
    q=r.queue(db,8,60,root,tmp_path/"missing")
    assert q["counts"]["documents_review"]==1
    bid=q["jobs"][0]["bundle_id"]
    with pytest.raises(ValueError):
        r.approve_documents(db,URL,posting_hash(job),"wrong",root)
    r.approve_documents(db,URL,posting_hash(job),bid,root)
    assert r.queue(db,8,60,root,tmp_path/"missing")["counts"]["ready_to_apply"]==1
    db.execute("UPDATE jobs SET full_description=? WHERE url=?",(DESC+" changed",URL))
    db.commit()
    assert r.queue(db,8,60,root,tmp_path/"missing")["counts"]["match_review"]==1


def test_daily_default_materials_requires_explicit_job_approval(db,approved,monkeypatch):
    from applypilot.materials import posting_hash
    insert(db)
    r.initialize(db)
    seen=[]
    def fake_run(min_score,n,conn,**kwargs):
        job=dict(conn.execute("SELECT * FROM jobs WHERE url=?",(URL,)).fetchone())
        seen.append(kwargs["job_filter"](job))
        return {"approved":0,"errors":0,"failed":0}
    monkeypatch.setattr(operations,"run_materials",fake_run)
    stage=operations.default_stages(db,{},b.settings({}))["material_jobs"]
    stage(1)
    job=dict(db.execute("SELECT * FROM jobs WHERE url=?",(URL,)).fetchone())
    r.decide(db,URL,"approve",expected_hash=posting_hash(job))
    stage(1)
    r.decide(db,URL,"dismiss")
    stage(1)
    assert seen==[False,True,False]


def test_manual_duplicate_survives_triage_and_blocks_second_application(db,monkeypatch):
    from applypilot import duplicates
    from applypilot.jobgetter_triage import triage
    from applypilot.materials import posting_hash
    original={**POST,"url":"https://example.invalid/job/1001","application_url":None}
    alias={**POST,"url":"https://example.invalid/job/2002","application_url":None}
    insert(db,original)
    insert(db,alias)
    def get(url):
        return dict(db.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone())
    original,alias=get(original["url"]),get(alias["url"])
    assert not ledger.find_conflict(db,original)
    with pytest.raises(ValueError):
        duplicates.mark(db,alias["url"],original["url"],"stale",posting_hash(original))
    duplicates.mark(db,alias["url"],original["url"],posting_hash(alias),posting_hash(original))
    triage(db,Policy())
    assert get(alias["url"])["jobgetter_state"]=="duplicate"
    assert duplicates.search(db,alias["url"],original["title"])[0]["url"]==original["url"]
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==2
    ledger.manual_applied(db,original)
    assert ledger.find_conflict(db,alias)
    with pytest.raises(ValueError):
        ledger.manual_applied(db,alias)
    duplicates.restore(db,alias["url"],original["url"])
    assert not duplicates.links(db)
    assert ledger.find_conflict(db,alias)  # reservation preserved identity history


def test_targeted_reassessment_preserves_previous_score(db):
    from applypilot.scoring import review_requests as requests
    from applypilot.materials import posting_hash
    insert(db)
    job=dict(db.execute("SELECT * FROM jobs WHERE url=?",(URL,)).fetchone())
    old=job["fit_score"]
    with pytest.raises(ValueError):
        requests.request(db,URL,"stale")
    requests.request(db,URL,posting_hash(job))
    assert requests.pending(db,1)[0]["url"]==URL
    assert db.execute("SELECT fit_score FROM jobs WHERE url=?",(URL,)).fetchone()[0]==old
    replacement={"score":9,"model":"fixture","keywords":"C#","reasoning":"Strong match."}
    assert requests.store(db,job,replacement,"2026-12-14T12:00:00Z")
    db.commit()
    assert not requests.pending(db,1)
    assert db.execute("SELECT fit_score FROM jobs WHERE url=?",(URL,)).fetchone()[0]==9
    assert db.execute("SELECT fit_score FROM jobgetter_score_history WHERE job_url=?",(URL,)).fetchone()[0]==old
    db.execute("UPDATE jobs SET full_description=? WHERE url=?",(DESC+" updated",URL))
    db.commit()
    assert not requests.store(db,job,replacement,"2026-12-14T12:01:00Z")
