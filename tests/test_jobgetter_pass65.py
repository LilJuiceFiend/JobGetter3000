"""Synthetic migration tests, never access a real user directory."""
import importlib.util
from pathlib import Path
import sqlite3
import stat
from contextlib import closing

import pytest
import yaml

spec = importlib.util.spec_from_file_location(
    "migration", Path(__file__).resolve().parents[1] / "scripts" / "migrate_jobgetter_pass65.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def fixture(source):
    source.mkdir()
    for name, text in {"profile.json": "{}", "resume.txt": "Synthetic candidate",
                       "resume.pdf": "Synthetic bytes, not an approved PDF",
                       "searches.yaml": "queries: []\n", ".env": "FAKE_SECRET=synthetic",
                       "cloud-summary.txt": "not imported"}.items():
        (source / name).write_text(text, encoding="utf-8")
    (source / "jobgetter-private").mkdir()
    (source / "jobgetter-private" / "feedback.txt").write_text("synthetic feedback")
    db = sqlite3.connect(source / "applypilot.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA wal_autocheckpoint=0")
    db.execute("CREATE TABLE jobs(url TEXT PRIMARY KEY, applied_at TEXT, fit_score INTEGER)")
    db.execute("INSERT INTO jobs VALUES ('https://example.invalid/1','2026-01-01',8)")
    db.commit()
    return db


def test_wal_copy_and_legacy_history(tmp_path, monkeypatch):
    source, data, backup = (tmp_path / n for n in ("old", "new", "backup"))
    monkeypatch.setenv("APPLYPILOT_DIR", str(tmp_path / "unused"))
    with closing(fixture(source)) as original:
        assert (source / "applypilot.db-wal").stat().st_size > 0
        before = m.inventory(source)
        m.migrate(source, data, backup)
        assert m.inventory(source) == before
        assert m.inventory(backup / "raw") == before
        assert m.verify_backup(backup)
        assert not (data / ".env").exists()
        assert not (data / "cloud-summary.txt").exists()
        assert (backup / "raw" / ".env").is_file()
        assert (data / "jobgetter-private" / "feedback.txt").is_file()
        assert yaml.safe_load((data / "searches.yaml").read_text())["jobgetter"]["operations"]["application_attempts"] == 0
        with closing(sqlite3.connect(data / "applypilot.db")) as migrated:
            assert migrated.execute("SELECT applied_at,fit_score FROM jobs").fetchall() == [("2026-01-01",8)]
            assert "jobgetter_state" in [x[1] for x in migrated.execute("PRAGMA table_info(jobs)")]
        with closing(sqlite3.connect((backup / "sqlite" / "applypilot.db").as_uri()+"?mode=ro",uri=True)) as saved:
            assert saved.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
        with pytest.raises(FileExistsError):
            m.migrate(source, data, backup)
        manifest = backup / "raw" / "resume.txt"
        manifest.chmod(stat.S_IREAD | stat.S_IWRITE)
        manifest.write_text("changed")
        with pytest.raises(ValueError, match="manifest"):
            m.verify_backup(backup)
    # Allow Windows temporary directory cleanup after the read-only assertions.
    for p in backup.rglob("*"):
        if p.is_file():
            p.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_refuses_overlap_and_missing_inputs(tmp_path):
    source = tmp_path / "old"
    source.mkdir()
    with pytest.raises(ValueError, match="overlap"):
        m.migrate(source, source / "new", tmp_path / "backup")
    with pytest.raises(FileNotFoundError):
        m.migrate(source, tmp_path / "new", tmp_path / "backup")
    assert not (tmp_path / "new").exists()
    assert not (tmp_path / "backup").exists()


def test_cloud_first_requires_approved_unchanged_summary(tmp_path, monkeypatch):
    import hashlib
    import json
    import os
    spec = importlib.util.spec_from_file_location(
        "launch65", Path(__file__).resolve().parents[1] / "scripts" / "launch_jobgetter_pass65.py")
    launch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launch)
    for key in launch.KEYS:
        monkeypatch.setenv(key, "synthetic-inherited")
    with pytest.raises(ValueError, match="not configured"):
        launch.activate(tmp_path, False)
    summary, config = launch.paths(tmp_path)
    raw = b"Synthetic anonymized skills"
    summary.write_bytes(raw)
    config.write_text(json.dumps({"key": "synthetic-key", "sha256": hashlib.sha256(raw).hexdigest()}))
    launch.activate(tmp_path, False)
    assert os.environ["GEMINI_API_KEY"] == "synthetic-key"
    assert os.environ["JOBGETTER_CLOUD_SUMMARY"] == str(summary)
    launch.activate(tmp_path, True)
    assert not os.environ["GEMINI_API_KEY"]
    assert not os.environ["JOBGETTER_CLOUD_SUMMARY"]
    summary.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        launch.activate(tmp_path, False)
