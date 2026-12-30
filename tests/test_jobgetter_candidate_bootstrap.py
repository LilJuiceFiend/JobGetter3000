"""Offline Pass 8.6.4: bootstrap without an existing positive score."""
import json
import time

from applypilot import autonomy, investigation as inv, shadow, shadow_repair
from applypilot.discovery import dice_details, registry
from applypilot.operations_enrichment import enrich, route_reason
from applypilot.materials import posting_hash
from test_jobgetter_autonomy import db, insert, get, score, POLICY
from test_jobgetter_candidate_starvation import select, FRESH, OLD, CFG

DICE="https://www.dice.com/job-detail/12345678-1234-1234-1234-123456789abc"
DESC="Build and maintain C# APIs for enterprise customers. "*12


def test_unhinted_bootstrap_and_legacy_zero_are_distinct(db,tmp_path):
    a=insert(db,title="Specialist IV",full_description="Maintain internal business services.",
             salary=None,posted_at=None,discovered_at=FRESH)
    b=insert(db,url="https://example.invalid/zero",title="Specialist IV",
             fit_score=0,posted_at=FRESH,salary=None)
    c=insert(db,url="https://example.invalid/frontend",title="Frontend Engineer",
             salary=None,posted_at=FRESH)
    assert not inv.relevant(a,CFG,POLICY)[0]
    assert inv.relevant(c,CFG,POLICY)[0]
    actual,d=select(db,"scoring",2)
    assert [j["url"] for j in actual]==[c["url"],a["url"]]
    assert d["bootstrap_selected"]==2
    assert d["excluded"]["historical_score_without_high_fit_hint"]==1
    assert d["score_distribution"]=={"unscored":2,"legacy_rounded_below_threshold_hint":1}
    assert d["provenance_distribution"]=={"unscored":2,"missing_or_stale":1}
    assert get(db,b["url"])["fit_score"]==0
    r=shadow.run(db,CFG,cohort="promising",evidence_class="synthetic",
                 material_root=tmp_path,answer_root=tmp_path)
    assert r["screen_eligible"]==0 and r["recorded"]==2
    assert shadow.report(db)["selection"]["bootstrap_selected"]==2


def test_score_distribution_uses_raw_not_rounded(db):
    j=score(db,insert(db,posted_at=FRESH))
    from test_jobgetter_autonomy import Router
    score(db,insert(db,url="https://example.invalid/near",posted_at=FRESH),Router(9,10,10))
    insert(db,url="https://example.invalid/legacy",fit_score=10,posted_at=FRESH)
    _,d=select(db,"scoring")
    assert sum(d["score_distribution"].values())==3
    assert d["score_distribution"]["raw_at_or_above_threshold"]>=1
    assert d["score_distribution"]["legacy_rounded_at_or_above_threshold_hint"]==1
    assert get(db,j["url"])["fit_provenance"]==j["fit_provenance"]
    assert inv.score_band({"fit_basis_points":949,"fit_score":10},950)=="raw_below_threshold"
    assert inv.score_band({"fit_basis_points":950,"fit_score":10},950)=="raw_at_or_above_threshold"


def test_redacted_samples_bounded_and_no_description_leak(db):
    for i in range(7):
        insert(db,url=f"https://private.invalid/{i}?secret=PASSWORD",title="Private Person Specialist",
               company="Secret Employer",full_description="private@secret.invalid",fit_score=3,salary=None)
    _,d=select(db,"scoring")
    reason="historical_score_without_high_fit_hint"
    assert d["excluded"][reason]==7 and len(d["exclusion_samples"][reason])==3
    encoded=json.dumps(d)
    for secret in ("PASSWORD","private.invalid","Secret Employer","Private Person","private@secret.invalid"):
        assert secret not in encoded
    assert all(len(x["posting_ref"])==16 for x in d["exclusion_samples"][reason])


