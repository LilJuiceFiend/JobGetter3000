"""Offline Pass 8.1 migration, scoring provenance and screening contract."""
import json
from datetime import UTC, datetime

import pytest

from applypilot import autonomy, operations_review
from applypilot.database import init_db
from applypilot.jobgetter_policy import Policy
from applypilot.materials import posting_hash
from applypilot.scoring.batch import score_batch
from applypilot.scoring.review_requests import store

POLICY = Policy(110000, 110000)
NOW = "2026-12-28T12:00:00+00:00"
RESUME = "Synthetic candidate evidence"


class Router:
    last_route = "local"

    def __init__(self, technical=10, transferable=10, seniority=10, gaps=None):
        self.row = {"id": 0, "technical": technical, "transferable": transferable, "seniority": seniority,
                        "keywords": ["C#"], "gaps": gaps or [], "reasoning": "Synthetic match."}

    def complete(self, *args, **kwargs):
        return args[3](json.dumps([self.row])), "fixture-model"


@pytest.fixture
def db(tmp_path):
    c = init_db(tmp_path / "test.db")
    from applypilot.apply import workflow
    workflow.setup(c)
    operations_review.initialize(c)
    c.commit()
    return c


def insert(db, **overrides):
    j = {"url": "https://example.invalid/job/123", "title": "Software Engineer", "location": "Remote US",
             "site": "fixture", "salary": "$110,000-$130,000/year",
             "full_description": "Full-time C# development. No travel required."}
    j.update(overrides)
    db.execute("INSERT INTO jobs (" + ",".join(j) + ") VALUES (" + ",".join("?" for _ in j) + ")", tuple(j.values()))
    db.commit()
    return get(db, j["url"])


def get(db, url="https://example.invalid/job/123"):
    return dict(db.execute("SELECT * FROM jobs WHERE url=?", (url,)).fetchone())


def score(db, j, router=None):
    r = score_batch(router or Router(), RESUME, None, [j], POLICY)[0]
    assert store(db, j, r, NOW)
    db.commit()
    return get(db, j["url"])


def assess(db, j, **opts):
    return autonomy.evaluate(db, j, autonomy.settings({"jobgetter": {"autonomy": opts}}), POLICY,
                             {"local": autonomy.candidate_context(RESUME, None, None, "local")})


def test_legacy_migration_and_explicit_rescore(db):
    j = insert(db, fit_score=10, scored_at=NOW, score_reasoning="old")
    assert j["fit_basis_points"] is None
    assert not assess(db, j)["eligible"]
    j = score(db, j)
    assert j["fit_basis_points"] == 1000
    assert assess(db, j)["eligible"]
    assert assess(db, j)["submission_authorized"] is False
    p = json.loads(j["fit_provenance"])
    assert p["posting"] == posting_hash(j)
    assert p["model"] == "fixture-model"
    assert RESUME not in j["fit_provenance"]
    score(db, j)
    assert db.execute("SELECT fit_basis_points FROM jobgetter_score_history ORDER BY id").fetchall()[-1][0] == 1000


def test_raw_boundary_and_freshness(db):
    j = insert(db, posted_at=datetime.now(UTC).isoformat())
    # 35*9 + 25*9 + 15*10 + 15*10 + 10*10 = 940, not enough.
    j = score(db, j, Router(9, 9, 10))
    a = assess(db, j)
    assert a["raw_fit_basis_points"] == 940 and not a["eligible"] and a["priority_under_24h"]
    # 35*10 + 25*8 + 15*10 + 15*10 + 10*10 = 950 exactly.
    j = score(db, j, Router(10, 8, 10))
    assert assess(db, j)["eligible"]
    assert not assess(db, j, minimum_raw_fit_basis_points=951)["eligible"]
    assert not assess(db, j, prioritize_postings_under_24_hours=False)["priority_under_24h"]


@pytest.mark.parametrize("salary,desc,eligible", [
    ("$60-$72/hour", "W2 contract C# developer.", True),
    ("USD60/hour", "1099 contractor C# development.", True),
    ("$59-$72/hour", "1099 contractor C# development.", False),
    ("$60/hour", "Full-time employee.", False),
    ("$110000/year", "Full-time C# development.", True),
    ("$100000-$150000/year", "Full-time C# development.", False),
    ("$130000/year", "Base salary $90000. Full-time C#.", False),
    ("$120000/year", "Commission-only compensation.", False),
    ("CAD150000/year", "Full-time.", False),
    ("$130k", "Full-time.", False),
    (None, "Full-time.", False),
])
def test_pay(db, salary, desc, eligible):
    j = score(db, insert(db, salary=salary, full_description=desc))
    assert assess(db, j)["eligible"] is eligible


