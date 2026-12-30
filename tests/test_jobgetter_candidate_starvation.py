"""Synthetic starvation regressions; no employer or model traffic."""
from datetime import UTC, datetime, timedelta
import time

import pytest

from applypilot import autonomy, shadow, shadow_repair
from applypilot.apply import workflow
from applypilot.scoring import retry
from test_jobgetter_autonomy import db, insert, get, score, POLICY, RESUME
from test_jobgetter_shadow import local_context

FRESH=datetime.now(UTC).isoformat()
OLD=(datetime.now(UTC)-timedelta(days=15)).isoformat()
CFG={"queries":[{"query":"software engineer"}]}


def select(db,stage,limit=25,cfg=CFG):
    diagnostic={}
    rows=shadow_repair.candidates(db,cfg,POLICY,autonomy.DEFAULTS,autonomy.current_context(db),
                                  stage=stage,limit=limit,diagnostics=diagnostic)
    assert diagnostic["input"]==sum(diagnostic["excluded"].values())+diagnostic["selected"]
    return rows,diagnostic


def test_unknown_publication_and_application_holds_do_not_starve_scoring(db,tmp_path):
    a=insert(db,title="Software engineer",location="Remote",salary=None,posted_at=None,discovered_at=FRESH,fit_score=9)
    b=insert(db,url="https://example.invalid/b",title="Software developer",location=None,salary=None,
             posted_at=None,discovered_at=FRESH,fit_score=None)
    # Under 8.6.2 both had unresolved application gates; generic role terms
    # also stripped out all technical search tokens for b.
    rows,d=select(db,"scoring")
    assert {r["url"] for r in rows}=={a["url"],b["url"]}
    assert d["publication_unknown"]==2 and d["recently_discovered"]==2
    assert d["selected_freshness"]=={"discovered_within_7d_publication_unknown":2}
    for j in rows:
        result=autonomy.evaluate(db,j,autonomy.DEFAULTS,POLICY,autonomy.current_context(db))
        assert not result["eligible"] and not result["priority_under_24h"]
    r=shadow.run(db,CFG,cohort="promising",evidence_class="synthetic",material_root=tmp_path,answer_root=tmp_path)
    report=shadow.report(db,r["run_id"])
    assert r["recorded"]==2 and r["screen_eligible"]==0 and r["fresh_under_24h"]==0
    assert all(c["investigation_freshness"]=="discovered_within_7d_publication_unknown" for c in report["cases"])
    assert report["selection"]["selected"]==2
    assert r["release_authorized"] is False


def test_retry_filter_and_route_filter_precede_cap(db):
    blocked=insert(db,title="Software engineer",fit_score=10,posted_at=FRESH,salary=None)
    due=insert(db,url="https://example.invalid/due",title="Software developer",fit_score=9,posted_at=FRESH,salary=None)
    retry.initialize(db)
    retry.defer(db,blocked,now=time.time())
    db.commit()
    rows,d=select(db,"scoring",1)
    assert [r["url"] for r in rows]==[due["url"]]
    assert d["excluded"]["scoring_retry_deferred"]==1
    insert(db,url="https://example.invalid/unsupported",title="Software developer",posted_at=FRESH,full_description=None,salary=None)
    gh=insert(db,url="https://job-boards.greenhouse.io/fixture/jobs/12345",title="Software developer",
              posted_at=FRESH,full_description=None,salary=None)
    rows,d=select(db,"enrichment",1)
    assert [r["url"] for r in rows]==[gh["url"]]
    assert d["excluded"]["unsupported_or_conflicting_direct_route"]==1
    rows,d=select(db,"enrichment",1,{"jobgetter":{"direct_feeds":False},"queries":CFG["queries"]})
    assert not rows and d["excluded"]["provider_disabled"]==1


def test_active_older_fallback_is_never_counted_as_new_publication(db,tmp_path):
    j=insert(db,title="Software engineer",posted_at=OLD,discovered_at=FRESH,fit_score=9,salary=None)
    rows,d=select(db,"scoring",1)
    assert [r["url"] for r in rows]==[j["url"]]
    assert d["older_active_fallback_used"] and d["selected_freshness"]=={"published_older":1}
    r=shadow.run(db,CFG,cohort="promising",evidence_class="synthetic",material_root=tmp_path,answer_root=tmp_path)
    assert r["recorded"]==1 and r["fresh_under_24h"]==0
    assert shadow.report(db)["selection"]["older_active_fallback_used"]
    db.execute("UPDATE jobs SET archived_at=? WHERE url=?",(FRESH,j["url"]))
    db.commit()
    rows,d=select(db,"scoring")
    assert not rows and d["excluded"]["archived"]==1


def test_prior_provenance_and_known_below_floor_protected(db):
    current=score(db,insert(db,posted_at=FRESH))
    insert(db,url="https://example.invalid/pay",title="Software developer",posted_at=FRESH,fit_score=10,
           salary="$100000-$140000/year")
    rows,d=select(db,"scoring")
    assert not rows
    assert d["excluded"]["assessment_already_current"]==1
    assert d["excluded"]["known_compensation_below_floor"]==1
    assert get(db,current["url"])["fit_provenance"]==current["fit_provenance"]