def test_dice_recovery_only_selected_and_no_repeat_failure(db,monkeypatch):
    registry.initialize(db)
    a=insert(db,url=DICE,site="dice",title="Specialist IV",
             full_description=None,description="Excerpt only",salary=None,posted_at=FRESH)
    other=insert(db,url=DICE[:-1]+"d",site="dice",title="Specialist V",
                 full_description=None,salary=None,posted_at=FRESH)
    dice_details.request(db,other["url"],posting_hash(other))
    calls=[]
    monkeypatch.setattr(dice_details,"fetch",lambda guid:calls.append(guid) or DESC)
    assert route_reason(db,a,{}) is None
    assert route_reason(db,a,{"jobgetter":{"dice":False}})=="provider_disabled"
    chosen,d=select(db,"enrichment")
    assert {j["url"] for j in chosen}=={a["url"],other["url"]}
    r=enrich(db,1,sleep=lambda _:None,job_urls={a["url"]},cfg={})
    assert r["attempted"]==r["enriched"]==r["dice_attempted"]==r["dice_enriched"]==1
    assert calls==[dice_details.guid_for(a)]
    assert not get(db,other["url"])["full_description"]
    assert get(db,a["url"])["full_description"]==DESC.strip()
    assert a["url"] in {j["url"] for j in select(db,"scoring")[0]}
    gate=autonomy.evaluate(db,get(db,a["url"]),autonomy.DEFAULTS,POLICY,autonomy.current_context(db))
    assert not gate["eligible"] and not gate["submission_authorized"]
    def fail(_):
        raise dice_details.DetailError(restricted=True)
    monkeypatch.setattr(dice_details,"fetch",fail)
    assert enrich(db,1,sleep=lambda _:None,job_urls={other["url"]},cfg={})["errors"]==1
    assert route_reason(db,other,{})=="provider_paused"
    db.execute("UPDATE discovery_provider_pause SET until=? WHERE provider='dice'",(time.time()-1,))
    db.commit()
    assert route_reason(db,other,{})=="dice_detail_requires_explicit_retry"
    assert enrich(db,1,sleep=lambda _:None,job_urls={other["url"]},cfg={})["attempted"]==0


def test_conflicting_ats_routes_and_non_exact_dice_stay_manual(db):
    gh="https://job-boards.greenhouse.io/test/jobs/"
    a=insert(db,url=gh+"1",application_url=gh+"2",full_description=None,salary=None)
    b=insert(db,url=DICE.replace("www.dice.com","dice.com.example.invalid"),site="dice",
             full_description=None,salary=None)
    assert route_reason(db,a,{})=="conflicting_direct_route"
    assert route_reason(db,b,{})=="unsupported_or_conflicting_direct_route"
    assert not select(db,"enrichment")[0]


def test_screenshot_scale_bootstrap_without_fabricating_local_results(db):
    # Synthetic distribution only: the screenshot cannot tell us whether
    # each excluded real record was unscored or previously scored below 9.
    # Model both possibilities: 4913 no-hint rows, 395 recently discovered.
    rows=[]
    for i in range(5072):
        low=i<4800
        missing=4913<=i<4947
        title="Specialist IV" if i<4913 else "Software Engineer"
        rows.append((f"https://example.invalid/fixture/{i}",title,"fixture",
                     FRESH if 4677<=i else OLD, 4 if low else None,
                     None if missing else "Maintain internal services."))
    db.executemany("INSERT INTO jobs(url,title,site,discovered_at,fit_score,full_description) VALUES(?,?,?,?,?,?)",rows)
    db.commit()
    chosen,d=select(db,"scoring",25)
    assert d["distinct_identities"]==5072 and d["recently_discovered"]==395
    assert d["high_fit_hint"]==0
    assert d["score_distribution"]["legacy_rounded_below_threshold_hint"]==4800
    assert len(chosen)==25 and d["bootstrap_selected"]==25
    assert all(inv.unscored(j) for j in chosen)
    _,e=select(db,"enrichment",25)
    assert e["excluded"]["unsupported_or_conflicting_direct_route"]==34
    assert d["excluded"]["description_required_for_scoring"]==34
    assert not db.execute("SELECT 1 FROM jobgetter_application_attempts").fetchone()


def test_bootstrap_respects_historical_and_duplicate_protections(db):
    from applypilot import operations_review
    a=insert(db,url="https://example.invalid/job/1",company="Fixture",title="Specialist",
             posted_at=FRESH,salary="$120000/year")
    insert(db,url="https://example.invalid/job/2",company="FIXTURE",title="SPECIALIST",
           posted_at=FRESH,salary="$120000/year",location="US remote")
    rejected=insert(db,url="https://example.invalid/job/3",title="Specialist III",
                    posted_at=FRESH,salary=None)
    operations_review.decide(db,rejected["url"],"dismiss",expected_hash=posting_hash(rejected))
    insert(db,url="https://example.invalid/job/4",title="Specialist IV",archived_at=FRESH,posted_at=FRESH)
    insert(db,url="https://example.invalid/job/5",title="Specialist V",salary="$50000/year",posted_at=FRESH)
    insert(db,url="https://example.invalid/job/6",title="Specialist VI",applied_at=FRESH,posted_at=FRESH)
    rows,d=select(db,"scoring")
    assert len(rows)==1
    assert rows[0]["url"] in (a["url"],"https://example.invalid/job/2")
    assert d["excluded"]["automatic_duplicate"]==1
    assert d["excluded"]["dismissed_or_deferred"]==1
    assert d["excluded"]["archived"]==1
    assert d["excluded"]["application_protected"]==1
    assert sum(d["active_score_distribution"].values())==d["active"]
    assert all(sum(v.values())==d["excluded"][k] for k,v in d["excluded_score_distribution"].items())