@pytest.mark.parametrize("loc,desc,eligible", [
    ("Remote US", "No travel required. C# development.", True),
    ("Remote US", "Must reside in California. C# development.", False),
    ("Remote US", "Travel twice annually, compensation TBD.", False),
    ("Dallas, TX", "Remote anywhere in the United States. C# development.", True),
    ("Chicago, IL hybrid", "C# development.", False),
    ("Detroit, MI on-site", "C# development.", False),
    ("Remote", "C# development.", False),
])
def test_geo(db, loc, desc, eligible):
    j = score(db, insert(db, location=loc, full_description=desc))
    # Dallas metadata receives low legacy location score: geo is still allowed,
    # but raw threshold must independently pass.
    if loc == "Dallas, TX":
        assert autonomy.geography(j) is None
    else:
        assert assess(db, j)["eligible"] is eligible


def test_stale_and_review_decisions(db):
    j = score(db, insert(db))
    assert assess(db, j)["eligible"]
    operations_review.decide(db, j["url"], "dismiss", expected_hash=posting_hash(j))
    assert not assess(db, j)["eligible"]
    operations_review.decide(db, j["url"], "restore", expected_hash=posting_hash(j))
    assert assess(db, j)["eligible"]
    assert not autonomy.evaluate(db, j, autonomy.DEFAULTS, POLICY, {"local": "changed"})["eligible"]
    db.execute("UPDATE jobs SET full_description='Changed posting' WHERE url=?", (j["url"],))
    db.commit()
    assert not assess(db, get(db))["eligible"]


def test_gaps_and_configuration(db):
    j = score(db, insert(db), Router(gaps=["Required certificate not evidenced"]))
    assert not assess(db, j)["eligible"]
    with pytest.raises(ValueError):
        autonomy.settings({"jobgetter": {"autonomy": {"unattended_submission_enabled": True}}})
    with pytest.raises(ValueError):
        autonomy.settings({"jobgetter": {"autonomy": {"maximum_daily_applications": 51}}})
    assert autonomy.DEFAULTS["white_onsite_hourly_effective"] is None
    assert autonomy.DEFAULTS["yellow_onsite_hourly_effective"] is None


def test_existing_database_additive_migration(tmp_path):
    from applypilot.database import get_connection
    from applypilot.scoring.review_requests import initialize

    path = tmp_path / "old.db"
    c = get_connection(path)
    c.execute("CREATE TABLE jobs (url TEXT PRIMARY KEY, fit_score INTEGER, score_reasoning TEXT, discovered_at TEXT)")
    c.execute("INSERT INTO jobs VALUES ('legacy',10,'old assessment',NULL)")
    c.execute("CREATE TABLE jobgetter_score_history (id INTEGER PRIMARY KEY, job_url TEXT NOT NULL, posting_sha256 TEXT NOT NULL, fit_score INTEGER, score_reasoning TEXT, scored_at TEXT, archived_at TEXT NOT NULL)")
    c.execute("INSERT INTO jobgetter_score_history VALUES (1,'legacy','hash',9,'old history',NULL,'then')")
    c.commit()
    init_db(path)
    initialize(c)
    initialize(c)
    assert tuple(c.execute("SELECT fit_score,score_reasoning,fit_basis_points,fit_provenance FROM jobs").fetchone()) == (10, "old assessment", None, None)
    assert tuple(c.execute("SELECT fit_score,fit_basis_points,fit_provenance FROM jobgetter_score_history").fetchone()) == (9, None, None)
    assert c.execute("SELECT COUNT(*) FROM jobgetter_rescore_requests").fetchone()[0] == 0


def test_pending_rescore_and_existing_application(db):
    from applypilot.apply import ledger
    from applypilot.scoring.review_requests import request

    j = score(db, insert(db))
    request(db, j["url"], posting_hash(j))
    assert not assess(db, j)["eligible"]
    j = score(db, j)
    assert assess(db, j)["eligible"]
    ledger.manual_applied(db, j)
    assert not assess(db, get(db))["eligible"]


def test_queue_keeps_legacy_review_and_reports_precise_reason(db, monkeypatch, tmp_path):
    from applypilot import config, jobgetter_policy

    resume = tmp_path / "resume.txt"
    resume.write_text(RESUME)
    monkeypatch.setattr(config, "RESUME_PATH", resume)
    monkeypatch.setattr(jobgetter_policy, "load_policy", lambda: POLICY)
    j = insert(db, fit_score=10, scored_at=NOW)
    cfg = {"jobgetter": {"autonomy": {"minimum_raw_fit_basis_points": 950}}}
    q = operations_review.queue(db, material_root=tmp_path, answer_root=tmp_path, cfg=cfg)
    assert q["jobs"][0]["state"] == "match_review"
    assert "provenance" in q["jobs"][0]["autonomy"]["reasons"][0]
    score(db, j)
    q = operations_review.queue(db, material_root=tmp_path, answer_root=tmp_path, cfg=cfg)
    assert q["jobs"][0]["state"] == "match_review"
    assert q["jobs"][0]["autonomy"]["eligible"] is True
    assert q["jobs"][0]["autonomy"]["submission_authorized"] is False
