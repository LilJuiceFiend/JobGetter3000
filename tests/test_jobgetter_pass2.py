"""Pass 2 regressions: offline HTTP fixtures and temporary SQLite only."""
import json
import httpx
import pytest

from applypilot.database import init_db, get_jobs_by_stage, close_connection
from applypilot.jobgetter_policy import Policy, assess, canonical_url, salary_band, weighted_score
from applypilot.jobgetter_triage import triage
from applypilot.discovery.public_ats import normalize, store_feed, discover
from applypilot.scoring.weighted import parse_weighted

P = Policy(110000, 120000, ("Boise, ID", "Pocatello, ID"))


@pytest.mark.parametrize("value,expected", [
    ("USD115,000-USD160,000/yearly", (115000, 160000)),
    ("$110k–$130k", (110000, 130000)),
    ("$90–100k", (90000, 100000)),
    ("$95,000", (95000, None)),
    ("$50-$75/hour", None),
    ("CAD100000-CAD160000/year", None),
    ("not disclosed", None),
])
def test_salary(value, expected):
    assert salary_band(value) == expected


def test_uncertain_requirements_are_review_not_rejection():
    assert assess({"title": "Software Engineer", "location": "Remote"}, P)["state"] == "review"
    assert assess({"title": "Internal Applications Developer", "location": "Boise, ID"}, P)["state"] != "reject"
    assert assess({"title": "Software Engineer", "location": "Canada / United States Remote"}, P)["state"] != "reject"
    assert assess({"title": "Software Engineer", "location": "Remote Canada"}, P)["state"] == "reject"
    assert assess({"title": "Software Engineer", "location": "Remote US",
                   "salary": "$90,000-$100,000"}, P)["state"] == "reject"
    assert assess({"title": "Software Engineer", "location": "Remote US",
                   "salary": "$95,000"}, P)["state"] == "review"
    assert assess({"title": "Software Engineer", "location": "Remote US",
                   "salary": "$90,000-$150,000"}, P)["state"] == "review"
    assert assess({"title": "Software Engineer", "location": "Remote US",
                   "salary": "$150,000-$190,000"}, P)["state"] == "keep"


def test_requisition_identity():
    assert canonical_url("https://www.indeed.com/viewjob?jk=A&utm_source=x") == canonical_url(
        "https://www.indeed.com/viewjob?jk=A")
    assert canonical_url("https://www.indeed.com/viewjob?jk=A") != canonical_url(
        "https://www.indeed.com/viewjob?jk=B")
    assert canonical_url("https://boards.greenhouse.io/test/jobs/123?gh_src=a") == canonical_url(
        "https://job-boards.greenhouse.io/test/jobs/123")
    base = "https://jobs.lever.co/test/12345678-1234-1234-1234-123456789abc"
    assert canonical_url(base) == canonical_url(base + "/apply")


def test_weighted_math_and_schema():
    assert weighted_score(8, 6, 7, 10, 10) == (8, 7.85)
    job = {"title": "Developer", "location": "Remote US", "salary": "$120k-$150k"}
    row = {"id": 0, "technical": 8, "transferable": 6, "seniority": 7,
           "keywords": ["C#"], "gaps": ["experience not evidenced"], "reasoning": "Strong match."}
    result = parse_weighted(json.dumps([row]), [job], P)[0]
    assert result["score"] == 8 and result["components"]["salary"] == 10
    row["technical"] = True
    with pytest.raises(ValueError):
        parse_weighted(json.dumps([row]), [job], P)


