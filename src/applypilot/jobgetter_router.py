"""Opt-in JobGetter routing: bounded cloud scoring, loopback-only private work.

The persistent quota ledger records reservations, never prompts or API keys.
Cloud requests require an explicitly selected candidate summary. A reservation
is charged even on error, so retries/restarts do not silently reset budgets.
"""
from __future__ import annotations

import json
import hashlib
from contextlib import closing
import logging
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)
GOOGLE = "https://generativelanguage.googleapis.com/v1beta/openai"
MODELS = {
    "gemini-3.5-flash-lite": 500,
    "gemini-3.1-flash-lite": 500,
    "gemini-4-hydrogen": 20,
}
ROUTES = {
    "score": ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    "review": ("gemini-4-hydrogen", "gemini-3.1-flash-lite"),
}
# Conservative shared limits until independence is measured.
RPM = 15
TPM = 250_000


def enabled():
    return os.getenv("JOBGETTER_ROUTING") == "1"


def local_settings():
    url = os.getenv("JOBGETTER_LOCAL_URL", "http://127.0.0.1:11434/v1").rstrip("/")
    parts = urlsplit(url)
    if (parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1")
            or parts.username or parts.password or parts.query or parts.fragment):
        raise ValueError("JOBGETTER_LOCAL_URL must be an HTTP loopback endpoint")
    return url, os.getenv("JOBGETTER_LOCAL_MODEL", "jobgetter:latest"), ""


def cloud_key():
    return os.getenv("GEMINI_API_KEY") or (
        os.getenv("LLM_API_KEY", "") if os.getenv("LLM_URL", "").rstrip("/") == GOOGLE else ""
    )


def approved_summary():
    path = os.getenv("JOBGETTER_CLOUD_SUMMARY")
    if not path:
        return None
    expected = os.getenv("JOBGETTER_CLOUD_SUMMARY_SHA256")
    try:
        raw = Path(path).read_bytes()
    except OSError:
        if not expected:
            raise
        log.warning("Approved cloud summary unavailable; using local assessment only")
        return None
    if expected and hashlib.sha256(raw).hexdigest() != expected:
        log.warning("Approved cloud summary changed; using local assessment only")
        return None
    summary = raw.decode("utf-8-sig").strip()
    if not summary or len(summary) > 6000:
        raise ValueError("Approved cloud summary must contain 1–6000 characters")
    return summary


class Quota:
    """Atomic rolling minute/24-hour reservations, shared across processes."""

    def __init__(self, path, clock=time.time, daily_requests=1000):
        self.path = str(path)
        self.clock = clock
        self.daily_requests = daily_requests
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS requests (at REAL, model TEXT, tokens INTEGER)")
            db.execute("CREATE INDEX IF NOT EXISTS request_time ON requests(at)")
            db.execute("CREATE TABLE IF NOT EXISTS cooldown (model TEXT PRIMARY KEY, until REAL)")

    def reserve(self, model, tokens):
        """Return (reserved, wait_seconds). None wait means daily/unusable."""
        if tokens > TPM:
            return False, None
        now = self.clock()
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM requests WHERE at <= ?", (now - 86400,))
            cooldown = db.execute("SELECT until FROM cooldown WHERE model=?", (model,)).fetchone()
            if cooldown and cooldown[0] > now:
                return False, cooldown[0] - now
            shared_daily=db.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
            if shared_daily>=self.daily_requests:
                return False,None
            daily = db.execute("SELECT COUNT(*) FROM requests WHERE model=?", (model,)).fetchone()[0]
            if daily >= MODELS[model]:
                return False, None
            model_rows = db.execute("SELECT at FROM requests WHERE model=? AND at>? ORDER BY at",
                                    (model, now - 60)).fetchall()
            if len(model_rows) >= (5 if model == "gemini-4-hydrogen" else 15):
                return False, max(0.05, model_rows[0][0] + 60 - now + 0.05)
            rows = db.execute("SELECT at,tokens FROM requests WHERE at>? ORDER BY at",
                              (now - 60,)).fetchall()
            if len(rows) >= RPM or sum(r[1] for r in rows) + tokens > TPM:
                return False, max(0.05, rows[0][0] + 60 - now + 0.05)
            db.execute("INSERT INTO requests VALUES (?,?,?)", (now, model, tokens))
            return True, 0

    def defer(self, model, seconds):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("""INSERT INTO cooldown VALUES (?,?) ON CONFLICT(model)
                       DO UPDATE SET until=MAX(until,excluded.until)""",
                       (model, self.clock() + seconds))


def json_response(text):
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) < 3 or lines[0] not in ("```", "```json") or lines[-1] != "```":
            raise ValueError("Invalid JSON fence")
        text = "\n".join(lines[1:-1])
    def pairs(items):
        obj = {}
        for key, value in items:
            if key in obj:
                raise ValueError("Duplicate JSON key")
            obj[key] = value
        return obj
    def nonfinite(_):
        raise ValueError("Non-finite JSON value")
    return json.loads(text, object_pairs_hook=pairs, parse_constant=nonfinite)


