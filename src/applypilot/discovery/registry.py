"""Persistent discovery registry. URL recognition is not permission to crawl."""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
PATH_HOSTS = {
    "boards.greenhouse.io": "greenhouse", "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever", "jobs.eu.lever.co": "lever_eu",
    "jobs.ashbyhq.com": "ashby", "careers.smartrecruiters.com": "smartrecruiters",
    "jobs.smartrecruiters.com": "smartrecruiters", "apply.workable.com": "workable",
}
SUBDOMAIN_HOSTS = {
    "bamboohr.com": "bamboohr", "icims.com": "icims", "breezy.hr": "breezy",
    "recruitee.com": "recruitee", "personio.de": "personio",
    "personio.com": "personio", "teamtailor.com": "teamtailor",
    "taleo.net": "taleo",
}
# Supported transport is independent of whether an operator permits a provider.
AUTO = {"greenhouse", "lever", "lever_eu"}
OPTIONAL = {"workday", "ashby", "smartrecruiters", "bamboohr", "recruitee"}
PLATFORMS = set(PATH_HOSTS.values()) | set(SUBDOMAIN_HOSTS.values()) | {"workday"}
CATALOG = {
    "dice": ("official_mcp", "https://www.dice.com/about/mcp"),
    "indeed": ("jobspy_opt_in", "https://www.indeed.com"),
    "google": ("jobspy_opt_in", "https://www.google.com/search?q=jobs"),
    "linkedin": ("jobspy_opt_in", "https://www.linkedin.com/jobs/"),
    "zip_recruiter": ("jobspy_opt_in", "https://www.ziprecruiter.com"),
    "glassdoor": ("jobspy_opt_in", "https://www.glassdoor.com"),
    "remoteok": ("public_feed", "https://remoteok.com/api"),
    "remotive": ("public_feed", "https://remotive.com/remote-jobs/api"),
    "jobicy": ("public_feed", "https://jobicy.com/jobs-rss-feed"),
    "weworkremotely": ("permission_required", "https://weworkremotely.com/remote-job-rss-feed"),
    "usajobs": ("key_required", "https://developer.usajobs.gov/"),
    "adzuna": ("key_required", "https://developer.adzuna.com/"),
    "monster": ("manual_import", "https://www.monster.com"),
    "builtin": ("manual_import", "https://builtin.com/jobs"),
    "wellfound": ("manual_import", "https://wellfound.com/jobs"),
    "careerbuilder": ("manual_import", "https://www.careerbuilder.com"),
    "governmentjobs": ("manual_import", "https://www.governmentjobs.com"),
    "idahoworks": ("manual_import", "https://idahoworks.gov"),
    "hackernews": ("manual_import", "https://news.ycombinator.com"),
    "himalayas": ("manual_import", "https://himalayas.app/jobs"),
    "jobseveryhour": ("public_feed", "https://jobseveryhour.com/api/"),
}


def recognize(url):
    """Return provider/token for known vendor URLs. Never request an arbitrary host."""
    try:
        p = urlsplit(str(url or ""))
        if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None, 443):
            return None
    except ValueError:
        return None
    host = p.hostname.lower()
    parts = [part for part in p.path.split("/") if part]
    if host in PATH_HOSTS and parts and TOKEN.fullmatch(parts[0]):
        return PATH_HOSTS[host], parts[0]
    # Public Workday URLs usually have an optional locale before the external site.
    match = re.fullmatch(r"([a-z0-9-]+)\.(wd[0-9]+)\.myworkdayjobs\.com", host)
    if match and parts:
        tenant, shard = match.groups()
        site = parts[1] if len(parts) > 1 and re.fullmatch(r"[a-z]{2}-[A-Za-z]{2}", parts[0]) else parts[0]
        if TOKEN.fullmatch(site) and site.lower() not in ("job", "jobs", "wday", "en-us"):
            return "workday", f"{tenant}/{shard}/{site}"
    for suffix, provider in SUBDOMAIN_HOSTS.items():
        if host.endswith("." + suffix):
            sub = host[:-(len(suffix)+1)]
            if TOKEN.fullmatch(sub) and sub not in ("www", "api", "app"):
                return provider, sub
    return None


def valid(provider, token):
    if provider == "workday":
        parts = token.split("/")
        return len(parts) == 3 and all(TOKEN.fullmatch(x) for x in parts) and bool(re.fullmatch(r"wd[0-9]+", parts[1]))
    return (provider in PLATFORMS or provider in CATALOG) and bool(TOKEN.fullmatch(token))


