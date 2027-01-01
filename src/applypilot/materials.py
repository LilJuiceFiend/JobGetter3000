"""Offline, deterministic application material assembly.

The legacy tailored_resume_path and cover_letter_path remain untouched.
Pass 4 must consume only a verified bundle from this module.
"""
from __future__ import annotations
from datetime import datetime, timezone
from html import escape
import json
import logging
from pathlib import Path
import re
import time

from applypilot.materials_claims import (atomic_write, canonical, load_approval, read_json,
                                        select, sha, valid_pdf, words, BULLET)

log = logging.getLogger(__name__)
VERSION = 2


def root_path():
    from applypilot.config import APP_DIR
    return APP_DIR / "jobgetter-private" / "materials"


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_materials (
        job_url TEXT NOT NULL, bundle_id TEXT NOT NULL, approval_id TEXT NOT NULL,
        posting_sha256 TEXT NOT NULL, mode TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY(job_url,bundle_id)
    )""")
    conn.commit()


def posting_hash(job):
    return sha(canonical({key: job.get(key) for key in (
        "url", "application_url", "title", "site", "location", "salary", "full_description")}))


def compact(text):
    # PDF line wrapping/spacing differs but content must not change.
    return re.sub(r"\s+", "", text.replace("\u00ad", ""))


def html_document(text):
    # Never interpolate HTML or links from a job posting; all source text escaped.
    return """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>@page {size:letter;margin:0.6in} body {font:10.5pt Arial,sans-serif;color:#182331}
.line {white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.25}
.blank {height:0.55em} .heading {font-weight:bold;color:#203d59;margin-top:0.3em}
</style></head><body>""" + "".join(
        '<div class="blank"></div>' if not line.strip() else
        '<div class="line' + (' heading' if line.isupper() and len(line)<70 else '') +
        '">' + escape(line) + '</div>' for line in text.splitlines()
    ) + "</body></html>"


def render(text):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context(java_script_enabled=False, offline=True)
            page = context.new_page()
            page.route("**/*", lambda route: route.abort())
            page.set_content(html_document(text), wait_until="domcontentloaded", timeout=15000)
            return page.pdf(format="Letter", print_background=True)
        finally:
            browser.close()


def render_checked(text, renderer=render, page_limit=3):
    pdf = renderer(text)
    actual, pages = valid_pdf(pdf)
    if pages > page_limit or compact(actual) != compact(text):
        raise ValueError("Rendered PDF does not preserve all approved text or exceeds page limit")
    return pdf


def cover_text(job, library):
    """Fixed wording + verbatim approved bullet excerpts. No model-generated claims."""
    text = job.get("full_description") or ""
    title_terms, description_terms = words(job.get("title")), words(text)
    ranked = []
    for group in library["groups"]:
        for c in group["claims"]:
            relevance = 3*len(set(c["tags"]) & title_terms) + len(set(c["tags"]) & description_terms)
            if relevance:
                ranked.append((-relevance, c["line"], c))
    ranked.sort(key=lambda item: (item[0], item[1]))
    chosen = []
    # Quotes are complete, not paraphrased or concatenated across employers.
    for _, _, c in ranked:
        claim = BULLET.match(c["text"]).group(1)
        if len(claim) <= 420 and len(chosen) < 2:
            chosen.append((c["id"], claim))
    style = library.get("cover_style","direct")
    greeting = "Hello,\n\n" if style == "hello" else "Dear Hiring Manager,\n\n" if style == "formal" else ""
    if not chosen or style == "brief":
        return (greeting + "I'm interested in this opportunity. I've attached my resume, and I'd welcome "
                "a conversation about the role and how my experience could help your team.\n\n"
                "Thank you for your time.\n", [])
    # Preserve source wording exactly, without inventing a company-specific motivation.
    intro = "Here is an example of my work that may be relevant:" if len(chosen)==1 else "Here are a couple of examples of my work that may be relevant:"
    letter = (greeting + "I'd like to be considered for this position. " + intro + "\n\n" +
              "\n".join("- " + claim for _, claim in chosen) +
              "\n\nI'd be happy to talk through my experience and learn more about the role.\n\n"
              "Thank you for your time.\n")
    return letter, [id_ for id_, _ in chosen]

def build_bundle(root, job, approval=None, renderer=render):
    root = Path(root)
    aid, original_text, original_pdf, library = approval or load_approval(root)
    candidate, order = select(original_text, library, job)
    text, pdf, mode = original_text, original_pdf, "original"
    fallback_reason = "no approved reordering needed"
    if candidate.splitlines() != original_text.splitlines():
        try:
            base_text, base_pages = valid_pdf(original_pdf)
            if compact(base_text) != compact(original_text):
                raise ValueError("Original PDF and text do not match for safe reordering")
            pdf = render_checked(candidate, renderer, min(3, max(2, base_pages)))
            text, mode, fallback_reason = candidate, "reordered", None
        except Exception as exc:
            # No raw exception or candidate text written to logs.
            pdf = original_pdf
            fallback_reason = "render/verification failed: " + type(exc).__name__
    letter, letter_claims = cover_text(job, library)
    files = {"resume.txt": text.encode("utf-8"), "resume.pdf": pdf,
             "cover.txt": letter.encode("utf-8")}
    try:
        files["cover.pdf"] = render_checked(letter, renderer, 1)
    except Exception:
        # Cover text remains available for a form field. Do not label an
        # unavailable or unverified attachment as ready.
        pass
    manifest = {"version": VERSION, "approval_id": aid, "job_url": job["url"],
                "posting_sha256": posting_hash(job), "mode": mode,
                "fallback_reason": fallback_reason, "claim_order": order if mode == "reordered" else [],
                "cover_claim_ids": letter_claims,
                "files": {name: sha(data) for name, data in files.items()}}
    bundle_id = sha(canonical(manifest))
    path = root / "bundles" / bundle_id
    for name, data in files.items():
        atomic_write(path / name, data)
    atomic_write(path / "manifest.json", canonical(manifest))
    return bundle_id, manifest


def verify_bundle(root, job, bundle_id, approval=None):
    """Verify active approval, posting identity, immutable manifest and every file.

    This proves byte integrity and source selection, not applicant eligibility,
    an active vacancy, or approval to submit. Pass 4 must recheck all of those.
    """
    if not isinstance(bundle_id, str) or not re.fullmatch(r"[0-9a-f]{64}", bundle_id):
        raise ValueError("Invalid bundle identity")
    approval=approval or load_approval(root)
    aid, original, pdf, library = approval
    directory = Path(root) / "bundles" / bundle_id
    manifest = read_json(directory / "manifest.json")
    if (sha(canonical(manifest)) != bundle_id or manifest["version"] not in (VERSION,3)
            or manifest["approval_id"] != aid or manifest["job_url"] != job["url"]
            or manifest["posting_sha256"] != posting_hash(job)):
        raise ValueError("Stale or altered material manifest")
    names = set(manifest["files"])
    if not {"resume.pdf","resume.txt","cover.txt"} <= names <= {"resume.pdf","resume.txt","cover.txt","cover.pdf"}:
        raise ValueError("Unexpected material files")
    paths = {}
    for name, digest in manifest["files"].items():
        path = directory / name
        if not path.is_file() or sha(path.read_bytes()) != digest:
            raise ValueError("Material file missing or altered")
        paths[name] = path
    if manifest["version"]==3:
        from applypilot.creative_materials import verify
        return verify(root,job,bundle_id,approval,manifest,paths)
    # Independently reconstruct expected wording, not just self-reported hashes.
    candidate, order = select(original, library, job)
    letter, ids = cover_text(job, library)
    expected_text = candidate if manifest["mode"] == "reordered" else original
    if manifest["mode"] not in ("reordered", "original"):
        raise ValueError("Unknown resume mode")
    if paths["resume.txt"].read_bytes() != expected_text.encode("utf-8") or paths["cover.txt"].read_bytes() != letter.encode("utf-8"):
        raise ValueError("Material text differs from approved assembly")
    if manifest["cover_claim_ids"] != ids or manifest["claim_order"] != (order if manifest["mode"] == "reordered" else []):
        raise ValueError("Invalid claim provenance")
    if manifest["mode"] == "original":
        if paths["resume.pdf"].read_bytes() != pdf:
            raise ValueError("Original resume PDF was changed")
    else:
        base_text, base_pages = valid_pdf(pdf)
        actual, pages = valid_pdf(paths["resume.pdf"].read_bytes())
        if compact(base_text) != compact(original) or compact(actual) != compact(candidate) or pages > min(3, max(2, base_pages)):
            raise ValueError("Reordered PDF does not match approved text")
    if "cover.pdf" in paths:
        actual, pages = valid_pdf(paths["cover.pdf"].read_bytes())
        if compact(actual) != compact(letter) or pages != 1:
            raise ValueError("Cover PDF does not match approved text")
    return {"bundle_id": bundle_id, "manifest": manifest, "paths": paths}


def eligible_jobs(conn, min_score=8, manual_approval=None, *, review_candidate=None, include_resolved_for_counts=False):
    # Old prepared files are not approval. Re-evaluate state without discarding
    # legacy history; applied, in-progress, and duplicate jobs remain excluded.
    from applypilot.jobgetter_policy import assess, load_policy, identity_keys
    from applypilot.availability import inactive
    policy = load_policy()
    rows = [dict(row) for row in conn.execute("""SELECT * FROM jobs ORDER BY
        CASE WHEN applied_at IS NOT NULL OR apply_status IN ('applied','in_progress') THEN 0 ELSE 1 END,
        fit_score DESC, discovered_at, url""")]
    from applypilot import duplicates
    identity=duplicates.index(conn,rows)
    suppressed=identity.suppressed()
    seen = set()
    for job in rows:
        if job["url"] in suppressed or (not include_resolved_for_counts and identity.blocked(job["url"])):
            continue
        if inactive(conn,job):
            continue
        keys = identity_keys(job)
        protected = job.get("applied_at") or job.get("apply_status") in ("applied","in_progress")
        if protected:
            seen.update(keys)
            continue
        if job.get("apply_status") not in (None, "failed") or not job.get("full_description"):
            continue
        if ((job.get("fit_score") or 0) < min_score and not (manual_approval and manual_approval(job)) and not (review_candidate and review_candidate(job))) or assess(job, policy)["state"] == "reject":
            continue
        if keys & seen or job.get("jobgetter_state") in ("reject","duplicate"):
            continue
        seen.update(keys)
        yield job


def latest_valid(conn, root, job, approval=None):
    approval = approval or load_approval(root)
    row = conn.execute("""SELECT bundle_id FROM jobgetter_materials
        WHERE job_url=? AND approval_id=? AND posting_sha256=?
        ORDER BY created_at DESC,bundle_id DESC LIMIT 1""",
        (job["url"], approval[0], posting_hash(job))).fetchone()
    if not row:
        return None
    bundle=verify_bundle(root,job,row[0],approval)
    if bundle["manifest"]["version"]==3:
        from applypilot.creative_materials import current_facts
        if not current_facts(conn,bundle["manifest"]):
            raise ValueError("Career evidence changed; prepare again")
    return bundle


def run_materials(min_score=8, limit=20, conn=None, root=None, renderer=render, job_filter=None, manual_approval=None, stop_requested=lambda:False, progress=lambda:None, creative=False):
    from applypilot.database import init_db
    conn = conn if conn is not None else init_db()
    root = Path(root) if root is not None else root_path()
    initialize(conn)
    approval = load_approval(root)
    started = time.monotonic()
    stats = {"approved": 0, "failed": 0, "errors": 0, "existing": 0, "fallback": 0}
    attempted = 0
    career_data=None
    if creative:
        from applypilot.career import approved_snapshot
        career_data=approved_snapshot(conn)
        from applypilot import material_requests
        material_requests.initialize(conn)
        stats["creative"]=stats["creative_failed"]=0
    jobs=eligible_jobs(conn,min_score,manual_approval=manual_approval)
    if job_filter is not None:
        from applypilot import preferences
        model=preferences.load(conn)
        jobs=sorted(jobs,key=lambda job:-preferences.rank(job,model)["priority"])
    for job in jobs:
        if stop_requested():
            break
        if job_filter is not None and not job_filter(job):
            continue
        if limit > 0 and attempted >= limit:
            break
        request=material_requests.pending(conn,job) if creative else None
        existing=None
        try:
            existing = latest_valid(conn, root, job, approval)
            if existing and request is None:
                stats["existing"] += 1
                continue
        except (OSError, ValueError, KeyError, TypeError):
            # Regenerate from current approved sources, never trust broken files.
            pass
        attempted += 1
        try:
            bid=manifest=None
            if creative:
                from applypilot.creative_materials import generate
                from applypilot.jobgetter_router import make_router
                router=None
                try:
                    router=make_router()
                    import httpx
                    router.http.timeout=httpx.Timeout(180,connect=5)
                    router.stop_requested=stop_requested
                    log.info("Preparing tailored documents: %s",str(job.get("title") or "")[:120])
                    bid,manifest=generate(root,job,approval,career_data,renderer,router,request or "")
                    stats["creative"]+=1
                except Exception as exc:
                    stats["creative_failed"]+=1
                    log.warning("Tailoring fell back (%s)",type(exc).__name__)
                    if stop_requested():
                        break
                    if existing:
                        stats["failed"]+=1
                        material_requests.clear(conn,job)
                        conn.commit()
                        progress()
                        continue
                finally:
                    if router is not None:
                        router.close()
            if stop_requested():
                break
            if bid is None:
                bid, manifest = build_bundle(root, job, approval, renderer)
            verify_bundle(root, job, bid, approval)
            # Recheck after rendering under a short write transaction. A local
            # rejection or changed posting must not publish stale materials.
            conn.execute("BEGIN IMMEDIATE")
            current=conn.execute("SELECT * FROM jobs WHERE url=?",(job["url"],)).fetchone()
            from applypilot.availability import inactive
            from applypilot import duplicates
            if not current or duplicates.blocked(conn,dict(current)) or inactive(conn,dict(current)) or posting_hash(dict(current))!=posting_hash(job) or (job_filter and not job_filter(dict(current))):
                conn.rollback()
                stats["failed"]+=1
                progress()
                continue
            conn.execute("""INSERT OR IGNORE INTO jobgetter_materials
                (job_url,bundle_id,approval_id,posting_sha256,mode,created_at) VALUES(?,?,?,?,?,?)""",
                (job["url"], bid, approval[0], posting_hash(job), manifest["mode"],
                 datetime.now(timezone.utc).isoformat()))
            if creative:
                material_requests.clear(conn,job)
            conn.commit()
            stats["approved"] += 1
            stats["fallback"] += int(manifest["mode"] == "original")
        except Exception as exc:
            conn.rollback()
            stats["errors"] += 1
            log.warning("Material assembly failed (%s)", type(exc).__name__)
        progress()
    stats["elapsed"] = round(time.monotonic()-started,2)
    log.info("Material assembly: %s", stats)
    return stats


def audit_materials(conn=None, root=None, min_score=7):
    from applypilot.database import init_db
    conn = conn if conn is not None else init_db()
    root = Path(root) if root is not None else root_path()
    initialize(conn)
    approval = load_approval(root)
    counts = {"generated":0, "verified":0, "missing":0, "errors":0, "cover_pdf":0}
    for job in eligible_jobs(conn, min_score):
        try:
            bundle = latest_valid(conn, root, job, approval)
            if bundle:
                counts["verified"] += 1
                counts["generated"] += 1
                counts["cover_pdf"] += int("cover.pdf" in bundle["paths"])
            else:
                counts["missing"] += 1
        except Exception:
            counts["errors"] += 1
    return counts
