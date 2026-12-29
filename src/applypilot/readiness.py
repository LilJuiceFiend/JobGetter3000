"""Release-scoped browser smoke and synthetic model capability checks.

No candidate profile, ATS, account, application, or personal browser is used.
Browser provisioning is an explicit installer operation, never a runtime download.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import sys

from applypilot.jobgetter_router import json_response

PLAYWRIGHT_VERSION = "1.62.0"
BROWSER_SCHEMA = 1
MODEL_SCHEMA = "jobgetter-json-probe-1"


def _browser_root(release):
    release = Path(release).resolve()
    root = (release / "browsers").resolve()
    if root.parent != release or Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")).resolve() != root:
        raise ValueError("Expected release-scoped PLAYWRIGHT_BROWSERS_PATH")
    if importlib.metadata.version("playwright") != PLAYWRIGHT_VERSION:
        raise ValueError("Playwright version does not match the deployment pin")
    return root


def _browser_info(release):
    from playwright.sync_api import sync_playwright
    root = _browser_root(release)
    with sync_playwright() as p:
        exe = Path(p.chromium.executable_path).resolve()
    if not exe.is_relative_to(root) or not exe.is_file():
        raise ValueError("Matching bundled Chromium executable missing")
    # The normal headless launch may use a different executable; also ensure
    # the version-matched headless shell was provisioned by playwright install.
    chromium_dir = exe.relative_to(root).parts[0]
    if not chromium_dir.startswith("chromium-"):
        raise ValueError("Unexpected Chromium revision directory")
    shell_root = root / chromium_dir.replace("chromium-", "chromium_headless_shell-", 1)
    shells = [f for f in shell_root.rglob("*")
              if f.is_file() and f.name in ("chrome-headless-shell", "chrome-headless-shell.exe", "headless_shell", "headless_shell.exe")]
    if not shells or not all(f.resolve().is_relative_to(root) for f in shells):
        raise ValueError("Bundled Chromium headless shell missing")
    return {"schema": BROWSER_SCHEMA, "playwright": PLAYWRIGHT_VERSION,
            "chromium": exe.relative_to(root).as_posix()}


def browser_smoke(release):
    from playwright.sync_api import sync_playwright
    from applypilot.apply.native_browser import INSPECT
    release = Path(release).resolve()
    marker = release / "browser-readiness.json"
    # A failed recheck must not leave a previous success receipt active.
    marker.unlink(missing_ok=True)
    info = _browser_info(release)
    with sync_playwright() as p:
        # Fresh ephemeral context. No real website, profile, credentials or POST.
        # A loopback rejecting proxy also prevents network if interception fails.
        browser = p.chromium.launch(headless=True, proxy={"server": "http://127.0.0.1:1"})
        try:
            context = browser.new_context(offline=True, service_workers="block", accept_downloads=False)
            try:
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_content('<h1>SIMULATED setup</h1><form><label>First name<input name="first_name" required></label>'
                                 '<button type="button">Preview</button></form>')
                form = page.evaluate(INSPECT)
                if form["headings"] != ["SIMULATED setup"] or len(form["forms"]) != 1:
                    raise ValueError("Browser inspection fixture failed")
                page.get_by_label("First name").fill("Synthetic")
                if page.get_by_label("First name").input_value() != "Synthetic":
                    raise ValueError("Browser fill fixture failed")
                if not page.pdf().startswith(b"%PDF-"):
                    raise ValueError("Browser PDF fixture failed")
            finally:
                context.close()
        finally:
            browser.close()
    # Publish only when all checks passed; verify checks the pin and paths again.
    temp = marker.with_suffix(".tmp")
    temp.write_text(json.dumps(info, sort_keys=True), encoding="utf-8")
    temp.replace(marker)
    return info


def verify_browser(release):
    info = _browser_info(release)
    stored = json.loads((Path(release) / "browser-readiness.json").read_text(encoding="utf-8"))
    if stored != info:
        raise ValueError("Browser readiness receipt missing or stale")
    return info


def validate_probe(text):
    value = json_response(text)
    if not isinstance(value, dict) or set(value) != {"schema", "ok", "value"} or (
        value["schema"] != MODEL_SCHEMA or value["ok"] is not True or type(value["value"]) is not int or value["value"] != 7
    ):
        raise ValueError("Model failed the structured capability fixture")
    return value


def model_probe(router, *, cloud=False):
    # Synthetic capability check, not an assessment, and no personal data.
    prompt = [{"role": "system", "content": "Return exactly the requested JSON object. No markdown or tools."},
              {"role": "user", "content": json.dumps({"schema": MODEL_SCHEMA, "ok": True, "value": 7})}]
    _, model = router.complete("score", prompt, prompt if cloud else None, validate_probe, max_tokens=256)
    expected = "cloud" if cloud else "local"
    if router.last_route != expected:
        raise ValueError("Requested provider not confirmed (fallback is not readiness)")
    return {"schema": MODEL_SCHEMA, "route": expected, "model": model}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("browser-smoke", "verify-browser", "local-model"))
    p.add_argument("--release", type=Path)
    args = p.parse_args(argv)
    try:
        if args.command in ("browser-smoke", "verify-browser"):
            if args.release is None:
                p.error("--release is required")
            result = (browser_smoke if args.command == "browser-smoke" else verify_browser)(args.release)
        else:
            from applypilot.jobgetter_router import make_router
            router = make_router()
            try:
                result = model_probe(router)
            finally:
                router.close()
        print(json.dumps(result))
        return 0
    except Exception as exc:
        # Model error bodies (and third-party exception strings) can contain secrets.
        print(f"Readiness check failed ({type(exc).__name__}). Check bundled browser or configured local model.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
