"""Pass 9.2: local fixtures only, no provider calls or actual submissions."""
from datetime import date, timedelta

import pytest

from applypilot import adaptive_feedback, availability, duplicates, operations_review, preferences
from applypilot.apply import authority, ledger, workflow
from applypilot.materials import eligible_jobs, posting_hash
from applypilot.operations_budget import day
from applypilot.scoring import review_requests
from test_jobgetter_duplicate_matching import db, job


def link(db,a,b):
    duplicates.mark(db,a["url"],b["url"],posting_hash(a),posting_hash(b))


def test_join_existing_groups_transitively_and_undo_without_copying_records(db):
    a,b,c,d=[job(db,i,title=f"C# Developer {i}",salary=None) for i in range(1,5)]
    # Old table retained verbatim; its target is not necessarily a root.
    db.execute("INSERT INTO jobgetter_manual_duplicates VALUES(?,?,?)",(a["url"],b["url"],"2026-12-30"))
    db.execute("UPDATE jobs SET jobgetter_state='duplicate' WHERE url=?",(a["url"],))
    db.commit()
    link(db,c,d)
    operations_review.decide(db,b["url"],"dismiss",expected_hash=posting_hash(b))
    candidates={x["url"]:x for x in duplicates.search(db,c["url"],"developer")}
    assert candidates[a["url"]]["can_link"] and candidates[a["url"]]["group_size"]==2
    link(db,c,a)  # alias in one group to alias in another
    assert duplicates.group_urls(db,d["url"])=={j["url"] for j in (a,b,c,d)}
    assert all(duplicates.decision(db,j)==("dismiss",None) for j in (a,b,c,d))
    assert not list(eligible_jobs(db))
    assert db.execute("SELECT COUNT(*) FROM jobgetter_review_decisions").fetchone()[0]==1
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]==4
    duplicates.restore(db,c["url"],a["url"])
    assert duplicates.decision(db,d) is None
    assert duplicates.decision(db,b)==("dismiss",None)
    assert len(duplicates.group_urls(db,d["url"]))==2


def test_applied_beats_rejected_and_future_remote_variant_inherits(db):
    a=job(db,1,title="Backend C# Engineer",salary=None)
    b=job(db,2,location="Remote Texas")
    operations_review.decide(db,b["url"],"dismiss",expected_hash=posting_hash(b))
    ledger.manual_applied(db,a)
    link(db,a,b)  # application history on the source is valid
    future=job(db,3,location="Remote Idaho")
    assert duplicates.decision(db,future)==("applied",None)
    assert ledger.find_conflict(db,future)
    assert not list(eligible_jobs(db))
    assert db.execute("SELECT COUNT(*) FROM jobgetter_application_attempts").fetchone()[0]==1
    assert db.execute("SELECT COUNT(*) FROM jobs WHERE applied_at IS NOT NULL").fetchone()[0]==1
    matches=duplicates.search(db,future["url"],"developer")
    assert any("Already applied" in m["statuses"] for m in matches)
    with pytest.raises(ValueError):
        ledger.manual_applied(db,future)


def test_shared_feedback_description_and_defer(db):
    a=job(db,1,title="C# Developer I",full_description=None,salary=None)
    b=job(db,2,title="C# Developer II",salary=None)
    link(db,a,b)
    adaptive_feedback.save(db,b,"poor","Not my stack",posting_hash(b),["stack"],reject=False)
    assert preferences.load(db)[0][a["url"]]["note"]=="Not my stack"
    assert len(adaptive_feedback.snapshot(db)["examples"])==1
    assert duplicates.shared_description(db,a)["url"]==b["url"]
    assert workflow.job_for(db,a["url"])["full_description"] is None
    until=(date.fromisoformat(day())+timedelta(days=2)).isoformat()
    operations_review.decide(db,a["url"],"defer",until=until,expected_hash=posting_hash(a))
    assert duplicates.decision(db,b)==("defer",until)
    assert not list(eligible_jobs(db))
    with pytest.raises(ValueError):
        review_requests.request(db,b["url"],posting_hash(b))
    operations_review.decide(db,b["url"],"restore")
    assert duplicates.decision(db,a) is None
    assert [j["url"] for j in eligible_jobs(db)]==[b["url"]]