class Router:
    def __init__(self, quota, transport=None, sleep=time.sleep):
        self.quota = quota
        self.sleep = sleep
        self.stop_requested = lambda:False
        self.http = httpx.Client(timeout=60, transport=transport, trust_env=False, follow_redirects=False)
        self.attempts = []
        self.request_counts={"cloud":0,"local":0}
        self.last_failure_kind="Model assessment failed"
        self.last_route = None

    def close(self):
        self.http.close()

    def _request(self, url, model, key, messages, max_tokens):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self.attempts.append(model)
        self.request_counts["cloud" if url==GOOGLE else "local"]+=1
        timeout=httpx.Timeout(180,connect=5) if url!=GOOGLE else httpx.Timeout(60)
        response = self.http.post(url + "/chat/completions", headers=headers, timeout=timeout, json={
            "model": model, "messages": messages, "temperature": 0.1,
            "max_tokens": max_tokens,
        })
        response.raise_for_status()
        data = response.json()
        choices = data["choices"]
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError("Expected one model response")
        choice = choices[0]
        if choice.get("finish_reason") not in ("stop", None):
            raise ValueError("Incomplete model response")
        message = choice["message"]
        if message.get("tool_calls") or message.get("function_call") or message.get("refusal"):
            raise ValueError("Tool or refusal response not supported")
        content = message["content"]
        if not isinstance(content, str) or not content.strip() or len(content) > 256_000:
            raise ValueError("Invalid model response content")
        return content

    def calibration_cloud(self, messages, validate, max_tokens=4096):
        """One quota-reserved Gemini scoring request; absolutely no fallback."""
        self.last_route = None
        if self.stop_requested():
            raise InterruptedError("Stop requested")
        key = cloud_key()
        if not key:
            raise ValueError("Cloud credentials unavailable")
        model = ROUTES["score"][0]
        tokens = len(json.dumps(messages, ensure_ascii=False).encode("utf-8")) + max_tokens
        ok, _ = self.quota.reserve(model, tokens)
        if not ok:
            raise ValueError("Cloud calibration quota or cooldown")
        try:
            result = validate(self._request(GOOGLE, model, key, messages, max_tokens))
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 429:
                try:
                    delay = max(60, float(exc.response.headers.get("Retry-After", "60")))
                except ValueError:
                    delay = 60
                self.quota.defer(model, delay)
            elif status in (401, 403):
                self.quota.defer(model, 86400)
            elif 500 <= status <= 599:
                self.quota.defer(model, 120)
            raise
        self.last_route = "cloud"
        return result, model

    def complete(self, task, local_messages, cloud_messages, validate, max_tokens=2048):
        """Validate every response before accepting it. Never send local_messages to cloud."""
        self.last_route = None
        if self.stop_requested():
            raise InterruptedError("Stop requested")
        if task not in ROUTES:
            raise ValueError("Unsupported routing task")
        key = cloud_key()
        if key and cloud_messages is not None:
            # Intentionally conservative estimate: one token per UTF-8 byte plus
            # output allowance. Provider-side accounting is authoritative.
            tokens = len(json.dumps(cloud_messages, ensure_ascii=False).encode("utf-8")) + max_tokens
            remaining = list(ROUTES[task])
            deadline = time.monotonic() + 65
            while remaining:
                waits = []
                for model in remaining[:]:
                    if self.stop_requested():
                        raise InterruptedError("Stop requested")
                    ok, wait = self.quota.reserve(model, tokens)
                    if not ok:
                        if wait is None:
                            remaining.remove(model)
                        else:
                            waits.append(wait)
                        continue
                    remaining.remove(model)
                    try:
                        log.info("Scoring/provider request: %s", model)
                        result=validate(self._request(GOOGLE, model, key, cloud_messages, max_tokens))
                        self.last_route="cloud"
                        return result,model
                    except httpx.HTTPStatusError as exc:
                        status = exc.response.status_code
                        if status == 429:
                            try:
                                delay = max(60, float(exc.response.headers.get("Retry-After", "60")))
                            except ValueError:
                                delay = 60
                            self.quota.defer(model, delay)
                        elif 500 <= status <= 599:
                            self.quota.defer(model, 120)
                        log.warning("Cloud model %s unavailable (HTTP %s)", model, status)
                        if status in (401, 403):
                            remaining.clear()
                            break
                    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                        log.warning("Cloud model %s failed (%s)", model, type(exc).__name__)
                if not remaining or not waits:
                    break
                delay = min(waits)
                if time.monotonic() + delay > deadline:
                    break
                if self.stop_requested():
                    raise InterruptedError("Stop requested")
                self.sleep(delay)
        if self.stop_requested():
            raise InterruptedError("Stop requested")
        url, model, local_key = local_settings()
        messages = [dict(m) for m in local_messages]
        if messages and messages[-1]["role"] == "user":
            messages[-1]["content"] = "/no_think\n" + messages[-1]["content"]
        log.info("Local model request: %s", model)
        result=validate(self._request(url, model, local_key, messages, max_tokens))
        self.last_route="local"
        return result,model


def make_router():
    from applypilot.config import APP_DIR
    APP_DIR.mkdir(parents=True, exist_ok=True)
    from applypilot.operations_budget import settings
    return Router(Quota(APP_DIR / "jobgetter-quota.db",daily_requests=settings()["cloud_requests"]))
