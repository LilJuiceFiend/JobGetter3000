"""Scoring calibration regression; all provider traffic mocked."""
import json
import httpx
import pytest
from applypilot import autonomy, shadow_repair, operations_review
from applypilot.scoring import calibration as cal
from applypilot.jobgetter_router import Router, Quota, GOOGLE
from applypilot.materials import posting_hash
from test_jobgetter_autonomy import db, insert, get, score, POLICY, RESUME, Router as FixtureRouter
from test_jobgetter_candidate_starvation import FRESH, OLD, CFG


def legacy(db,limit=25):
    d={}
    jobs=shadow_repair.candidates(db,CFG,POLICY,autonomy.DEFAULTS,autonomy.current_context(db),
                                  stage="scoring",limit=limit,diagnostics=d,legacy_only=True)
    assert len(jobs)+sum(d["excluded"].values())==d["input"]
    return jobs,d


def test_bounded_legacy_reassessment_not_ranked_by_old_score(db):
    a=insert(db,url="https://example.invalid/a",title="C# developer",fit_score=0,posted_at=FRESH)
    b=insert(db,url="https://example.invalid/b",title="C# developer",fit_score=7,posted_at=FRESH)
    insert(db,url="https://example.invalid/old",fit_score=8,posted_at=OLD)
    insert(db,url="https://example.invalid/unscored",posted_at=FRESH)
    insert(db,url="https://example.invalid/other",title="Specialist",full_description="Generic work",fit_score=5,posted_at=FRESH)
    c=insert(db,url="https://example.invalid/dismissed",fit_score=5,posted_at=FRESH)
    operations_review.decide(db,c["url"],"dismiss",expected_hash=posting_hash(c))
    jobs,d=legacy(db)
    assert {j["url"] for j in jobs}=={a["url"],b["url"]}
    assert d["excluded"]["legacy_not_recent"]==1 and d["excluded"]["not_stale_assessment"]==1
    assert d["excluded"]["legacy_no_technical_hint"]==1
    assert [j["url"] for j in legacy(db,1)[0]]==[a["url"]]
    assert get(db,a["url"])["fit_score"]==0
    for i in range(30):
        insert(db,url=f"https://example.invalid/extra/{i}",fit_score=3,posted_at=FRESH)
    assert len(legacy(db,100)[0])==25


def test_historical_protection_and_history(db):
    j=insert(db,fit_score=2,score_reasoning="Old score",posted_at=FRESH)
    assert cal.reassessment_still_safe(db,j)
    scored=score(db,j)
    row=db.execute("SELECT fit_score,score_reasoning FROM jobgetter_score_history WHERE job_url=?",(j["url"],)).fetchone()
    assert tuple(row)==(2,"Old score")
    assert not cal.reassessment_still_safe(db,j)
    assert scored["fit_provenance"]
    assert cal.reassessment_still_safe(db,scored)
    operations_review.decide(db,scored["url"],"dismiss",expected_hash=posting_hash(scored))
    assert not cal.reassessment_still_safe(db,scored)


def test_distribution_reports_ceiling_and_precise_not_rounded(db):
    score(db,insert(db,salary=None),FixtureRouter())
    insert(db,url="https://example.invalid/legacy",fit_score=2)
    insert(db,url="https://example.invalid/unscored")
    ctx={"local":autonomy.candidate_context(RESUME,None,None,"local")}
    d=cal.distribution(db,POLICY,autonomy.DEFAULTS,ctx)
    assert d["raw_histogram"]=={"940":1}
    assert d["counts"]["pay_location_ceiling_below_threshold"]==1
    assert d["component_histograms"]["salary"]=={"6":1}
    assert d["total_deduction_basis_points"]["salary"]==60
    assert d["legacy_rounded_histogram"]=={"2":1}
    assert "example.invalid" not in json.dumps(d)
    assert d["examples"][0]["ceiling"]==940


