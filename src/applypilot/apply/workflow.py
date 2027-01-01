"""Application workflow. Default is read-only inspection, not submission."""
from __future__ import annotations
from contextlib import closing
import re
from pathlib import Path

import httpx

from applypilot.apply import approved_answers as answers, ledger, authority
from applypilot.apply.safe_routes import approved_route, current_posting, application_keys, route_for
from applypilot.apply.native_browser import NativeBrowser, build_plan
from applypilot.jobgetter_policy import assess, load_policy
from applypilot.materials import (root_path, initialize as initialize_materials, latest_valid,
                                  eligible_jobs, posting_hash)
from applypilot.materials_claims import load_approval, sha, canonical


def application_root():
    from applypilot.config import APP_DIR
    return APP_DIR / "jobgetter-private" / "applications"


def setup(conn):
    ledger.initialize(conn)
    initialize_materials(conn)


def safe_display(value):
    # Avoid ANSI/control injection from employer-provided job descriptions/labels.
    return "".join(c for c in str(value or "") if c in "\n\t" or (c.isprintable() and ord(c)!=127))


def job_for(conn, url):
    exact=conn.execute("SELECT * FROM jobs WHERE url=?",(url,)).fetchone()
    if exact:
        return dict(exact)
    rows=conn.execute("SELECT * FROM jobs WHERE application_url=? LIMIT 2",(url,)).fetchall()
    if len(rows)!=1:
        raise ValueError("Expected exactly one matching job; use its exact stored URL")
    return dict(rows[0])


def verify_eligibility(conn, job, material_root, answer_data, min_score=8):
    from applypilot.availability import inactive
    if inactive(conn,job) or job.get("applied_at") or job.get("apply_status") not in (None,"failed"):
        raise ValueError("Job closed or has protected application status")
    if (job.get("fit_score") or 0)<min_score or job.get("jobgetter_state") in ("reject","duplicate"):
        raise ValueError("Job below threshold or filtered")
    if not job.get("full_description"):
        raise ValueError("Missing posting description")
    policy=load_policy()
    if assess(job,policy)["state"]=="reject":
        raise ValueError("Job fails current configured constraints")
    conflict=ledger.find_conflict(conn,job)
    if conflict:
        raise ValueError(conflict)
    from applypilot import duplicates
    if duplicates.blocked(conn,job):
        raise ValueError("Duplicate identity suppressed or candidate decision recorded")
    route=approved_route(job,answer_data["approved_routes"])
    bundle=latest_valid(conn,material_root,job)
    if not bundle:
        raise ValueError("No current source-verified material bundle")
    if bundle["manifest"]["version"]==3:
        raise ValueError("Creative documents require manual application")
    return route,bundle,policy


def candidates(conn, material_root, answer_data, min_score=8, limit=30):
    setup(conn)
    result=[]
    for job in eligible_jobs(conn,min_score):
        if len(result)>=limit:
            break
        try:
            route,bundle,_=verify_eligibility(conn,job,material_root,answer_data,min_score)
            result.append({"url":job["url"],"title":job["title"],"score":job["fit_score"],
                           "status":"eligible_for_inspection","route":route.permission,"bundle":bundle["bundle_id"]})
        except Exception as exc:
            # Never expose raw exception paths, credentials or response content in reports.
            reason=str(exc) if type(exc) is ValueError else type(exc).__name__
            result.append({"url":job["url"],"title":job["title"],"score":job["fit_score"],
                           "status":"review_required","reason":reason})
    return result


def equivalent_posting(job,live):
    # Whitespace normalization only; no fuzzy guessing that a changed advert
    # is equivalent. A refreshed posting must be rescored and re-prepared.
    compact=lambda v:" ".join(str(v or "").split())
    return all(compact(job.get(k))==compact(live.get(k)) for k in ("full_description","location","salary"))