def test_approval_remains_bound_to_exact_posting(db):
    a=job(db,1,title="C# Developer I",salary=None)
    b=job(db,2,title="C# Developer II",salary=None)
    operations_review.decide(db,a["url"],"approve",expected_hash=posting_hash(a))
    link(db,a,b)
    assert duplicates.decision(db,b)==("approve",None)
    assert operations_review.approved(db,a)
    assert not operations_review.approved(db,b)
    assert [j["url"] for j in eligible_jobs(db)]==[a["url"]]
    operations_review.decide(db,b["url"],"dismiss",expected_hash=posting_hash(b))
    assert not operations_review.approved(db,a)
    assert not list(eligible_jobs(db))


def test_new_group_rejection_fences_existing_reservation(db):
    a=job(db,1,title="C# Developer I",salary=None)
    b=job(db,2,title="C# Developer II",salary=None)
    binding=authority.new_binding(authority.status(db)["generation"],a,"fixture")
    aid=ledger.reserve(db,a,"fixture","fixture",binding=binding)
    ledger.transition(db,aid,"submitting")
    operations_review.decide(db,b["url"],"dismiss",expected_hash=posting_hash(b))
    link(db,b,a)
    with pytest.raises(ValueError):
        authority.claim_post(db,aid,binding["token"],"fixture","fixture")
    assert db.execute("SELECT claimed_at FROM jobgetter_submission_authority").fetchone()[0] is None


def test_closure_and_restore_across_group(db):
    a=job(db,1)
    b=job(db,2,location="Remote Oregon")
    availability.set_closed(db,a["url"],posting_hash(a))
    assert availability.closed(db,b)
    assert not list(eligible_jobs(db))
    availability.set_closed(db,b["url"],posting_hash(b),restore=True)
    assert not availability.closed(db,a)
    assert len(list(eligible_jobs(db)))==1


def test_stale_link_is_atomic_and_undo_keeps_application_safety(db):
    a=job(db,1,title="C# Developer I",salary=None)
    b=job(db,2,title="C# Developer II",salary=None)
    with pytest.raises(ValueError):
        duplicates.mark(db,a["url"],b["url"],"old",posting_hash(b))
    assert not duplicates.links(db)
    link(db,a,b)
    ledger.manual_applied(db,b)
    duplicates.restore(db,a["url"],b["url"])
    assert not duplicates.links(db)
    assert ledger.find_conflict(db,a)
    assert duplicates.decision(db,a)==("applied",None)
    assert not list(eligible_jobs(db))


def test_linking_during_reserved_application_does_not_change_owned_keys(db):
    a=job(db,1,title="C# Developer I",salary=None)
    b=job(db,2,title="C# Developer II",salary=None)
    binding=authority.new_binding(authority.status(db)["generation"],a,"fixture")
    aid=ledger.reserve(db,a,"fixture","fixture",binding=binding)
    ledger.transition(db,aid,"submitting")
    link(db,b,a)
    with pytest.raises(ValueError,match="identity changed"):
        authority.claim_post(db,aid,binding["token"],"fixture","fixture")


def test_dice_tracking_does_not_offer_an_action_for_resolved_alias(db):
    from applypilot.discovery import dice_details
    from applypilot.discovery import registry
    registry.initialize(db)
    a=job(db,1,title="C# Developer I",salary=None)
    b=job(db,2,title="C# Developer II",salary=None,fit_score=6)
    dice_details.initialize(db)
    db.execute("""INSERT INTO jobgetter_dice_detail_requests
        (job_url,posting_sha256,guid,status,requested_at) VALUES(?,?,?,'queued',?)""",
        (b["url"],posting_hash(b),"fixture","2027-01-01"))
    db.commit()
    operations_review.decide(db,a["url"],"dismiss",expected_hash=posting_hash(a))
    link(db,b,a)
    item=next(x for x in dice_details.tracking(db,8,True,True,True) if x["url"]==b["url"])
    assert item["status"]=="Rejected"
    assert not item["can_retry"]
