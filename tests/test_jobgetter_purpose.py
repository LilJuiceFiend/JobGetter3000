"""Pass 9.0 synthetic decision/diagnostics safety tests."""
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from applypilot import autonomy, diagnostics, purpose, operations_review
from applypilot.materials import posting_hash
from test_jobgetter_autonomy import db, insert, get, score, assess, POLICY, RESUME
from test_jobgetter_gui import FakeController, TOKEN, PORT, ORIGIN, HEADERS
from applypilot import jobgetter_gui as gui


def test_professional_fit_is_not_application_authority(db):
    j = score(db, insert(db, salary=None))
    context = {"local": autonomy.candidate_context(RESUME, None, None, "local")}
    fit = purpose.professional_fit(j, POLICY, context)
    assert fit["basis_points"] == 1000 and fit["version"] == purpose.PROFESSIONAL_VERSION
    assert fit["source_raw_basis_points"] == j["fit_basis_points"]
    assert not fit["submission_authorized"] and not assess(db, j)["eligible"]
    assert purpose.professional_fit(j, POLICY, {"local": "changed"}) is None
    assert get(db) == j


def test_yes_is_durable_preparation_only(db):
    j = score(db, insert(db))
    h = posting_hash(j)
    r = purpose.choice(db, j["url"], h, "yes", 8, POLICY)
    assert r == {"status": "approved_for_preparation", "prepare_approved": True, "submission_authorized": False}
    assert operations_review.approved(db, j)
    assert not get(db)["applied_at"]
    assert purpose.choice(db, j["url"], h, "yes", 8, POLICY) == r
    with pytest.raises(ValueError):
        purpose.choice(db, j["url"], h, "later", 8, POLICY)
    assert operations_review.approved(db, j)


def test_later_preserves_score_and_rejects_stale_or_protected(db):
    j = score(db, insert(db))
    h = posting_hash(j)
    with pytest.raises(ValueError):
        purpose.choice(db, j["url"], "0"*64, "yes", 8, POLICY)
    r = purpose.choice(db, j["url"], h, "later", 8, POLICY)
    assert not r["prepare_approved"]
    assert get(db) == j
    with pytest.raises(ValueError):
        purpose.choice(db, j["url"], h, "yes", 8, POLICY)
    db.execute("UPDATE jobgetter_review_decisions SET until_day='2000-01-01'")
    db.execute("UPDATE jobs SET applied_at='2026-01-01' WHERE url=?", (j["url"],))
    db.commit()
    with pytest.raises(ValueError):
        purpose.choice(db, j["url"], h, "yes", 8, POLICY)


def test_diagnostic_bundle_is_bounded_and_redacted(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics, "MAX_BYTES", 400)
    secret = "private@example.invalid/SECRET"
    for _ in range(15):
        diagnostics.record("operation",kind="daily",state="complete",root=tmp_path,
          detail={"scoring_jobs":{"actual":1,"state":"complete","note":secret,"selection":{"excluded":{"no_promising_fit_or_role_hint":4,secret:1}}}})
    assert 1 <= len(list(tmp_path.glob("events.jsonl*"))) <= diagnostics.BACKUPS+1
    with (tmp_path/"events.jsonl").open("a",encoding="utf-8") as f:
        f.write(json.dumps({"at":"2026-12-30T00:00:00+00:00","event":secret,"kind":secret,"state":secret})+"\n")
    data = diagnostics.bundle({"report":{"inventory":{"total":42,"private":secret},"review":{"jobs":[{"title":secret}]}}},{},tmp_path)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert all(secret not in z.read(n).decode() for n in z.namelist())
        summary=json.loads(z.read("summary.json"))
        assert summary["inventory"] == {"total":42}
        assert summary["autonomy"]["minimum_raw_fit_basis_points"] == 950
        assert summary["unattended_submission"] is False
        assert any(n.startswith("events.jsonl") for n in z.namelist())


def test_primary_navigation_and_authenticated_export(monkeypatch,tmp_path):
    ctl=FakeController()
    monkeypatch.setattr(gui,"load_search_config",lambda:{})
    monkeypatch.setattr("applypilot.operations.operation_root",lambda:tmp_path)
    client=TestClient(gui.create_app(TOKEN,PORT,ctl),base_url=ORIGIN)
    html=client.get("/").text
    assert 'data-page="queue" class="nav active"' in html
    assert '<details class="advanced-nav">' in html
    assert 'id="overview" class="page" hidden' in html
    assert 'id="attention" class="page" hidden' in html
    assert client.get("/api/diagnostic-bundle").status_code==401
    response=client.get("/api/diagnostic-bundle",headers=HEADERS)
    assert response.status_code==200
    assert zipfile.is_zipfile(io.BytesIO(response.content))
    assert client.post("/api/review-choice",headers=HEADERS,json={"url":"x","posting_hash":"a"*64,"choice":"yes","submit":True}).status_code==400
    assert not ctl.actions
