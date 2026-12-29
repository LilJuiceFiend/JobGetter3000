"""Offline deployment, provider, and privacy regression fixtures."""
import hashlib
import json
import os
from pathlib import Path

import httpx
import pytest

from applypilot import readiness
from applypilot.jobgetter_router import Router, Quota, approved_summary, json_response
from applypilot.scoring.batch import score_batches


def reply(content, **extra):
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content, **extra}}]})


def probe_json():
    return json.dumps({"schema": readiness.MODEL_SCHEMA, "ok": True, "value": 7})


@pytest.mark.parametrize("bad", [
    '{"ok":true,"ok":false}', '{"x":NaN}', '{"x":Infinity}', '{"x":-Infinity}',
])
def test_strict_json_rejects_ambiguous_data(bad):
    with pytest.raises(ValueError):
        json_response(bad)


@pytest.mark.parametrize("cloud,expected", [(False, "local"), (True, "cloud")])
def test_model_probe_exact_provider(tmp_path, monkeypatch, cloud, expected):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-token")
    monkeypatch.setenv("JOBGETTER_LOCAL_URL", "http://127.0.0.1:11434/v1")
    calls = []
    def handle(req):
        calls.append(req.url.host)
        payload = json.loads(req.content)
        assert "tools" not in payload and "tool_choice" not in payload
        assert readiness.MODEL_SCHEMA in req.content.decode()
        return reply(probe_json())
    router = Router(Quota(tmp_path / "quota.db"), transport=httpx.MockTransport(handle))
    try:
        assert readiness.model_probe(router, cloud=cloud)["route"] == expected
        assert calls == ["generativelanguage.googleapis.com" if cloud else "127.0.0.1"]
    finally:
        router.close()


@pytest.mark.parametrize("failure", ["timeout", "quota", "auth", "malformed", "tool", "redirect", "missing"])
def test_cloud_failures_fall_back_without_leaking_private_data(tmp_path, monkeypatch, failure):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-token")
    monkeypatch.setenv("JOBGETTER_LOCAL_URL", "http://127.0.0.1:11434/v1")
    calls = []
    def handle(req):
        body = req.content.decode()
        calls.append(req.url.host)
        if req.url.host == "127.0.0.1":
            assert "PRIVATE SYNTHETIC RESUME" in body
            assert "Authorization" not in req.headers
            return reply(probe_json())
        assert req.url.host == "generativelanguage.googleapis.com"
        assert "PRIVATE SYNTHETIC RESUME" not in body
        assert "PRIVATE ANSWER" not in body
        assert "PUBLIC APPROVED SUMMARY" in body
        if failure == "timeout":
            raise httpx.ReadTimeout("synthetic", request=req)
        if failure == "quota":
            return httpx.Response(429, headers={"Retry-After": "120"})
        if failure == "auth":
            return httpx.Response(403)
        if failure == "missing":
            return httpx.Response(404)
        if failure == "redirect":
            return httpx.Response(307, headers={"location": "https://unapproved.invalid/"})
        if failure == "tool":
            return reply(probe_json(), tool_calls=[{"name":"forbidden"}])
        return reply('{"schema":"wrong"}')
    router = Router(Quota(tmp_path / "quota.db"), transport=httpx.MockTransport(handle))
    try:
        result, model = router.complete("score", [{"role":"user","content":"PRIVATE SYNTHETIC RESUME PRIVATE ANSWER"}],
                                       [{"role":"user","content":"PUBLIC APPROVED SUMMARY"}], readiness.validate_probe)
        assert result["ok"] is True and router.last_route == "local"
        assert calls[-1] == "127.0.0.1"
        assert len(calls) <= 3
    finally:
        router.close()


def test_probe_fallback_is_not_cloud_readiness(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")
    def handle(req):
        return httpx.Response(403) if req.url.host != "127.0.0.1" else reply(probe_json())
    router = Router(Quota(tmp_path / "quota.db"), transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(ValueError, match="fallback"):
            readiness.model_probe(router, cloud=True)
    finally:
        router.close()


def test_both_models_down_leaves_posting_unscored(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic")
    def handle(req):
        return httpx.Response(503)
    router = Router(Quota(tmp_path / "quota.db"), transport=httpx.MockTransport(handle))
    try:
        jobs = [{"title":"Synthetic posting"}]
        assert list(score_batches(router, "PRIVATE", "APPROVED", jobs)) == [(jobs, [None])]
        assert router.last_route is None
    finally:
        router.close()


def test_cloud_summary_edit_after_start_disables_cloud(tmp_path, monkeypatch):
    path = tmp_path / "cloud-summary.txt"
    path.write_bytes(b"Approved synthetic skills")
    monkeypatch.setenv("JOBGETTER_CLOUD_SUMMARY", str(path))
    monkeypatch.setenv("JOBGETTER_CLOUD_SUMMARY_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    assert approved_summary() == "Approved synthetic skills"
    path.write_bytes(b"Unapproved replacement")
    assert approved_summary() is None
    path.unlink()
    assert approved_summary() is None


def test_browser_release_paths_and_receipt(tmp_path, monkeypatch):
    root = tmp_path / "release"
    (root / "browsers").mkdir(parents=True)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(root / "browsers"))
    monkeypatch.setattr(readiness.importlib.metadata, "version", lambda _: readiness.PLAYWRIGHT_VERSION)
    assert readiness._browser_root(root) == root / "browsers"
    info = {"schema": 1, "playwright": readiness.PLAYWRIGHT_VERSION, "chromium": "chromium/fixture"}
    monkeypatch.setattr(readiness, "_browser_info", lambda _: info)
    marker = root / "browser-readiness.json"
    with pytest.raises(FileNotFoundError):
        readiness.verify_browser(root)
    marker.write_text(json.dumps({**info, "schema":0}))
    with pytest.raises(ValueError):
        readiness.verify_browser(root)
    marker.write_text(json.dumps(info))
    assert readiness.verify_browser(root) == info
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "shared"))
    with pytest.raises(ValueError):
        readiness._browser_root(root)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(root / "browsers"))
    monkeypatch.setattr(readiness.importlib.metadata, "version", lambda _: "0.0.0")
    with pytest.raises(ValueError):
        readiness._browser_root(root)


