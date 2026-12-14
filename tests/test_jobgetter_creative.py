"""Synthetic tests only: no employer or model network requests."""
import json
from pathlib import Path
import pytest
from applypilot import availability,career,operations_review,materials
from applypilot.database import init_db,close_connection
from applypilot.materials_claims import load_approval
from applypilot.creative_materials import validate_plan,validate_review,generate
from applypilot.jobgetter_policy import Policy
from applypilot.jobgetter_triage import triage
from test_jobgetter_pass3 import approved,make_pdf,TEXT
from test_jobgetter_pass4 import POST,insert


@pytest.fixture
def db(tmp_path,monkeypatch):
    from applypilot import jobgetter_policy
    monkeypatch.setattr(jobgetter_policy,"load_policy",lambda:Policy())
    path=tmp_path/"jobs.db"
    conn=init_db(path)
    yield conn
    close_connection(path)


def get_job(db,url):
    return dict(db.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone())


def plan(ref=None):
    return {"rewrites":[{"id":"line-7","text":"Provided support to 40 users."}],
            "profile":[{"text":"Hands-on practice with Docker in personal projects.","refs":[ref]}] if ref else [],
            "cover":[{"text":"I would welcome the opportunity to discuss this developer role.","refs":[]},
                     {"text":"I developed C# APIs for billing.","refs":["line-8"]}]}


class FixtureRouter:
    def __init__(self,draft,approved=True):
        self.draft=draft
        self.approved=approved
        self.calls=[]
    def complete(self,task,local,cloud,validate,max_tokens):
        assert cloud is None and task=="review"
        self.calls.append(local)
        raw=self.draft if len(self.calls)==1 else {"approved":self.approved,"issues":[] if self.approved else ["unsupported claim"]}
        return validate(json.dumps(raw)),"fixture-local"


def test_invalid_numbers_ids_and_audit():
    good=plan()
    assert validate_plan(good,TEXT,[])==good
    altered=plan()
    altered["rewrites"][0]["text"]="Supported 400 users."
    with pytest.raises(ValueError):
        validate_plan(altered,TEXT,[])
    altered=plan()
    altered["rewrites"][0]["id"]="line-6"
    with pytest.raises(ValueError):
        validate_plan(altered,TEXT,[])
    altered=plan()
    altered["cover"][1]["refs"]=["unknown"]
    with pytest.raises(ValueError):
        validate_plan(altered,TEXT,[])
    altered=plan()
    altered["cover"][1]["text"]="I developed 100 C# APIs."
    with pytest.raises(ValueError):
        validate_plan(altered,TEXT,[])
    with pytest.raises(ValueError):
        validate_review('{"approved":false,"issues":["unsupported claim"]}')


def test_creative_bundle_and_retired_fact(db,approved):
    root=approved[0]
    insert(db)
    job=get_job(db,POST["url"])
    saved=career.save(db,{"statement":"Practiced Docker in personal projects.","context":"Personal study",
        "evidence":"Private note","category":"skill","kind":"learning"},approve=True)
    # Ensure lexical retrieval sees the supplemental fact.
    db.execute("UPDATE jobs SET full_description=full_description||' Docker personal projects' WHERE url=?",(job["url"],))
    db.commit()
    job=get_job(db,job["url"])
    router=FixtureRouter(plan(saved["id"]+"@1"))
    source=load_approval(root)
    bid,manifest=generate(root,job,source,career.approved_snapshot(db),make_pdf,router)
    assert len(router.calls)==2 and manifest["mode"]=="creative"
    assert "Private note" not in json.dumps(router.calls)
    assert "personal projects" in json.dumps(router.calls)
    bundle=materials.verify_bundle(root,job,bid,source)
    resume=bundle["paths"]["resume.txt"].read_text()
    assert "2020-2025" in resume and "Provided support to 40 users." in resume
    assert "Hands-on practice with Docker in personal projects." in resume
    assert "ADDITIONAL RELEVANT QUALIFICATIONS" in resume
    materials.initialize(db)
    db.execute("INSERT INTO jobgetter_materials VALUES(?,?,?,?,?,?)",
        (job["url"],bid,source[0],materials.posting_hash(job),manifest["mode"],"2026-12-14"))
    db.commit()
    assert materials.latest_valid(db,root,job)["bundle_id"]==bid
    career.save(db,None,saved["id"],1,retire=True)
    with pytest.raises(ValueError,match="Career evidence changed"):
        materials.latest_valid(db,root,job)
    assert bundle["paths"]["resume.pdf"].is_file()


def test_audit_failure_does_not_publish_creative_bundle(db,approved):
    insert(db)
    job=get_job(db,POST["url"])
    root=approved[0]
    with pytest.raises(ValueError,match="factual audit"):
        generate(root,job,load_approval(root),career.approved_snapshot(db),make_pdf,FixtureRouter(plan(),False))
    assert not (root/"bundles").exists()


def test_closed_is_not_rejection_and_can_reopen(db,approved):
    from applypilot import preferences
    insert(db)
    job=get_job(db,POST["url"])
    digest=materials.posting_hash(job)
    operations_review.initialize(db)
    operations_review.decide(db,job["url"],"approve",expected_hash=digest)
    preferences.record(db,job,"excellent","Would like similar jobs",digest)
    availability.set_closed(db,job["url"],digest)
    triage(db,Policy())
    current=get_job(db,job["url"])
    assert current["fit_score"]==job["fit_score"]
    assert current["jobgetter_state"]=="closed"
    assert operations_review.approved(db,current)
    assert not list(materials.eligible_jobs(db,1))
    report=operations_review.queue(db,1,60,approved[0])
    assert report["closed_postings"][0]["fit_score"]==job["fit_score"]
    assert report["preference_count"]==1 and report["shown"]==0
    availability.set_closed(db,job["url"],digest,restore=True)
    triage(db,Policy())
    assert not availability.closed(db,get_job(db,job["url"]))
    assert operations_review.queue(db,1,60,approved[0])["shown"]==1
