"""Offline regression tests; fake HTTP, temporary SQLite databases."""
import json
import sqlite3

import httpx
import pytest

from applypilot.jobgetter_router import GOOGLE, MODELS, Quota, Router, local_settings
from applypilot.scoring.batch import messages, parse_batch, score_batch


def result(i=0, score=7):
    return {"id": i, "score": score, "keywords": ["C#"], "reasoning": "Known match"}


def test_batch_id_reordering():
    assert [r["score"] for r in parse_batch(json.dumps([result(1, 8), result(0, 5)]), 2)] == [5, 8]


@pytest.mark.parametrize("value", [
    [result(0), result(0)], [result(0), result(3)], [result(0, True), result(1)],
    [result(0, 0), result(1)], [result(0)], {"score": 7},
])
def test_invalid_batch(value):
    with pytest.raises(ValueError):
        parse_batch(json.dumps(value), 2)


def test_shared_and_persistent_quota(tmp_path):
    now = [100000.0]
    path = tmp_path / "quota.db"
    q = Quota(path, clock=lambda: now[0])
    for _ in range(15):
        assert q.reserve("gemini-3.5-flash-lite", 100)[0]
    q2 = Quota(path, clock=lambda: now[0])
    assert not q2.reserve("gemini-3.1-flash-lite", 100)[0]
    now[0] += 61
    assert q2.reserve("gemini-3.1-flash-lite", 100)[0]
    q.defer("gemini-3.5-flash-lite", 60)
    assert not q2.reserve("gemini-3.5-flash-lite", 100)[0]


def test_hydrogen_limit(tmp_path):
    q = Quota(tmp_path / "quota.db", clock=lambda: 100000)
    for _ in range(5):
        assert q.reserve("gemini-4-hydrogen", 100)[0]
    assert not q.reserve("gemini-4-hydrogen", 100)[0]


def test_daily_limit(tmp_path, monkeypatch):
    monkeypatch.setitem(MODELS, "gemini-3.5-flash-lite", 2)
    q = Quota(tmp_path / "quota.db", clock=lambda: 100000)
    assert q.reserve("gemini-3.5-flash-lite", 100)[0]
    assert q.reserve("gemini-3.5-flash-lite", 100)[0]
    assert q.reserve("gemini-3.5-flash-lite", 100) == (False, None)


def test_invalid_cloud_response_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")
    monkeypatch.setenv("JOBGETTER_LOCAL_URL", "http://127.0.0.1:11434/v1")
    calls = []
    def fake(req):
        payload = json.loads(req.content)
        calls.append(payload["model"])
        assert "PRIVATE CONTACT" not in req.content.decode()
        text = "bad JSON" if len(calls) == 1 else json.dumps([result()])
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": text}}]})
    router = Router(Quota(tmp_path / "quota.db"), transport=httpx.MockTransport(fake))
    try:
        scored = score_batch(router, "PRIVATE CONTACT", "C# developer", [{"title": "Developer"}])
        assert scored[0]["score"] == 7
        assert calls == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
    finally:
        router.close()


def test_no_summary_never_calls_cloud(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")
    monkeypatch.setenv("JOBGETTER_LOCAL_URL", "http://127.0.0.1:11434/v1")
    def fake(req):
        assert req.url.host == "127.0.0.1"
        assert "PRIVATE CONTACT" in req.content.decode()
        assert "Authorization" not in req.headers
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps([result()])}}]})
    router = Router(Quota(tmp_path / "quota.db"), transport=httpx.MockTransport(fake))
    try:
        assert score_batch(router, "PRIVATE CONTACT", None, [{"title": "Developer"}])[0]["score"] == 7
    finally:
        router.close()


def test_reject_nonlocal_endpoint(monkeypatch):
    monkeypatch.setenv("JOBGETTER_LOCAL_URL", "https://example.org/v1")
    with pytest.raises(ValueError):
        local_settings()


def test_exact_acquisition(tmp_path, monkeypatch):
    import atexit
    from applypilot.apply import launcher
    atexit.unregister(launcher.cleanup_on_exit)
    db = sqlite3.connect(tmp_path / "jobs.db")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE jobs (
        url TEXT PRIMARY KEY, title TEXT, site TEXT, application_url TEXT,
        tailored_resume_path TEXT, fit_score INTEGER, location TEXT, full_description TEXT,
        cover_letter_path TEXT, applied_at TEXT, apply_status TEXT, apply_attempts INTEGER,
        agent_id TEXT, last_attempted_at TEXT, apply_error TEXT)""")
    base = "https://www.indeed.com/viewjob?jk="
    for key, status in (("one", None), ("two", "applied"), ("three", None)):
        db.execute("INSERT INTO jobs(url,title,site,tailored_resume_path,fit_score,apply_status) VALUES (?,?,?,?,?,?)",
                   (base + key, key, "indeed", "resume.pdf", 8, status))
    db.commit()
    monkeypatch.setattr(launcher, "get_connection", lambda: db)
    monkeypatch.setattr(launcher, "_load_blocked", lambda: (set(), []))
    monkeypatch.setattr(launcher.config, "is_manual_ats", lambda url: False)
    try:
        assert launcher.acquire_job(base + "missing", 8) is None
        assert launcher.acquire_job(base + "two", 8) is None
        assert launcher.acquire_job(base + "three", 9) is None
        assert launcher.acquire_job(base + "one", 8)["url"] == base + "one"
        assert launcher.acquire_job(base + "one", 8) is None
    finally:
        db.close()


def test_local_fallback_uses_full_resume_even_when_cloud_summary_approved(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")
    monkeypatch.setenv("JOBGETTER_LOCAL_URL", "http://127.0.0.1:11434/v1")
    calls=[]
    def fake(req):
        calls.append(req.url.host)
        if req.url.host != "127.0.0.1":
            assert "PRIVATE CONTACT" not in req.content.decode()
            return httpx.Response(403)
        assert "PRIVATE CONTACT" in req.content.decode()
        return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps([result()])}}]})
    router=Router(Quota(tmp_path/"quota.db"),transport=httpx.MockTransport(fake))
    try:
        assert score_batch(router,"PRIVATE CONTACT","C# developer",[{"title":"Developer"}])[0]["score"]==7
        assert calls==["generativelanguage.googleapis.com","127.0.0.1"]
    finally:
        router.close()


def test_stop_between_score_batches(monkeypatch):
    from applypilot.scoring import batch
    calls=[]
    jobs=[{"title":str(i)} for i in range(11)]
    def fake(router,resume,summary,group,policy):
        calls.append(len(group))
        return [{} for _ in group]
    monkeypatch.setattr(batch,"score_batch",fake)
    results=batch.score_batches(None,"","",jobs,stop_requested=lambda:bool(calls))
    assert len(next(results)[0])==5
    assert list(results)==[]
    assert calls==[5]