def initialize(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS discovery_sources (
            provider TEXT NOT NULL, token TEXT NOT NULL, name TEXT,
            provenance TEXT NOT NULL, mode TEXT NOT NULL,
            last_attempt REAL, last_success REAL, next_due REAL NOT NULL DEFAULT 0,
            failures INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
            new_total INTEGER NOT NULL DEFAULT 0, seen_total INTEGER NOT NULL DEFAULT 0,
            relevance REAL NOT NULL DEFAULT 0, last_status TEXT,
            PRIMARY KEY(provider,token)
        );
        CREATE TABLE IF NOT EXISTS discovery_provider_pause (
            provider TEXT PRIMARY KEY, until REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS discovery_runs (
            id INTEGER PRIMARY KEY, started REAL NOT NULL, ended REAL, report TEXT
        );
    """)


def register(conn, provider, token, name, provenance, mode=None):
    if not isinstance(token, str) or not valid(provider, token):
        return False
    mode = mode or ("automatic" if provider in AUTO else "approval_required" if provider in OPTIONAL else "recognition_only")
    cursor = conn.execute("""INSERT OR IGNORE INTO discovery_sources
        (provider,token,name,provenance,mode) VALUES (?,?,?,?,?)""",
        (provider, token, name or token, provenance, mode))
    return cursor.rowcount == 1


def register_url(conn, url, provenance):
    hit = recognize(url)
    return bool(hit and register(conn, *hit, None, provenance))


def seed(conn, cfg, seed_file=None):
    from applypilot.config import CONFIG_DIR
    from applypilot.discovery.public_ats import DEFAULT_BOARDS
    initialize(conn)
    opts = cfg.get("jobgetter", {})
    path = seed_file or CONFIG_DIR / "ats-seed.json"
    added = 0
    if opts.get("seed_employers", True):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for item in data["companies"]:
            provider = item["platform"]
            if provider == "workday":
                w = item["workday"]
                token = "/".join((w["tenant"], w["shard"], w["site"]))
            else:
                token = item["slug"]
            added += register(conn, provider, token, item.get("name"), data["source"] + "@" + data["blob"])
    for provider, token in DEFAULT_BOARDS:
        added += register(conn, provider, token, None, "Pass 2 starter registry")
        # Initial priority is only a seed hint, not a claim of current relevance.
        conn.execute("UPDATE discovery_sources SET relevance=MAX(relevance,0.25) WHERE provider=? AND token=? AND attempts=0",
                     (provider, token))
    from applypilot.discovery.workday import load_employers
    for key, employer in load_employers().items():
        host = urlsplit(employer.get("base_url", "")).hostname or ""
        shard = host.split(".")[1] if host.count(".") >= 3 else ""
        token = "/".join((employer.get("tenant", ""), shard, employer.get("site_id", "")))
        added += register(conn, "workday", token, employer.get("name"), "upstream Workday registry")
    for item in opts.get("public_boards") or []:
        added += register(conn, item["provider"], item["token"], item.get("name"), "local configuration")
    # Scores update priority using real match history; avoid assuming every new posting is relevant.
    for row in conn.execute("""SELECT site, AVG(CASE WHEN fit_score>=8 THEN 1.0 ELSE 0.0 END)
        FROM jobs WHERE fit_score BETWEEN 1 AND 10 AND site LIKE '%:%' GROUP BY site"""):
        provider, token = row[0].split(":", 1)
        if provider in PLATFORMS:
            conn.execute("UPDATE discovery_sources SET relevance=0.5*relevance+0.5*? WHERE provider=? AND token=?",
                         (row[1], provider, token))
    # Public source links only; no profile, credentials, or descriptions in the registry.
    for row in conn.execute("SELECT url,application_url FROM jobs"):
        for url in row:
            added += register_url(conn, url, "observed job URL")
    for name, (method, reference) in CATALOG.items():
        added += register(conn, name, "default", name, reference, method)
    conn.commit()
    return added


# Search endpoints rotate bounded configured queries, unlike whole public feeds.
SEARCH_BOARDS = {p for p, (method, _) in CATALOG.items()
                 if method in ("official_mcp", "jobspy_opt_in", "key_required")}
SEARCH_INTERVAL = 1800


def shorten_success_cooldowns(conn):
    """Upgrade old successful search schedules, never reset failures or pauses."""
    slots = ",".join("?" for _ in SEARCH_BOARDS)
    conn.execute(f"""UPDATE discovery_sources SET next_due=last_success+?
        WHERE provider IN ({slots}) AND last_status='ok' AND failures=0
        AND last_success>=last_attempt AND next_due>last_success+?""",
        (SEARCH_INTERVAL, *sorted(SEARCH_BOARDS), SEARCH_INTERVAL))
    conn.commit()


def due(conn, limit, approved=(), now=None, *, board_names=None, disabled=(), authorized=(), include_waiting=False):
    now = time.time() if now is None else now
    allowed = set(AUTO) | (set(approved) & OPTIONAL) if board_names is None else set(board_names)
    authorized=set(authorized)
    if board_names is None:
        allowed |= {p for p,t in authorized if p in OPTIONAL}
    allowed -= set(disabled)
    if not allowed or limit <= 0:
        return []
    slots = ",".join("?" for _ in allowed)
    # Oldest overdue boards win within a capped interval; relevance is a bonus,
    # not a permanent starvation mechanism. New boards get one initial chance.
    rows = [dict(row) for row in conn.execute(f"""
        SELECT s.*, COALESCE((SELECT p.until FROM discovery_provider_pause p WHERE p.provider=s.provider),0) AS pause_until FROM discovery_sources s WHERE provider IN ({slots})
        AND mode NOT IN ('recognition_only','manual_import','permission_required','disabled')
        AND (? OR (next_due <= ? AND NOT EXISTS (SELECT 1 FROM discovery_provider_pause p
                        WHERE p.provider=s.provider AND p.until>?)))
        ORDER BY (CASE WHEN last_attempt IS NULL THEN ? ELSE next_due END
                  - MIN(relevance,1.0)*21600), provider, token
    """, (*sorted(allowed), int(include_waiting), now, now, now-86400))]
    if board_names is None:
        allowed_global=set(AUTO)|(set(approved)&OPTIONAL)
        rows=[r for r in rows if r["provider"] in allowed_global or (r["provider"],r["token"]) in authorized]
        # Explicitly registered employer pages receive an initial chance, not a permanent priority.
        rows.sort(key=lambda r: (0 if r["provenance"]=="local configuration" and r["last_attempt"] is None else 1))
    if board_names is not None or len(rows) <= limit:
        return rows[:limit]
    # Reserve one third of available slots for revisits, even while hundreds
    # of untested seed boards are still awaiting their first observation.
    revisits = [row for row in rows if row["last_attempt"] is not None]
    firsts = [row for row in rows if row["last_attempt"] is None]
    revisit_count = min(len(revisits), max(1, limit // 3))
    first_count = min(len(firsts), limit - revisit_count)
    selected = revisits[:revisit_count] + firsts[:first_count]
    selected.extend(revisits[revisit_count:revisit_count + limit - len(selected)])
    selected.extend(firsts[first_count:first_count + limit - len(selected)])
    return selected


def claim(conn, provider, token, now=None):
    now = time.time() if now is None else now
    cur = conn.execute("""UPDATE discovery_sources SET last_attempt=?,next_due=?,attempts=attempts+1,last_status='running'
        WHERE provider=? AND token=? AND next_due<=? AND NOT EXISTS (
            SELECT 1 FROM discovery_provider_pause p WHERE p.provider=discovery_sources.provider AND p.until>?)""",
        (now, now+1800, provider, token, now, now))
    conn.commit()
    return cur.rowcount == 1


def finish(conn, provider, token, status, *, new=0, seen=0, now=None, retry_after=0):
    now = time.time() if now is None else now
    row = conn.execute("SELECT failures,relevance FROM discovery_sources WHERE provider=? AND token=?",
                       (provider, token)).fetchone()
    if status == "ok":
        relevance = 0.7 * row[1] + 0.3 * min(1, new/5)
        interval = SEARCH_INTERVAL if provider in SEARCH_BOARDS else 86400 if provider in CATALOG or relevance >= 0.2 else 3*86400
        conn.execute("""UPDATE discovery_sources SET last_success=?,next_due=?,failures=0,last_status=?,
            new_total=new_total+?,seen_total=seen_total+?,relevance=? WHERE provider=? AND token=?""",
            (now, now+interval, status, new, seen, relevance, provider, token))
    else:
        failures = row[0]+1
        wait = min(7*86400, 3600*2**min(failures,7))
        if status in ("blocked", "rate_limited"):
            wait = max(wait, 86400 if status == "blocked" else 3600, retry_after)
            conn.execute("""INSERT INTO discovery_provider_pause VALUES (?,?) ON CONFLICT(provider)
                DO UPDATE SET until=MAX(until,excluded.until)""", (provider, now+wait))
        conn.execute("""UPDATE discovery_sources SET failures=?,next_due=?,last_status=?,
                     new_total=new_total+?,seen_total=seen_total+? WHERE provider=? AND token=?""",
                     (failures, now+wait, status, new, seen, provider, token))
    conn.commit()


def coverage(conn, approved=(), now=None, *, authorized=(), disabled=()):
    now = time.time() if now is None else now
    groups = [dict(row) for row in conn.execute("""SELECT provider, mode, COUNT(*) AS registered,
        SUM(CASE WHEN last_attempt IS NOT NULL THEN 1 ELSE 0 END) AS attempted,
        SUM(CASE WHEN last_success IS NOT NULL THEN 1 ELSE 0 END) AS succeeded_ever,
        SUM(CASE WHEN last_success >= ? THEN 1 ELSE 0 END) AS succeeded_last_day,
        SUM(new_total) AS new_jobs FROM discovery_sources GROUP BY provider,mode ORDER BY provider,mode""",
        (now-86400,))]
    return {"registry": groups, "due_eligible": len(due(conn, 1000000, approved, now, authorized=authorized, disabled=disabled)),
            "board_catalog": {name: {"method": value[0], "reference": value[1]} for name,value in CATALOG.items()}}
