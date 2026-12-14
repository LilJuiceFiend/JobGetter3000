"""Regression for upgrade snapshots using synthetic local state."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import stat
from contextlib import closing
import pytest

spec = importlib.util.spec_from_file_location(
    "snapshot", Path(__file__).resolve().parents[1] / "scripts" / "snapshot_jobengine.py")
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def test_upgrade_preserves_working_data_and_cloud_configuration(tmp_path, monkeypatch):
    data, destination = tmp_path / "data", tmp_path / "backup"
    data.mkdir()
    monkeypatch.setenv("APPLYPILOT_DIR", str(data))
    (data / "cloud-config.json").write_text(json.dumps({"key": "synthetic"}), encoding="utf-8")
    (data / "cloud-summary.txt").write_text("synthetic summary", encoding="utf-8")
    (data / "searches.yaml").write_text("jobgetter: {}", encoding="utf-8")
    (data / "resume.pdf").write_bytes(b"synthetic source")
    with closing(sqlite3.connect(data / "applypilot.db")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE jobs(url TEXT PRIMARY KEY, applied_at TEXT, fit_score INTEGER)")
        db.execute("INSERT INTO jobs VALUES ('https://example.invalid/1','2026-12-12',9)")
        db.execute("CREATE TABLE feedback(note TEXT)")
        db.execute("INSERT INTO feedback VALUES ('good match')")
        db.commit()
        before = s.m.inventory(data)
        assert (data / "applypilot.db-wal").stat().st_size > 0
        try:
            s.snapshot(data, destination)
            assert s.m.inventory(data) == before
            assert s.m.verify_backup(destination)
            assert s.m.inventory(destination / "raw") == before
            with closing(sqlite3.connect((destination / "sqlite" / "applypilot.db").as_uri()+"?mode=ro", uri=True)) as backup:
                assert backup.execute("SELECT fit_score FROM jobs").fetchone() == (9,)
                assert backup.execute("SELECT note FROM feedback").fetchone() == ("good match",)
            with pytest.raises(FileExistsError):
                s.snapshot(data, destination)
        finally:
            if destination.exists():
                for p in destination.rglob("*"):
                    if p.is_file():
                        p.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_upgrade_rejects_nested_destination(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    with pytest.raises(ValueError, match="overlap"):
        s.snapshot(data, data / "backup")


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows PowerShell integration")
@pytest.mark.parametrize("script", ["Install-JobEngine.ps1", "Start-JobEngine.ps1"])
def test_permanent_launcher_ollama_check(script, tmp_path):
    """Exercise the real PowerShell function against a local HTTP server."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import subprocess
    import threading

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/api/tags")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"models":[{"name":"jobgetter:latest"}]}')

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        source = Path(__file__).resolve().parents[1] / "scripts" / script
        harness = tmp_path / "probe.ps1"
        harness.write_text(r"""
param([string]$Source,[string]$Uri,[string]$Model)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'Parse failed' }
$fn = $ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Assert-OllamaModel'}, $true)
if ($null -eq $fn) { throw 'Missing function' }
. ([scriptblock]::Create($fn.Extent.Text))
Assert-OllamaModel $Model $Uri
""", encoding="utf-8")
        def run(path, model):
            return subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(harness), str(source),
                 f"http://127.0.0.1:{server.server_port}{path}", model],
                capture_output=True, text=True, timeout=25)
        try:
            good = run("/api/tags", "jobgetter:latest")
            assert good.returncode == 0, good.stderr
            missing = run("/api/tags", "missing:latest")
            assert missing.returncode != 0
            assert "Ollama model unavailable" in missing.stderr
            redirected = run("/redirect", "jobgetter:latest")
            assert redirected.returncode != 0
            assert "Ollama local API check failed" in redirected.stderr
        finally:
            server.shutdown()
            thread.join(timeout=5)
