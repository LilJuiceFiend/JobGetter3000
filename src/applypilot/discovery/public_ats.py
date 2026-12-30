"""Direct, read-only employer feeds. One bounded request per public board.

Official API references:
https://docs.greenhouse.io/job-board.html
https://github.com/lever/postings-api
No credentials, browser, LLM or application endpoint is used.
"""
from datetime import datetime, timezone
from html import unescape
import logging
import re
import time

from bs4 import BeautifulSoup
import httpx

from applypilot.jobgetter_policy import assess, canonical_url, identity_keys, load_policy

log = logging.getLogger(__name__)
DEFAULT_BOARDS = (
    ("greenhouse", "mitratech"), ("greenhouse", "edmentum"),
    ("greenhouse", "netdocuments"), ("greenhouse", "centralreach"),
    ("greenhouse", "applytopopulate"), ("lever", "bhg-inc"),
    ("lever", "aerostrat"), ("greenhouse", "distantjob"),
)
ROLE = re.compile(r"\b(software|developer|programmer|full[\s-]?stack|back[\s-]?end|"
                  r"application engineer|applications engineer|integration engineer|"
                  r"technical lead|architect|devops|platform engineer|data engineer|"
                  r"systems engineer|sre|qa engineer|test engineer|engineer ii|engineer iii)\b|"
                  r"\.net\b|c#", re.I)


def plain(html):
    return BeautifulSoup(unescape(str(html or "")), "html.parser").get_text("\n", strip=True)


def normalize(provider, token, data):
    # The same conservative extraction is used during retrieval and exact live
    # verification, so a repaired salary is not immediately lost on re-fetch.
    from applypilot.shadow_repair import salary_candidate
    if provider == "greenhouse":
        rows = data["jobs"]
        for item in rows:
            job = {"url": item.get("absolute_url"), "title": item.get("title"),
                   "location": (item.get("location") or {}).get("name"),
                   "full_description": plain(item.get("content")), "salary": None,
                   "posted_at": item.get("first_published"),
                   "site": "greenhouse:" + token}
            job["salary"] = salary_candidate(job)
            yield job
    elif provider == "lever":
        for item in data:
            cat = item.get("categories") or {}
            locs = cat.get("allLocations") or [cat.get("location") or ""]
            country = item.get("country")
            location = "; ".join(str(x) for x in locs if x)
            if country:
                location += " " + country
            if item.get("workplaceType") in ("remote", "hybrid", "on-site"):
                location += " " + item["workplaceType"]
            desc = "\n".join([item.get("descriptionPlain") or plain(item.get("description"))] +
                              [str(x.get("text") or "") + "\n" + plain(x.get("content"))
                               for x in item.get("lists") or []] +
                              [item.get("additionalPlain") or ""])
            salary = None
            pay = item.get("salaryRange") or {}
            if pay.get("currency") == "USD" and pay.get("min") and pay.get("max"):
                interval = str(pay.get("interval") or "")
                if interval in ("per-year-salary", "year", "yearly", "annual"):
                    salary = f"USD{pay['min']}-USD{pay['max']}/year"
                elif interval in ("per-hour-wage", "hour", "hourly", "hr"):
                    salary = f"USD{pay['min']}-USD{pay['max']}/hour"
            job = {"url": item.get("hostedUrl"), "application_url": item.get("applyUrl"),
                   "title": item.get("text"), "location": location, "salary": salary,
                   "full_description": desc.strip(), "site": "lever:" + token, "posted_at": item.get("createdAt")}
            if salary is None:
                job["salary"] = salary_candidate(job)
            yield job


def board_endpoint(provider, token):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", token):
        raise ValueError("Invalid board token")
    if provider == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs", {"content": "true"}
    if provider == "lever":
        return f"https://api.lever.co/v0/postings/{token}", {"mode": "json", "limit": 200}
    raise ValueError("Unsupported public job feed")