def test_paired_controls_exact_same_candidate_and_no_fallback(tmp_path,monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY","fixture")
    monkeypatch.setenv("JOBGETTER_LOCAL_URL","http://127.0.0.1:11434/v1")
    seen=[]
    def respond(req):
        data=json.loads(req.content)
        payload=json.loads(data["messages"][1]["content"].removeprefix("/no_think\n"))
        seen.append((req.url.host,payload))
        n=10 if "COBOL" not in payload["postings"][0]["title"] else 1
        text=json.dumps([{"id":0,"technical":n,"transferable":n,"seniority":n,"keywords":[],"gaps":[],"reasoning":"Fixture response."}])
        return httpx.Response(200,json={"choices":[{"message":{"content":text},"finish_reason":"stop"}]})
    router=Router(Quota(tmp_path/"quota.db"),transport=httpx.MockTransport(respond))
    try:
        result=cal.evaluate_pairs(router,cal.controls(),POLICY,950)
    finally: router.close()
    assert result["actual"]==4 and result["paired_completed"]==2
    assert result["cloud_requests"]==2==result["local_requests"]
    assert seen[0][1]==seen[1][1] and seen[2][1]==seen[3][1]
    assert all(all(x["control_met"].values()) for x in result["pairs"])
    assert "Synthetic candidate:" not in json.dumps(result)
    assert not any("reasoning" in str(x) for x in result["pairs"])


def test_cloud_quota_does_not_substitute_local(tmp_path,monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY","fixture")
    monkeypatch.setenv("JOBGETTER_LOCAL_URL","http://127.0.0.1:11434/v1")
    calls=[]
    def respond(req):
        calls.append(req.url.host)
        return httpx.Response(429)
    router=Router(Quota(tmp_path/"quota.db",daily_requests=1),transport=httpx.MockTransport(respond))
    try:
        result=cal.evaluate_pairs(router,cal.controls(),POLICY,950)
    finally: router.close()
    assert calls.count("generativelanguage.googleapis.com")==1
    assert calls.count("127.0.0.1")==2
    assert result["paired_completed"]==0 and result["errors"]==4


def test_calibration_opt_in_and_api():
    with pytest.raises(ValueError): cal.run(confirmed=False)
    from fastapi.testclient import TestClient
    from test_jobgetter_gui import ORIGIN, PORT, TOKEN, HEADERS, FakeController
    from applypilot.jobgetter_gui import create_app
    class Controller(FakeController):
        def start(self,kind,work): self.actions.append(kind)
    ctl=Controller()
    client=TestClient(create_app(TOKEN,PORT,ctl),base_url=ORIGIN)
    for endpoint,limit in (("scoring-calibration",5),("legacy-reassessment",25)):
        assert client.post("/api/"+endpoint,json={"limit":limit,"confirmed":True}).status_code==401
        assert client.post("/api/"+endpoint,headers=HEADERS,json={"limit":limit,"confirmed":False}).status_code==400
        assert client.post("/api/"+endpoint,headers=HEADERS,json={"limit":limit,"confirmed":True,"submit":True}).status_code==400
        assert client.post("/api/"+endpoint,headers=HEADERS,json={"limit":limit,"confirmed":True}).status_code==200
    assert ctl.actions==["scoring_calibration","shadow_repair"]


def test_calibration_operation_preserves_inventory_and_reserves_two_units_per_pair(db,tmp_path,monkeypatch):
    from applypilot import config,database,operations,jobgetter_router
    from applypilot.apply import workflow
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    monkeypatch.setenv("GEMINI_API_KEY","fixture")
    monkeypatch.setenv("JOBGETTER_LOCAL_URL","http://127.0.0.1:11434/v1")
    monkeypatch.setattr(database,"init_db",lambda:db)
    monkeypatch.setattr(operations,"operation_root",lambda:tmp_path/"operations")
    monkeypatch.setattr(jobgetter_router,"approved_summary",lambda:"Approved synthetic candidate summary")
    resume=tmp_path/"resume.txt";resume.write_text("PRIVATE RESUME")
    monkeypatch.setattr(config,"RESUME_PATH",resume)
    j=insert(db,fit_score=2,posted_at=FRESH)
    calls=[]
    def respond(req):
        assert "PRIVATE RESUME" not in req.content.decode()
        calls.append(req.url.host)
        return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps([{
            "id":0,"technical":8,"transferable":8,"seniority":8,"keywords":[],"gaps":[],"reasoning":"Fixture."}])}}]})
    monkeypatch.setattr(jobgetter_router,"make_router",lambda:Router(Quota(tmp_path/"quota.db"),transport=httpx.MockTransport(respond)))
    report=cal.run({"jobgetter":{"operations":{"scoring_jobs":8}}},limit=4,confirmed=True,notify=lambda _:None)
    stage=report["stages"]["scoring_jobs"]
    assert stage["actual"]==8 and stage["paired_completed"]==4
    assert len(calls)==8 and stage["pairs"][-1]["kind"]=="stored_posting"
    assert get(db,j["url"])==j
    assert not db.execute("SELECT 1 FROM jobgetter_application_attempts").fetchone()
    assert cal.latest_report(db)["stages"]["scoring_jobs"]["paired_completed"]==4
    assert "Approved synthetic candidate summary" not in json.dumps(report)