def refresh(conn, url, answer_data, client=None):
    """Explicitly refresh an exact direct job and preserve historical score/context."""
    setup(conn)
    job=job_for(conn,url)
    if job.get("applied_at") or job.get("apply_status") not in (None,"failed") or ledger.find_conflict(conn,job):
        raise ValueError("Cannot refresh an application with protected history")
    # Public posting refresh is independent of permission to submit.
    routes=[r for field in ("url","application_url") if (r:=route_for(job.get(field)))]
    if not routes or len({r.key for r in routes})!=1:
        raise ValueError("No unambiguous supported posting identity")
    route=routes[0]
    if job.get("application_url") and not route_for(job["application_url"]):
        raise ValueError("External application destination requires manual review")
    own=client is None
    client=client or httpx.Client(timeout=20,follow_redirects=False,trust_env=False)
    try:
        live,_,_=current_posting(client,route,job,allow_title_change=True)
    finally:
        if own:
            client.close()
    conn.execute("BEGIN IMMEDIATE")
    try:
        fresh=job_for(conn,job["url"])
        if posting_hash(fresh)!=posting_hash(job) or ledger.find_conflict(conn,fresh):
            raise ValueError("Job changed or became reserved")
        conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_posting_history
            (id INTEGER PRIMARY KEY, job_url TEXT, snapshot TEXT, at TEXT)""")
        conn.execute("INSERT INTO jobgetter_posting_history(job_url,snapshot,at) VALUES(?,?,?)",
                     (job["url"],canonical({k:job.get(k) for k in ("title","location","salary",
                      "full_description","application_url","fit_score","score_reasoning","scored_at","fit_basis_points","fit_provenance",
                      "tailored_resume_path","cover_letter_path","tailor_attempts","cover_attempts")}).decode(),
                      ledger.now()))
        conn.execute("""UPDATE jobs SET title=?,location=?,salary=?,full_description=?,description=?,
            application_url=?,detail_scraped_at=?,detail_error=NULL,fit_score=NULL,score_reasoning=NULL,scored_at=NULL,fit_basis_points=NULL,fit_provenance=NULL,
            tailored_resume_path=NULL,cover_letter_path=NULL,jobgetter_state=NULL,jobgetter_reason=NULL
            WHERE url=?""",(live["title"],live["location"],live["salary"],live["full_description"],
                           live["full_description"][:500],live.get("application_url") or live["url"],ledger.now(),job["url"]))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {"status":"refreshed_rescore_required","url":job["url"]}


def inspect_or_submit(conn, url, *, live_submit=False, min_score=8, headless=False,
                      material_root=None, answer_root=None, client=None, browser_factory=NativeBrowser,
                      confirm=input, display=print, stop_requested=lambda:False):
    # One per-database kernel lease across GUI, CLI and direct workflow usage.
    # Avoid holding any database transaction over a browser/network call.
    with authority.application_lock(conn):
        return _inspect_or_submit(conn,url,live_submit=live_submit,min_score=min_score,
            headless=headless,material_root=material_root,answer_root=answer_root,
            client=client,browser_factory=browser_factory,confirm=confirm,display=display,
            stop_requested=stop_requested)


def _inspect_or_submit(conn, url, *, live_submit, min_score, headless,
                      material_root, answer_root, client, browser_factory,
                      confirm, display, stop_requested):
    """One job only. No typing/upload/click in preview. Explicit confirmation
    is bound to the exact live job, approved answers and verified bundle.
    """
    setup(conn)
    material_root=Path(material_root) if material_root is not None else root_path()
    answer_root=Path(answer_root) if answer_root is not None else application_root()
    job=job_for(conn,url)
    generation=authority.status(conn)["generation"]
    if live_submit:
        authority.check_generation(conn,generation)
        authority.check_job(conn,job)
    answer_id,data=answers.load(answer_root)
    route,bundle,policy=verify_eligibility(conn,job,material_root,data,min_score)
    own=client is None
    client=client or httpx.Client(timeout=20,follow_redirects=False,trust_env=False)
    attempt=None
    submitting=False
    browser=None
    try:
        live,decision,live_hash=current_posting(client,route,job,policy)
        if not equivalent_posting(job,live):
            return {"status":"review_required","reason":"Live posting differs; refresh, rescore and prepare again","url":job["url"]}
        with browser_factory(route,headless=headless) as browser:
            snapshot=browser.inspect()
            plan=build_plan(snapshot,route,data,bundle)
            result={"url":job["url"],"title":job["title"],"route":route.permission,
                    "status":"review_required" if plan["blockers"] else "preview_ready",
                    "blockers":plan["blockers"],"policy_flags":decision["reasons"],
                    "fields":[{"label":op["label"],"kind":op["kind"]} for op in plan["operations"]],
                    "bundle_id":bundle["bundle_id"],"approval_id":answer_id}
            if not live_submit or plan["blockers"]:
                return result
            # Review the actual posting and answers locally, not in logs or cloud.
            display("\nApplication review: "+safe_display(live["title"]))
            display("Employer portal: "+route.posting_url)
            display("Location: "+safe_display(live["location"])+" | Salary: "+safe_display(live["salary"] or "not disclosed"))
            display("Live description:\n"+safe_display(live["full_description"]))
            display("Stored fit assessment (not an eligibility guarantee):\n"+safe_display(job.get("score_reasoning")))
            display("Policy flags: "+safe_display("; ".join(decision["reasons"]) or "none"))
            display("Attachments: "+safe_display(", ".join(str(p) for k,p in bundle["paths"].items() if k.endswith(".pdf"))))
            display("Approved resume text:")
            display(safe_display(bundle["paths"]["resume.txt"].read_text(encoding="utf-8")))
            display("Prepared cover letter:")
            display(safe_display(bundle["paths"]["cover.txt"].read_text(encoding="utf-8")))
            display("Review all answers before authorizing their transmission:")
            for op in plan["operations"]:
                display(safe_display(op["label"])+": "+safe_display(op.get("display",op["value"])))
            initial_inputs=authority.inputs_hash(answer_id,bundle["bundle_id"],plan,policy,min_score)
            binding=authority.new_binding(generation,job,initial_inputs)
            challenge="SUBMIT "+route.requisition
            display("Confirm that the vacancy, compensation, location, qualifications, route permissions, attachments and every answer are acceptable.")
            if confirm("Type "+challenge+" to submit once (anything else cancels): ").strip()!=challenge:
                return {**result,"status":"cancelled"}
            if stop_requested():
                return {**result,"status":"cancelled"}
            authority.check_generation(conn,generation)
            # Revalidate sources, exact posting, answers, and material bytes after the human review.
            fresh=job_for(conn,job["url"])
            fresh_id,fresh_answers=answers.load(answer_root)
            fresh_route,fresh_bundle,fresh_policy=verify_eligibility(conn,fresh,material_root,fresh_answers,min_score)
            if (fresh_id!=answer_id or fresh_route!=route or fresh_bundle["bundle_id"]!=bundle["bundle_id"]
                or posting_hash(fresh)!=posting_hash(job)):
                raise ValueError("Approved application inputs changed during review")
            _,_,again_hash=current_posting(client,route,fresh,fresh_policy)
            if again_hash!=live_hash:
                raise ValueError("Live posting changed during review")
            if authority.inputs_hash(fresh_id,fresh_bundle["bundle_id"],plan,fresh_policy,min_score)!=initial_inputs:
                raise ValueError("Application configuration changed during review")
            if stop_requested():
                return {**result,"status":"cancelled"}
            attempt=ledger.reserve(conn,fresh,bundle["bundle_id"],route.key,binding=binding)
            # Network writes remain blocked while controls are populated.
            browser.fill(plan,fresh_bundle)
            if answers.load(answer_root)[0]!=answer_id or latest_valid(conn,material_root,job_for(conn,job["url"]))["bundle_id"]!=bundle["bundle_id"]:
                raise ValueError("Approved inputs changed before submission")
            if stop_requested():
                ledger.transition(conn,attempt,"cancelled",reason="stop requested")
                return {**result,"status":"cancelled","attempt_id":attempt}
            authority.check_generation(conn,generation)
            ledger.transition(conn,attempt,"submitting")
            submitting=True
            def claim():
                if stop_requested():
                    raise ValueError("Stop requested")
                # Re-read approved files and configuration at the request boundary.
                current=job_for(conn,job["url"])
                current_id,current_answers=answers.load(answer_root)
                current_bundle=latest_valid(conn,material_root,current)
                if not current_bundle or approved_route(current,current_answers["approved_routes"])!=route:
                    raise ValueError("Approved inputs changed before POST")
                current_policy=load_policy()
                _,_,final_hash=current_posting(client,route,current,current_policy)
                if final_hash!=live_hash or stop_requested():
                    raise ValueError("Posting changed or stop requested before POST")
                digest=authority.inputs_hash(current_id,current_bundle["bundle_id"],plan,current_policy,min_score)
                authority.claim_post(conn,attempt,binding["token"],digest,route.key)
            if isinstance(browser,NativeBrowser):
                browser.authorize_post=claim
            else:
                # Internal synthetic/test control ports cannot bypass the claim.
                claim()
            confirmed=browser.submit(plan)
            receipt=getattr(browser,"observation",None)
            if confirmed:
                ledger.transition(conn,attempt,"submitted",evidence="provider_confirmation",receipt=receipt)
                return {**result,"status":"submitted","attempt_id":attempt}
            ledger.transition(conn,attempt,"uncertain",reason="no positive provider confirmation",receipt=receipt)
            return {**result,"status":"uncertain","attempt_id":attempt}
    except BaseException as exc:
        if attempt:
            try:
                observed=getattr(browser,"observation",None) if submitting else None
                # A failed success commit must not be retried as success; keep
                # the reservation uncertain even when a heading was observed.
                if observed and observed["outcome"]=="confirmed_heading":
                    observed={**observed,"outcome":"interrupted"}
                ledger.transition(conn,attempt,"uncertain" if submitting else "review_required",
                                  reason=type(exc).__name__,receipt=observed)
            except Exception:
                # A persisted reservation/submitting row still blocks duplicates.
                pass
        if isinstance(exc,(KeyboardInterrupt,SystemExit)):
            raise
        if attempt:
            return {"url":job["url"],"status":"uncertain" if submitting else "review_required",
                    "attempt_id":attempt,"reason":type(exc).__name__}
        raise
    finally:
        if own:
            client.close()
