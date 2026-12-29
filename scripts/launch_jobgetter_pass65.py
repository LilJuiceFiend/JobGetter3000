"""Cloud-first daily launcher, explicitly local-only tests, local secret setup."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
from getpass import getpass

from dotenv import dotenv_values

GOOGLE = "https://generativelanguage.googleapis.com/v1beta/openai"
KEYS = ("JOBGETTER_CLOUD_SUMMARY", "JOBGETTER_CLOUD_SUMMARY_SHA256", "GEMINI_API_KEY", "LLM_API_KEY",
        "OPENAI_API_KEY", "LLM_URL", "USAJOBS_API_KEY", "USAJOBS_EMAIL",
        "ADZUNA_APP_ID", "ADZUNA_APP_KEY")


def paths(data):
    return data / "cloud-summary.txt", data / "cloud-config.json"


def configure(data, backup):
    summary, config = paths(data)
    candidate = Path(input("Path to manually reviewed anonymized candidate summary: ").strip().strip('"'))
    if not candidate.is_file() or candidate.name.lower() in {"resume.txt", "resume.pdf", "profile.json"}:
        raise ValueError("Choose a separate anonymized text summary, not the original resume or profile.")
    raw = candidate.read_bytes()
    text = raw.decode("utf-8-sig").strip()
    if not text or len(text) > 6000:
        raise ValueError("Summary must contain 1–6000 characters.")
    for name in ("resume.txt", "resume.pdf", "profile.json"):
        original = data / name
        if original.exists() and original.read_bytes() == raw:
            raise ValueError("Original candidate file cannot be used as cloud summary.")
    print("Review the EXACT summary below. It and public job excerpts will be sent to Google.")
    print(text)
    if input("Confirm anonymized content and authorized unbilled Gemini project (type APPROVE): ") != "APPROVE":
        raise ValueError("Cloud setup not approved.")
    old = dotenv_values(backup / "raw" / ".env", interpolate=False)
    key = os.getenv("GEMINI_API_KEY") or old.get("GEMINI_API_KEY")
    if not key and str(old.get("LLM_URL") or "").rstrip("/") == GOOGLE:
        key = old.get("LLM_API_KEY")
    if key:
        if input("Reuse existing Gemini credential locally? (YES or enter a new key): ") != "YES":
            key = None
    if not key:
        key = getpass("Gemini API key (hidden): ").strip()
    if not key:
        raise ValueError("Gemini key required.")
    # Both paths are within the new ACL-protected, Git-ignored data root.
    # Publish the config last; an interrupted write fails validation.
    summary.write_bytes(raw)
    temporary = config.with_suffix(".tmp")
    temporary.write_text(json.dumps({"key": key, "sha256": hashlib.sha256(raw).hexdigest()}), encoding="utf-8")
    temporary.replace(config)
    print("Cloud configuration saved locally. No model request has been made.")


def activate(data, local_only):
    for key in KEYS:
        os.environ[key] = ""
    if local_only:
        print("LOCAL ONLY: cloud requests disabled.")
        return
    summary, config = paths(data)
    if not summary.is_file() or not config.is_file():
        raise ValueError("Cloud is not configured. Run launcher -ConfigureCloud or explicitly choose -LocalOnly.")
    cfg = json.loads(config.read_text(encoding="utf-8"))
    raw = summary.read_bytes()
    if hashlib.sha256(raw).hexdigest() != cfg.get("sha256") or not cfg.get("key"):
        raise ValueError("Cloud summary changed or key missing; reconfigure before use.")
    os.environ["GEMINI_API_KEY"] = cfg["key"]
    os.environ["JOBGETTER_CLOUD_SUMMARY"] = str(summary)
    os.environ["JOBGETTER_CLOUD_SUMMARY_SHA256"] = cfg["sha256"]
    print("CLOUD FIRST: Gemini scoring enabled; Ollama fallback remains available.")
    print("Configuration verified locally; actual provider availability is confirmed by a cloud probe or scoring result.")


def probe():
    from applypilot.jobgetter_router import make_router
    from applypilot.readiness import model_probe
    router = make_router()
    try:
        print(json.dumps(model_probe(router, cloud=True)))
    finally:
        router.close()


def main():
    data = Path(os.environ["APPLYPILOT_DIR"])
    # Permanent launcher supplies this path; hold it in the Python child,
    # not just in PowerShell, for the entire process lifetime.
    lock = os.getenv("JOBGETTER_RUNTIME_LOCK")
    if lock:
        from applypilot.operations_budget import process_lock
        with process_lock(Path(lock)):
            return launch(data)
    return launch(data)


def launch(data):
    mode = sys.argv[1]
    if mode == "configure":
        configure(data, Path(sys.argv[2]))
        return
    if mode == "readiness":
        activate(data, True)
        from applypilot.readiness import main as readiness
        raise SystemExit(readiness(["local-model"]))
    if mode not in {"cloud", "local", "probe"}:
        raise ValueError("Unsupported launch mode.")
    activate(data, mode == "local")
    if mode == "probe":
        probe()
        return
    module = sys.argv[2]
    if module not in {"applypilot.jobgetter_gui", "applypilot.jobgetter_benchmark"}:
        raise ValueError("Unsupported entrypoint.")
    sys.argv = sys.argv[2:]
    runpy.run_module(module, run_name="__main__")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        # Never dump exception details that could contain a credential.
        if isinstance(exc, ValueError) and exc.args and isinstance(exc.args[0], str):
            # JSONDecodeError may contain input context; do not echo arbitrary
            # exceptions from the application or third-party libraries.
            if type(exc) is ValueError:
                print("Cloud setup or launch failed. Check configuration, summary and provider status.")
            else:
                print("Cloud setup or launch failed: invalid configuration.")
        else:
            print("Cloud setup or launch failed; check local files and configuration.")
        raise SystemExit(1) from None