def test_large_synthetic_inventory_reconciles_reported_scale(db,tmp_path):
    # Reproduce the *scale and failure shape*, not the user's unknown data.
    # 5070 archived identities, 46 archived tracking variants, and two
    # recently discovered promising identities with missing evidence.
    rows=[(f"https://example.invalid/job/{i}","Software developer","fixture",OLD,OLD,FRESH,9)
          for i in range(5070)]
    rows.extend((f"https://example.invalid/job/{i}?utm_source=mirror","Software developer","fixture",OLD,OLD,FRESH,9)
                for i in range(46))
    db.executemany("INSERT INTO jobs(url,title,site,posted_at,discovered_at,archived_at,fit_score) VALUES(?,?,?,?,?,?,?)",rows)
    db.commit()
    insert(db,url="https://example.invalid/new-a",title="Software developer",location="Remote",posted_at=None,
           discovered_at=FRESH,salary=None,fit_score=9)
    insert(db,url="https://example.invalid/new-b",title="Software engineer",location="Remote",posted_at=None,
           discovered_at=FRESH,salary=None,full_description=None)
    repair,d=select(db,"scoring")
    assert d["input"]==5118 and d["distinct_identities"]==5072
    assert len(repair)==1
    result=shadow.run(db,CFG,cohort="promising",evidence_class="synthetic",material_root=tmp_path,answer_root=tmp_path)
    r=shadow.report(db,result["run_id"])
    assert r["run"]["inventory_count"]==5118 and r["run"]["distinct_count"]==5072
    funnel=r["selection"]
    assert funnel["input"]==5072 and funnel["excluded"]["archived"]==5070 and funnel["selected"]==2
    assert result["recorded"]==2 and result["screen_eligible"]==0
    assert result["qualification_reviewed"]==0
    assert not db.execute("SELECT 1 FROM jobgetter_application_attempts").fetchone()


def test_no_work_is_explicit_and_persisted(db,tmp_path,monkeypatch):
    from applypilot import config,database,operations
    monkeypatch.setattr(database,"init_db",lambda:db)
    monkeypatch.setattr(operations,"operation_root",lambda:tmp_path/"operations")
    resume=tmp_path/"resume.txt"
    resume.write_text(RESUME)
    monkeypatch.setattr(config,"RESUME_PATH",resume)
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    insert(db,title="Software engineer",fit_score=9,archived_at=FRESH,posted_at=OLD)
    r=shadow_repair.run({},limit=1,notify=lambda _:None)
    assert r["status"]=="no_work"
    for stage in r["stages"].values():
        assert stage["state"]=="no_work" and stage["actual"]==0
        assert stage["no_work_reason"]=="no_candidates_after_exclusions"
        assert stage["selection"]["excluded"]["archived"]==1
    assert shadow_repair.latest_report(db)["status"]=="no_work"
    s=shadow.run(db,{},cohort="promising",evidence_class="synthetic",material_root=tmp_path,answer_root=tmp_path)
    assert s["status"]=="no_work" and shadow.report(db)["selection"]["no_work_reason"]=="no_candidates_after_exclusions"


def test_provider_pause_and_enrichment_backoff_are_diagnostic(db):
    from applypilot.discovery.registry import initialize
    from applypilot.materials import posting_hash
    initialize(db)
    a=insert(db,url="https://job-boards.greenhouse.io/fixture/jobs/12345",title="Software developer",
             posted_at=FRESH,full_description=None,salary=None)
    b=insert(db,url="https://jobs.lever.co/fixture/11111111-1111-4111-8111-111111111111",title="Software developer",
             posted_at=FRESH,full_description=None,salary=None)
    db.execute("INSERT INTO discovery_provider_pause VALUES (?,?)",("greenhouse",time.time()+3600))
    db.execute("""CREATE TABLE IF NOT EXISTS jobgetter_enrichment_retry (
        job_url TEXT PRIMARY KEY, posting_sha256 TEXT NOT NULL, failures INTEGER NOT NULL,
        next_due REAL NOT NULL, reason TEXT NOT NULL)""")
    db.execute("INSERT INTO jobgetter_enrichment_retry VALUES (?,?,?,?,?)",(b["url"],posting_hash(b),1,time.time()+3600,"fixture"))
    db.commit()
    rows,d=select(db,"enrichment",1)
    assert not rows and d["excluded"]["provider_paused"]==1 and d["excluded"]["enrichment_retry_deferred"]==1
    assert d["no_work_reason"]=="no_candidates_after_exclusions"


def test_reassessment_runs_without_mutating_application_gates(db,tmp_path,monkeypatch):
    from applypilot import config,database,operations
    from applypilot.scoring import scorer
    monkeypatch.setattr(database,"init_db",lambda:db)
    monkeypatch.setattr(operations,"operation_root",lambda:tmp_path/"operations")
    resume=tmp_path/"resume.txt";resume.write_text(RESUME)
    monkeypatch.setattr(config,"RESUME_PATH",resume)
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    j=insert(db,title="Software developer",location="Remote",salary=None,fit_score=9,posted_at=None,discovered_at=FRESH)
    calls=[]
    def fake_batch(conn,resume_text,jobs,*args):
        calls.extend(x["url"] for x in jobs)
        for job in jobs:
            score(conn,job)
        return {"scored":len(jobs),"errors":0,"local_requests":1,"cloud_requests":0}
    monkeypatch.setattr(scorer,"_run_batched",fake_batch)
    monkeypatch.setattr(workflow,"inspect_or_submit",lambda *a,**k:pytest.fail("Reached application"))
    r=shadow_repair.run(CFG,limit=1,notify=lambda _:None)
    assert r["stages"]["scoring_jobs"]["scored"]==1 and calls==[j["url"]]
    updated=get(db)
    assert autonomy.valid_provenance(updated,POLICY,autonomy.current_context(db))
    gate=autonomy.evaluate(db,updated,autonomy.DEFAULTS,POLICY,autonomy.current_context(db))
    assert not gate["eligible"] and not gate["submission_authorized"]
    assert "Compensation undisclosed, ambiguous or unsupported" in gate["reasons"]
    assert not db.execute("SELECT 1 FROM jobgetter_application_attempts").fetchone()