@pytest.mark.skipif(os.name != "nt" or not os.getenv("JOBGETTER_WINDOWS_RELEASE"), reason="Windows staged Chromium release fixture")
def test_windows_release_receipt_rollback(tmp_path):
    """Run actual publication function on a real Windows test release."""
    import subprocess
    import sys
    release = Path(os.environ["JOBGETTER_WINDOWS_RELEASE"])
    # Isolated venv using the CI runner's pinned package, no dependency download.
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(release / "venv")], check=True, timeout=120)
    (release / "launch.py").write_text("# synthetic fixture")
    marker = release / "browser-readiness.json"
    original = marker.read_bytes()
    harness = tmp_path / "publish.ps1"
    source = Path(__file__).resolve().parents[1] / "scripts" / "Install-JobEngine.ps1"
    harness.write_text(r"""
param([string]$Source,[string]$Release,[string]$Root)
$ErrorActionPreference = 'Stop'
$tokens=$null
$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($Source,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'Parse failed' }
foreach ($name in @('Assert-NoReparse','Test-ReadyRelease','Publish-ReadyRelease')) {
    $fn=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
Publish-ReadyRelease (Join-Path $Root 'next.json') (Join-Path $Root 'deployment.json') (Join-Path $Root 'previous.json') $Release
""", encoding="utf-8")
    cmd = ["powershell.exe","-NoProfile","-ExecutionPolicy","Bypass","-File",str(harness),str(source),str(release),str(tmp_path)]
    receipt = tmp_path / "deployment.json"
    receipt.write_bytes(b'{"release":"old"}')
    (tmp_path / "next.json").write_bytes(b'{"release":"new"}')
    try:
        marker.write_text("{}")
        assert subprocess.run(cmd, capture_output=True, timeout=90).returncode != 0
        assert receipt.read_bytes() == b'{"release":"old"}'
        assert not (tmp_path / "previous.json").exists()
    finally:
        marker.write_bytes(original)
    succeeded = subprocess.run(cmd, capture_output=True, timeout=90)
    assert succeeded.returncode == 0, succeeded.stderr.decode(errors="replace")
    assert receipt.read_bytes() == b'{"release":"new"}'
    assert (tmp_path / "previous.json").read_bytes() == b'{"release":"old"}'


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell lock interoperability")
def test_windows_runtime_orphan_blocks_installer(tmp_path):
    import subprocess
    import sys
    path = tmp_path / "runtime.lock"
    child = subprocess.Popen([sys.executable, "-c",
        "import sys,time; from applypilot.operations_budget import process_lock\nwith process_lock(sys.argv[1]):\n print('READY',flush=True); time.sleep(60)",
        str(path)], stdout=subprocess.PIPE, text=True)
    harness = tmp_path / "lock.ps1"
    harness.write_text("""
param([string]$Path)
$ErrorActionPreference='Stop'
$lock=[IO.File]::Open($Path,'OpenOrCreate','ReadWrite','None')
$lock.Dispose()
""")
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness), str(path)]
    try:
        assert child.stdout.readline().strip() == "READY"
        assert subprocess.run(cmd, capture_output=True, timeout=15).returncode != 0
    finally:
        child.kill()
        child.wait(timeout=10)
        child.stdout.close()
    assert subprocess.run(cmd, capture_output=True, timeout=15).returncode == 0


def test_failed_browser_recheck_invalidates_old_receipt(tmp_path, monkeypatch):
    marker = tmp_path / "browser-readiness.json"
    marker.write_text('{"schema":1}')
    def missing(_):
        raise ValueError("Missing pinned browser")
    monkeypatch.setattr(readiness, "_browser_info", missing)
    with pytest.raises(ValueError, match="Missing pinned browser"):
        readiness.browser_smoke(tmp_path)
    assert not marker.exists()


def test_package_pin_matches_readiness():
    import tomllib
    from importlib.metadata import version
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    deps = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["dependencies"]
    assert f"playwright=={readiness.PLAYWRIGHT_VERSION}" in deps
    assert version("playwright") == readiness.PLAYWRIGHT_VERSION
