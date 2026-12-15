"""Synthetic manual application handoff tests, no browser or employer calls."""
import pytest
from applypilot import handoff,materials,operations_review as review
from applypilot.apply import approved_answers,ledger,workflow
from applypilot.database import init_db,close_connection
from applypilot.jobgetter_policy import Policy
from test_jobgetter_pass3 import approved,make_pdf
from test_jobgetter_pass4 import POST,insert,ANSWERS

@pytest.fixture
def db(tmp_path,monkeypatch):
    from applypilot import jobgetter_policy
    monkeypatch.setattr(jobgetter_policy,"load_policy",lambda:Policy())
    path=tmp_path/"handoff.db"
    conn=init_db(path)
    workflow.setup(conn)
    review.initialize(conn)
    insert(conn)
    yield conn
    close_connection(path)

def prepare(db,approved):
    root=approved[0]
    assert materials.run_materials(1,1,db,root,make_pdf)["approved"]==1
    job=workflow.job_for(db,POST["url"])
    bundle=materials.latest_valid(db,root,job)
    return root,job,bundle

def test_export_reuses_files_and_preserves_manual_edits(db,approved,tmp_path):
    root,job,bundle=prepare(db,approved)
    args=(db,root,job,bundle["bundle_id"],tmp_path/"answers",Policy())
    folder,refs,_=handoff.workspace(*args)
    assert folder.is_relative_to(root/"Applications")
    assert "Software Developer" in str(folder)
    assert (folder/"resume.pdf").read_bytes()==bundle["paths"]["resume.pdf"].read_bytes()
    assert (folder/"Job Description.txt").is_file()
    assert any(r["question"]=="Authorized to work in US" and not r["answer"] for r in refs)
    assert handoff.workspace(*args)[0]==folder
    (folder/"cover.txt").write_text("My own edit")
    with pytest.raises(ValueError,match="edited"):
        handoff.workspace(*args)
    assert (folder/"cover.txt").read_text()=="My own edit"

def test_approved_answers_and_salary_preferences_are_distinct(db,tmp_path):
    root=tmp_path/"answers"
    approved_answers.approve(root,ANSWERS)
    rows=handoff.reference(workflow.job_for(db,POST["url"]),root,Policy(salary_floor=100000,salary_target=120000))
    answers={r["question"]:r for r in rows}
    assert answers["Authorized to work in US"]["answer"]=="Yes"
    assert answers["Requires US sponsorship"]["answer"]=="No"
    assert answers["Target salary preference"]["answer"]=="$120,000 USD annually"
    assert "preference" in answers["Target salary preference"]["basis"]
    assert not answers["Why this position?"]["answer"]

def test_begin_requires_exact_document_approval_and_does_not_submit(db,approved,tmp_path,monkeypatch):
    root,job,bundle=prepare(db,approved)
    digest=materials.posting_hash(job)
    calls=[]
    monkeypatch.setattr(handoff,"open_folder",lambda p:calls.append(str(p)) or "opened")
    monkeypatch.setattr(handoff.webbrowser,"open",lambda url:calls.append(url) or True)
    args=(db,root,job,digest,bundle["bundle_id"],tmp_path/"answers",Policy())
    with pytest.raises(ValueError,match="Approve"):
        handoff.begin(*args)
    assert calls==[]
    review.decide(db,job["url"],"approve",expected_hash=digest)
    review.approve_documents(db,job["url"],digest,bundle["bundle_id"],material_root=root)
    result=handoff.begin(*args)
    assert result["status"]=="application_started"
    assert calls[-1]==job["url"]
    assert workflow.job_for(db,job["url"])["applied_at"] is None
    assert not ledger.find_conflict(db,job)
    assert handoff.current(db)[job["url"]]["state"]=="started"
    handoff.record(db,job,digest,"blocked","Employer form unavailable")
    assert handoff.current(db)[job["url"]]["state"]=="blocked"
    with pytest.raises(ValueError,match="actual application"):
        handoff.record(db,job,digest,"interview_requested")
    ledger.manual_applied(db,job)
    applied=workflow.job_for(db,job["url"])
    handoff.record(db,applied,digest,"interview_requested")
    assert handoff.current(db)[job["url"]]["state"]=="interview_requested"
    assert len(handoff.history(db))==3
    with pytest.raises(ValueError):
        handoff.begin(*args)