def store_feed(conn, jobs, policy, *, verify_employer=False):
    from applypilot.duplicate_matcher import clean_company
    from applypilot.lifecycle import observe
    now = datetime.now(timezone.utc).isoformat()
    stats = {"new": 0, "existing": 0, "filtered": 0}
    conn.execute("BEGIN IMMEDIATE")
    try:
        keys = {}
        titles = {}
        for row in conn.execute("SELECT url, application_url, title FROM jobs"):
            titles[row["url"]]=row["title"]
            for key in identity_keys(dict(row)):
                keys.setdefault(key, row["url"])
        for job in jobs:
            url = job.get("url")
            if not canonical_url(url):
                stats["filtered"] += 1
                continue
            identities = identity_keys(job)
            desc = job.get("full_description") or ""
            full = len(desc) > 200 and not job.get("description_is_excerpt")
            matches = {keys[key] for key in identities if key in keys}
            if len(matches)==1:
                matched=next(iter(matches))
                same_title=" ".join(str(job.get("title") or "").casefold().split())==" ".join(str(titles.get(matched) or "").casefold().split())
                observe(conn,matched,job.get("posted_at"),verified=verify_employer and same_title)
            if not job.get("title") or not ROLE.search(job["title"]) or assess(job, policy)["state"] == "reject":
                stats["filtered"] += 1
                continue
            company=clean_company(job.get("company"))
            if matches:
                if len(matches)==1 and company:
                    conn.execute("UPDATE jobs SET company=? WHERE url=? AND COALESCE(company,'')=''",(company,next(iter(matches))))
                if len(matches) == 1 and full:
                    conn.execute("""UPDATE jobs SET full_description=?, description=?,
                        detail_scraped_at=?, detail_error=NULL
                        WHERE url=? AND COALESCE(full_description,'')=''
                        AND applied_at IS NULL AND apply_status IS NULL
                        AND fit_score IS NULL AND tailored_resume_path IS NULL""",
                        (desc, desc[:500], now, next(iter(matches))))
                stats["existing"] += 1
                continue
            app = job.get("application_url") or url
            if not canonical_url(app):
                app = url
            conn.execute("""INSERT INTO jobs (url,title,salary,description,location,site,strategy,
                discovered_at,full_description,application_url,detail_scraped_at,detail_error,company)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (url, job["title"], job.get("salary"), desc[:500], job.get("location"),
                 job["site"], "public_ats", now, desc if full else None,
                 app, now if full or job.get("listing_only") else None,
                 "source listing only; verify full posting manually" if job.get("listing_only") and not full else None,company))
            observe(conn,url,job.get("posted_at"),verified=verify_employer)
            titles[url]=job.get("title")
            for key in identities:
                keys[key] = url
            stats["new"] += 1
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return stats


def discover(cfg, conn, client=None, sleep=time.sleep):
    opts = cfg.get("jobgetter", {})
    configured = opts.get("public_boards")
    boards = DEFAULT_BOARDS if configured is None else [(b["provider"], b["token"]) for b in configured]
    boards = list(dict.fromkeys(boards))[:max(0, min(50, int(opts.get("max_public_boards", 12))))]
    stats = {"new": 0, "existing": 0, "filtered": 0, "errors": 0, "boards": 0}
    policy = load_policy()
    own = client is None
    client = client or httpx.Client(timeout=20, follow_redirects=False, trust_env=False)
    blocked = set()
    try:
        for provider, token in boards:
            if provider in blocked:
                continue
            try:
                url, params = board_endpoint(provider, token)
                response = client.get(url, params=params, headers={"Accept": "application/json"})
                if response.status_code in (403, 429):
                    blocked.add(provider)  # stop provider for this run; no evasion
                response.raise_for_status()
                results = store_feed(conn, normalize(provider, token, response.json()), policy, verify_employer=True)
                for key, value in results.items():
                    stats[key] += value
                stats["boards"] += 1
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                stats["errors"] += 1
                log.warning("Public board %s:%s failed (%s)", provider, token, type(exc).__name__)
            sleep(0.5)
    finally:
        if own:
            client.close()
    return stats
