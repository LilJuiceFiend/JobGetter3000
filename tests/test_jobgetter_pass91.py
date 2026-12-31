"""Pass 9.1 regressions: synthetic jobs, fake clocks, no outbound requests."""
from applypilot import autonomy, diagnostics, operations_review, purpose
from applypilot.discovery import registry, scheduler, quality
from applypilot.materials import posting_hash
from test_jobgetter_autonomy import db, insert, score, Router, POLICY, RESUME, assess


def test_search_cooldown_upgrade_and_failed_sources_untouched(db):
    registry.initialize(db)
    for source in ("dice", "indeed", "remoteok"):
        registry.register(db, source, "default", source, "fixture", registry.CATALOG[source][0])
        assert registry.claim(db, source, "default", now=100)
        registry.finish(db, source, "default", "blocked" if source=="indeed" else "ok", now=101)
    db.execute("UPDATE discovery_sources SET next_due=86501 WHERE provider='dice'")
    db.commit()
    registry.shorten_success_cooldowns(db)
    assert {r[0]:r[1] for r in db.execute("SELECT provider,next_due FROM discovery_sources")} == {
        "dice":1901, "indeed":86501, "remoteok":86501}
    assert not registry.due(db,3,now=401,board_names=["dice","indeed","remoteok"])
    assert [r["provider"] for r in registry.due(db,3,now=1901,board_names=["dice","indeed","remoteok"])]==["dice"]
    registry.claim(db, "dice", "default", now=1901)
    registry.finish(db, "dice", "default", "ok", now=1902)
    assert not registry.due(db,1,now=3701,board_names=["dice"])
    assert registry.due(db,1,now=3702,board_names=["dice"])


def test_idle_schedule_diagnostics_are_redacted(db,monkeypatch):
    monkeypatch.setattr(registry,"seed",lambda *args:None)
    monkeypatch.setattr(scheduler,"available_boards",lambda cfg:{"dice"})
    registry.initialize(db)
    registry.register(db,"dice","default","Private token", "fixture","official_mcp")
    registry.claim(db,"dice","default",now=100)
    registry.finish(db,"dice","default","ok",now=101)
    monkeypatch.setattr(scheduler,"fetch_board",lambda *a: (_ for _ in ()).throw(AssertionError("No network")))
    result=scheduler.discover({"jobgetter":{"direct_feeds":False}},db,clock=lambda:401,sleep=lambda _:None)
    assert result["attempted"]==0
    assert result["no_work_reason"]=="sources_in_cooldown"
    assert result["source_schedule"]=={"enabled_sources":1,"due_sources":0,"provider_paused":0,"cooldown_sources":1,"next_due_seconds":1500}
    projected=diagnostics.stages({"discovery_runs":{**result,"state":"no_work"}})["discovery_runs"]
    assert projected["source_schedule"]==result["source_schedule"]
    assert projected["no_work_reason"]=="sources_in_cooldown" and "sources" not in projected


def test_target_config_keeps_all_queries_and_recognizes_aliases():
    cfg={"queries":[{"query":"Software Engineer","tier":1},{"query":"C# .NET Developer","tier":2}]}
    targeted=quality.targeted_queries(cfg)
    assert targeted["queries"]==list(reversed(cfg["queries"]))
    assert cfg["queries"][0]["query"]=="Software Engineer"
    s=quality.signals({"title":"Dotnet C Sharp Developer"},cfg,POLICY)
    assert {".net","c#"} <= set(s["title_hits"])


def test_professional_review_is_not_raw_or_submission_authority(db,monkeypatch,tmp_path):
    context={"local":autonomy.candidate_context(RESUME,None,None,"local")}
    monkeypatch.setattr(autonomy,"current_context",lambda conn:context)
    monkeypatch.setattr("applypilot.jobgetter_policy.load_policy",lambda:POLICY)
    j=score(db,insert(db,salary=None,location=None),Router(technical=8,transferable=8,seniority=8))
    assert j["fit_score"]<8
    assert purpose.review_candidate(j,8,POLICY,context)
    assert not purpose.review_candidate(j,8,POLICY,{})
    assert not assess(db,j)["eligible"]
    q=operations_review.queue(db,8,material_root=tmp_path,answer_root=tmp_path,cfg={})
    assert q["counts"]["professional_fit_review"]==1
    assert q["jobs"][0]["review_selection_version"]==purpose.REVIEW_SELECTION_VERSION
    result=purpose.choice(db,j["url"],posting_hash(j),"yes",8,POLICY)
    assert result["prepare_approved"] and not result["submission_authorized"]
    assert not assess(db,j)["eligible"]
    assert operations_review.approved(db,j)
    assert not j["applied_at"]


def test_fresh_dice_bootstrap_uses_existing_budget_and_no_old_repair(db,monkeypatch):
    from datetime import datetime, UTC
    from applypilot import operations_enrichment
    from applypilot.discovery import dice_details
    monkeypatch.setattr(operations_enrichment,"load_policy",lambda:POLICY)
    calls=[]
    monkeypatch.setattr(dice_details,"fetch",lambda guid: calls.append(guid) or ("Develop C# and .NET services. "*20))
    base="https://www.dice.com/job-detail/12345678-1234-1234-1234-123456789ab"
    for suffix, when in (("1",datetime.now(UTC).isoformat()),("2","2020-01-01T00:00:00+00:00")):
        insert(db,url=base+suffix,site="dice",title="C# Developer",full_description=None,discovered_at=when)
    cfg={"queries":[{"query":"C# developer"}]}
    result=operations_enrichment.enrich(db,1,cfg=cfg,sleep=lambda _:None)
    assert result["attempted"]==result["dice_enriched"]==1
    assert calls==["12345678-1234-1234-1234-123456789ab1"]
    assert operations_enrichment.enrich(db,1,cfg=cfg,sleep=lambda _:None)["attempted"]==0
    assert len(calls)==1


def test_partial_discovery_does_not_freeze_healthy_sources(db):
    from test_jobgetter_continuous import simulate
    calls,_,_,_=simulate(db,{"discovery_runs":{"actual":1,"attempted":3,"state":"partial"}},waits_to_stop=12)
    ticks=[now for now,stages,_ in calls if "discovery_runs" in stages]
    assert ticks[:2]==[100,400]