def test_reversible_triage_preserves_history(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBGETTER_ROUTING", "1")
    path = tmp_path / "jobs.db"
    db = init_db(path)
    base = "https://www.indeed.com/viewjob?jk="
    rows = [(base+"one", "Remote US", "2026-01-01", "applied"),
            (base+"one&utm_source=other", "Remote US", None, None),
            (base+"two", "Remote US", None, None),
            (base+"three", "Remote Canada", None, None)]
    for url, loc, applied, status in rows:
        db.execute("INSERT INTO jobs(url,title,location,full_description,applied_at,apply_status) VALUES (?,?,?,?,?,?)",
                   (url, "Software Engineer", loc, "C# API", applied, status))
    db.commit()
    try:
        counts = triage(db, P)
        assert counts == {"protected": 1, "duplicate": 1, "review": 1, "reject": 1}
        assert [r["url"] for r in get_jobs_by_stage(db, "pending_score")] == [base+"two"]
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 4
        triage(db, Policy(require_us_remote=False))
        assert db.execute("SELECT jobgetter_state FROM jobs WHERE url=?", (base+"three",)).fetchone()[0] == "review"
        assert db.execute("SELECT applied_at FROM jobs WHERE url=?", (base+"one",)).fetchone()[0] == "2026-01-01"
    finally:
        close_connection(path)


def test_direct_feed_dedup_and_normalization(tmp_path):
    path = tmp_path / "jobs.db"
    db = init_db(path)
    fixture = {"jobs": [
        {"absolute_url": "https://job-boards.greenhouse.io/example/jobs/123", "title": "Software Engineer",
         "location": {"name": "Remote US"}, "content": "&lt;p&gt;" + "C# API engineering " * 30 + "&lt;/p&gt;"},
        {"absolute_url": "https://job-boards.greenhouse.io/example/jobs/124", "title": "Recruiter",
         "location": {"name": "Remote US"}, "content": "recruiting"},
    ]}
    try:
        stats = store_feed(db, normalize("greenhouse", "example", fixture), P)
        assert stats == {"new": 1, "existing": 0, "filtered": 1}
        assert store_feed(db, normalize("greenhouse", "example", fixture), P)["existing"] == 1
        row = db.execute("SELECT full_description,detail_scraped_at FROM jobs").fetchone()
        assert "C# API engineering" in row[0] and "<p>" not in row[0] and row[1]
    finally:
        close_connection(path)


def test_lever_preserves_requirements_and_currency():
    fixture = [{"hostedUrl": "https://jobs.lever.co/example/123", "applyUrl": "https://jobs.lever.co/example/123/apply",
                "text": "Software Developer", "categories": {"location": "Boise"},
                "country": "US", "workplaceType": "remote", "descriptionPlain": "Build APIs.",
                "lists": [{"text": "Requirements", "content": "<li>C#</li>"}],
                "salaryRange": {"currency": "USD", "interval": "per-year-salary", "min": 120000, "max": 150000}}]
    job = next(normalize("lever", "example", fixture))
    assert "C#" in job["full_description"]
    assert "remote" in job["location"]
    assert salary_band(job["salary"]) == (120000, 150000)


def test_source_stops_on_rate_limit(tmp_path, monkeypatch):
    import applypilot.discovery.public_ats as ats
    monkeypatch.setattr(ats, "load_policy", lambda: P)
    path = tmp_path / "jobs.db"
    db = init_db(path)
    calls = []
    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(429, json={})
    cfg = {"jobgetter": {"public_boards": [{"provider": "greenhouse", "token": "a"},
                                         {"provider": "greenhouse", "token": "b"},
                                         {"provider": "lever", "token": "c"}]}}
    try:
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            stats = discover(cfg, db, client=client, sleep=lambda _: None)
        assert len(calls) == 2 and stats["errors"] == 2
    finally:
        close_connection(path)


def test_incomplete_weighted_assessment_rejected():
    job={"title":"Developer","location":"Remote US","salary":"$120k-$150k"}
    row={"id":0,"technical":8,"transferable":6,"seniority":7,"keywords":["C#"],
         "gaps":["experience not evidenced"],"reasoning":"Cloud experience is more AWS focused, which is"}
    with pytest.raises(ValueError,match="complete sentence"):
        parse_weighted(json.dumps([row]),[job],P)
    row["reasoning"]="Strong backend match. Azure experience is not established."
    result=parse_weighted(json.dumps([row]),[job],P)[0]
    assert "Azure experience is not established." in result["reasoning"]
