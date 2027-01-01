"""Private, loopback-only JobGetter GUI. No remote deployment or CORS."""
from __future__ import annotations
import argparse
import hashlib
import secrets
import socket
import threading
import time
import webbrowser
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
import yaml

from applypilot import operations, operations_budget as budget, operations_review as review, preferences
from applypilot.apply import approved_answers, authority, ledger, workflow
from applypilot.config import load_env, load_profile, load_search_config, SEARCH_CONFIG_PATH, RESUME_PATH, RESUME_PDF_PATH
from applypilot.jobgetter_router import enabled
from applypilot.materials import root_path, latest_valid
from applypilot.materials_claims import atomic_write, sha, snapshot, load_approval
from applypilot.gui_controller import Controller, BusyError

ASSETS=Path(__file__).parent/"gui_static"
MAX_BODY=256_000


def config_revision():
    return sha(SEARCH_CONFIG_PATH.read_bytes() if SEARCH_CONFIG_PATH.exists() else b"")


def save_settings(values,revision):
    if config_revision()!=revision:
        raise ValueError("Search configuration changed; reload settings")
    if not isinstance(values,dict) or set(values)!=set(budget.DEFAULTS):
        raise ValueError("Expected complete operating settings")
    cfg=load_search_config() or {}
    cfg.setdefault("jobgetter",{})["operations"]=values
    budget.settings(cfg)
    old=SEARCH_CONFIG_PATH.read_bytes() if SEARCH_CONFIG_PATH.exists() else None
    # Preserve a content-addressed backup of the exact original YAML.
    if old is not None:
        atomic_write(operations.operation_root()/"config-backups"/(sha(old)+".yaml"),old)
    if config_revision()!=revision:
        raise ValueError("Search configuration changed; reload settings")
    atomic_write(SEARCH_CONFIG_PATH,yaml.safe_dump(cfg,sort_keys=False,allow_unicode=True).encode("utf-8"))
    return {"status":"saved"}


def create_app(token,port,controller=None):
    ctl=controller or Controller()
    origin=f"http://127.0.0.1:{port}"
    host=f"127.0.0.1:{port}"
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    app.state.controller=ctl

    @app.middleware("http")
    async def guard(request:Request,call_next):
        if request.headers.get("host")!=host:
            return JSONResponse({"error":"Invalid local host"},status_code=403)
        if request.url.path.startswith("/api/"):
            supplied=request.headers.get("x-jobgetter-session","")
            if not secrets.compare_digest(supplied.encode(),token.encode()):
                return JSONResponse({"error":"Private session required"},status_code=401)
            if request.method not in ("GET","HEAD"):
                if request.headers.get("origin")!=origin or request.headers.get("sec-fetch-site") not in (None,"same-origin"):
                    return JSONResponse({"error":"Invalid request origin"},status_code=403)
                if request.headers.get("content-type","").split(";")[0]!="application/json":
                    return JSONResponse({"error":"JSON required"},status_code=415)
                try:
                    size=int(request.headers.get("content-length","-1"))
                except ValueError:
                    size=-1
                if not 0<=size<=MAX_BODY:
                    return JSONResponse({"error":"Invalid body size"},status_code=413)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Content-Security-Policy"]="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        return response

    @app.exception_handler(BusyError)
    async def busy_handler(req,exc):
        return JSONResponse({"error":"Operation busy or review expired"},status_code=409)

    @app.exception_handler(ValueError)
    async def validation_handler(req,exc):
        return JSONResponse({"error":"Invalid or stale input; refresh and review"},status_code=400)

    @app.get("/")
    def index():
        return FileResponse(ASSETS/"index.html",media_type="text/html")

    @app.get("/assets/app.js")
    def javascript():
        return FileResponse(ASSETS/"app.js",media_type="application/javascript")

    @app.get("/assets/style.css")
    def css():
        return FileResponse(ASSETS/"style.css",media_type="text/css")

    @app.get("/api/status")
    def status():
        return ctl.status()

    @app.get("/api/diagnostic-bundle")
    def diagnostic_bundle():
        from applypilot.diagnostics import bundle
        data=bundle(ctl.status().get("snapshot"),load_search_config() or {})
        return Response(data,media_type="application/zip",headers={"Content-Disposition":'attachment; filename="jobgetter-diagnostics.zip"'})

    @app.post("/api/refresh")
    def refresh(body:dict):
        ctl.start("refresh",ctl.refresh,refresh=False)
        return {"status":"started"}

    @app.post("/api/run")
    def run(body:dict):
        if body.get("continuous") is True:
            if any(body.get(k) is True for k in ("materials_only","scoring_only","discovery_only")):
                raise ValueError("Choose one run mode")
            ctl.run_daily(continuous=True)
        elif body.get("materials_only") is True:
            ctl.run_daily(materials_only=True)
        elif body.get("scoring_only") is True:
            ctl.run_daily(scoring_only=True)
        elif body.get("discovery_only") is True:
            ctl.run_daily(discovery_only=True)
        else:
            ctl.run_daily()
        return {"status":"started"}

    @app.post("/api/stop")
    def stop(body:dict):
        ctl.stop()
        return {"status":"stop_requested"}

    @app.get("/api/submission-control")
    def submission_control():
        from applypilot.database import init_db, close_connection
        conn=init_db()
        try:
            authority.initialize(conn)
            conn.commit()
            return authority.status(conn)
        finally:
            close_connection()

    @app.post("/api/submission-control")
    def change_submission_control(body:dict):
        from applypilot.database import init_db, close_connection
        if type(body.get("paused")) is not bool or body.get("confirmed") is not True:
            raise ValueError("Confirm the submission control change")
        # Intentionally bypass the general operation lock: usable during a review.
        conn=init_db()
        try:
            return authority.set_paused(conn,body["paused"],body.get("generation"))
        finally:
            close_connection()

    @app.post("/api/shadow-run")
    def shadow_run(body:dict):
        from applypilot import shadow
        from applypilot.database import init_db
        if set(body) - {"limit","inspect_forms","permission_confirmed","cohort"}:
            raise ValueError("Unknown shadow run option")
        limit=body.get("limit",shadow.TARGET)
        inspect=body.get("inspect_forms",False)
        cohort=body.get("cohort","representative")
        if not isinstance(cohort,str) or cohort not in shadow.COHORTS:
            raise ValueError("Invalid shadow cohort")
        if type(limit) is not int or not 1<=limit<=shadow.TARGET or type(inspect) is not bool or (
                inspect and body.get("permission_confirmed") is not True):
            raise ValueError("Invalid shadow run options")
        def work():
            with budget.process_lock(operations.operation_root()/"operation.lock"):
                return shadow.run(init_db(),limit=limit,inspect_forms=inspect,cohort=cohort,
                    permission_confirmed=body.get("permission_confirmed") is True,
                    stop_requested=ctl.cancel.is_set,notify=ctl.note)
        ctl.start("shadow",work)
        return {"status":"started"}

    @app.post("/api/shadow-repair")
    def shadow_repair(body:dict):
        from applypilot import shadow_repair
        if set(body)!={"limit","confirmed"} or body["confirmed"] is not True or type(body["limit"]) is not int or not 1<=body["limit"]<=shadow_repair.MAX_REPAIR:
            raise ValueError("Confirm bounded evidence repair (1–25 per stage)")
        ctl.start("shadow_repair",lambda:shadow_repair.run(limit=body["limit"],
            notify=ctl.note,stop_requested=ctl.cancel.is_set,progress=ctl.safe_checkpoint))
        return {"status":"started"}

    @app.post("/api/legacy-reassessment")
    def legacy_reassessment(body:dict):
        from applypilot import shadow_repair
        if set(body)!={"limit","confirmed"} or body["confirmed"] is not True or type(body["limit"]) is not int or not 1<=body["limit"]<=25:
            raise ValueError("Confirm legacy reassessment (1–25)")
        ctl.start("shadow_repair",lambda:shadow_repair.run(limit=body["limit"],legacy_only=True,
            notify=ctl.note,stop_requested=ctl.cancel.is_set,progress=ctl.safe_checkpoint))
        return {"status":"started"}

    @app.post("/api/scoring-calibration")
    def scoring_calibration(body:dict):
        from applypilot.scoring import calibration
        if set(body)!={"limit","confirmed"} or body["confirmed"] is not True or type(body["limit"]) is not int or not 2<=body["limit"]<=calibration.MAX_PAIRS:
            raise ValueError("Confirm paired calibration (2–10 cases)")
        ctl.start("scoring_calibration",lambda:calibration.run(limit=body["limit"],confirmed=True,
            notify=ctl.note,stop_requested=ctl.cancel.is_set,progress=ctl.safe_checkpoint))
        return {"status":"started"}

    @app.post("/api/shadow-bulk-feedback")
    def shadow_bulk_feedback(body:dict):
        from applypilot import shadow
        if (set(body)!={"run_id","reason","items","confirmed"} or not isinstance(body["run_id"],str)
                or not isinstance(body["reason"],str) or body["reason"] not in shadow.BULK_REASONS
                or body["confirmed"] is not True or not isinstance(body["items"],list)
                or not 1<=len(body["items"])<=shadow.TARGET or any(
                    not isinstance(x,dict) or set(x)!={"case_id","evidence_sha256"} or not all(isinstance(v,str) for v in x.values())
                    for x in body["items"])):
            raise ValueError("Invalid bulk feedback")
        return ctl.short_action("shadow_feedback",lambda conn:shadow.review_bulk(
            conn,body["run_id"],body["reason"],body["items"],body["confirmed"])) or {"status":"started"}

    @app.post("/api/shadow-feedback")
    def shadow_feedback(body:dict):
        from applypilot import shadow
        if set(body)!={"case_id","evidence_sha256","verdict"} or not all(isinstance(v,str) for v in body.values()):
            raise ValueError("Invalid shadow feedback")
        return ctl.short_action("shadow_feedback",lambda conn:shadow.review(
            conn,body["case_id"],body["evidence_sha256"],body["verdict"])) or {"status":"started"}

    @app.post("/api/application")
    def application(body:dict):
        url=body.get("url")
        if not isinstance(url,str) or not url or len(url)>4000 or type(body.get("submit")) is not bool:
            raise ValueError()
        ctl.application(url,body["submit"])
        return {"status":"started"}

    @app.post("/api/refresh-posting")
    def refresh_posting(body:dict):
        url=body.get("url")
        if not isinstance(url,str) or not url or len(url)>4000 or body.get("confirmed") is not True:
            raise ValueError()
        def action(conn):
            # Refresh is a public GET, not authorization to fill or submit.
            return workflow.refresh(conn,url,{})
        ctl.short_action("refresh_posting",action)
        return {"status":"started"}

    @app.post("/api/confirm")
    def confirm(body:dict):
        nonce,reply=body.get("id"),body.get("reply")
        if not isinstance(nonce,str) or not isinstance(reply,str) or len(reply)>200:
            raise ValueError()
        ctl.respond(nonce,reply)
        return {"status":"recorded"}

    @app.post("/api/rescore")
    def rescore(body:dict):
        from applypilot.scoring.review_requests import request
        def action(conn):
            request(conn,body["url"],body.get("posting_hash"))
            return {"status":"reassessment_queued"}
        return ctl.short_action("rescore",action) or {"status":"started"}

    @app.post("/api/duplicate-search")
    def duplicate_search(body:dict):
        from applypilot.database import get_connection
        from applypilot import duplicates
        return {"jobs":duplicates.search(get_connection(),body["url"],body.get("term"))}

    @app.post("/api/duplicate")
    def duplicate(body:dict):
        from applypilot import duplicates
        if body.get("confirmed") is not True:
            raise ValueError("Confirm the exact duplicate")
        def action(conn):
            if body.get("restore") is True:
                duplicates.restore(conn,body["url"],body["target"])
            else:
                duplicates.mark(conn,body["url"],body["target"],body.get("posting_hash"),body.get("target_hash"))
            return {"status":"duplicate_restored" if body.get("restore") else "duplicate_linked"}
        return ctl.short_action("duplicate",action) or {"status":"started"}

    @app.post("/api/review-choice")
    def review_choice(body:dict):
        from applypilot import purpose
        from applypilot.jobgetter_policy import load_policy
        if (set(body)!={"url","posting_hash","choice"} or not isinstance(body["url"],str)
                or not isinstance(body["posting_hash"],str) or len(body["posting_hash"])!=64
                or body["choice"] not in ("yes","later")):
            raise ValueError("Invalid review choice")
        return ctl.short_action("decision",lambda conn:purpose.choice(conn,body["url"],body["posting_hash"],
            body["choice"],budget.settings()["min_score"],load_policy())) or {"status":"started"}

    @app.post("/api/decision")
    def decision(body:dict):
        def action(conn):
            review.decide(conn,body["url"],body["decision"],body.get("until"),body.get("posting_hash"))
            return {"status":"saved","prepare_approved":body["decision"]=="approve" and bool(workflow.job_for(conn,body["url"]).get("full_description"))}
        return ctl.short_action("decision",action) or {"status":"started"}

    @app.post("/api/dice-details")
    def dice_details_request(body:dict):
        from applypilot.discovery import dice_details
        if body.get("confirmed") is not True or not isinstance(body.get("url"),str) or len(body["url"])>4000:
            raise ValueError("Select a specific Dice posting")
        def action(conn):
            dice_details.request(conn,body["url"],body.get("posting_hash"))
            return {"status":"dice_details_queued"}
        return ctl.short_action("dice_details",action) or {"status":"started"}

    @app.post("/api/description")
    def description(body:dict):
        text=body.get("description")
        if not isinstance(text,str) or not 80<=len(text.strip())<=60000:
            raise ValueError("Provide a useful full posting description")
        def action(conn):
            from applypilot.materials import posting_hash
            workflow.setup(conn)
            review.initialize(conn)
            job=workflow.job_for(conn,body["url"])
            if job.get("full_description") or posting_hash(job)!=body.get("posting_hash"):
                raise ValueError("Posting changed or already has a description")
            if ledger.find_conflict(conn,job):
                raise ValueError("Posting is protected")
            was_approved=review.approved(conn,job)
            updated=conn.execute("""UPDATE jobs SET full_description=?, fit_score=NULL, score_reasoning=NULL, fit_basis_points=NULL, fit_provenance=NULL,
                scored_at=NULL WHERE url=? AND COALESCE(full_description,'')='' AND applied_at IS NULL
                AND COALESCE(apply_status,'') NOT IN ('applied','in_progress')""",(text.strip(),job["url"]))
            if updated.rowcount!=1:
                raise ValueError("Posting changed")
            conn.commit()
            # Only an explicit approval of the newly supplied text can
            # create an approval for this new posting version.
            approve=body.get("approve") is True
            if approve:
                current=workflow.job_for(conn,body["url"])
                review.decide(conn,body["url"],"approve",expected_hash=posting_hash(current))
            return {"status":"description_saved","previous_approval_invalidated":was_approved,"prepare_approved":approve}
        return ctl.short_action("description",action) or {"status":"started"}

    @app.post("/api/document-approval")
    def document_approval(body:dict):
        if body.get("confirmed") is not True:
            raise ValueError("Review documents first")
        def action(conn):
            review.approve_documents(conn,body["url"],body.get("posting_hash"),body.get("bundle_id"))
            return {"status":"documents_approved"}
        return ctl.short_action("document_approval",action) or {"status":"started"}

    @app.post("/api/match-feedback")
    def match_feedback(body:dict):
        url=body.get("url")
        if not isinstance(url,str) or not url or len(url)>4000:
            raise ValueError()
        def action(conn):
            job=workflow.job_for(conn,url)
            from applypilot.adaptive_feedback import save
            save(conn,job,body.get("rating"),body.get("note",""),body.get("posting_hash"),
                 body.get("reasons",[]),reject=body.get("reject") is True)
            return {"status":"feedback_saved"}
        return ctl.short_action("match_feedback",action) or {"status":"started"}

    @app.post("/api/manual")
    def manual(body:dict):
        if body.get("confirmed") is not True:
            raise ValueError()
        def action(conn):
            workflow.setup(conn)
            job=workflow.job_for(conn,body["url"])
            bid=body.get("used_bundle_id")
            if bid is not None:
                from applypilot import handoff
                from applypilot.materials import posting_hash
                if body.get("posting_hash")!=posting_hash(job):
                    raise ValueError("Posting changed")
                bundle=handoff.exact_bundle(conn,root_path(),job,bid)
                if not review.documents_approved(conn,job,bundle):
                    raise ValueError("Document approval required")
            return {"status":"manual_applied","attempt_id":ledger.manual_applied(conn,job,used_bundle_id=bid)}
        return ctl.short_action("manual",action) or {"status":"started"}

    @app.post("/api/reconcile")
    def reconcile(body:dict):
        if body.get("confirmed") is not True or body.get("outcome") not in ("applied","not-submitted"):
            raise ValueError()
        def action(conn):
            ledger.initialize(conn)
            ledger.transition(conn,body["id"],"manual_applied" if body["outcome"]=="applied" else "confirmed_not_submitted",
                reason="user reconciled outcome",evidence="user_attestation")
            return {"status":"reconciled"}
        ctl.short_action("reconcile",action)
        return {"status":"started"}

    @app.post("/api/recover")
    def recover(body:dict):
        if body.get("confirmed") is not True:
            raise ValueError()
        def action(conn):
            ledger.initialize(conn)
            return {"status":"recovered","count":ledger.recover(conn)}
        ctl.short_action("recover",action)
        return {"status":"started"}

    @app.get("/api/discovery-controls")
    def discovery_controls():
        from applypilot.discovery import controls
        from applypilot.database import init_db,close_connection
        conn=init_db()
        try:
            return {"revision":config_revision(),**controls.status(conn,load_search_config() or {})}
        finally:
            close_connection()

    @app.post("/api/discovery-controls")
    def discovery_controls_write(body:dict):
        from applypilot.discovery import controls
        with ctl.lock:
            if ctl.busy:
                raise BusyError("Finish or stop the current run first")
            with budget.process_lock(operations.operation_root()/"operation.lock"):
                rev=body.get("revision")
                if rev!=config_revision():
                    raise ValueError("Search configuration changed")
                cfg=load_search_config() or {}
                from applypilot.discovery import expansion
                action=body.get("action","jobspy")
                if action=="jobspy":
                    controls.configure(cfg,body.get("source"),body.get("enabled"),body.get("basis",""),body.get("confirmed"))
                elif body.get("confirmed") is not True:
                    raise ValueError("Confirm the configuration change")
                elif action=="register_employer":
                    expansion.registration(cfg,body.get("url"),body.get("name",""),True,body.get("basis",""))
                elif action=="revoke_employer":
                    expansion.revoke(cfg,body.get("provider"),body.get("token"))
                elif action=="toggle_feed":
                    expansion.toggle_board(cfg,body.get("source"),body.get("enabled"))
                elif action=="queries":
                    expansion.save_queries(cfg,body.get("queries"))
                else:
                    raise ValueError("Unknown discovery configuration action")
                old=SEARCH_CONFIG_PATH.read_bytes() if SEARCH_CONFIG_PATH.exists() else None
                if old is not None:
                    atomic_write(operations.operation_root()/"config-backups"/(sha(old)+".yaml"),old)
                if rev!=config_revision():
                    raise ValueError("Search configuration changed")
                atomic_write(SEARCH_CONFIG_PATH,yaml.safe_dump(cfg,sort_keys=False,allow_unicode=True).encode("utf-8"))
        return {"status":"saved"}

    @app.post("/api/import-posting")
    def import_posting(body:dict):
        from applypilot.discovery import controls
        def action(conn):
            stats=controls.import_posting(conn,body)
            return {"status":"posting_imported" if stats["new"] else "already_known" if stats["existing"] else "filtered_by_policy",**stats}
        return ctl.short_action("import_posting",action) or {"status":"started"}

    @app.get("/api/career")
    def career_read():
        from applypilot import career
        from applypilot.database import get_connection
        return career.snapshot(get_connection())

    @app.post("/api/career-history")
    def career_history(body:dict):
        from applypilot import career
        from applypilot.database import get_connection
        return {"revisions":career.history(get_connection(),body.get("id"))}

    @app.post("/api/career")
    def career_write(body:dict):
        from applypilot import career
        from applypilot.database import get_connection
        from applypilot.materials import root_path
        # A short synchronous local edit; no async acknowledgement before commit.
        # Freeze source edits during all workers, so scoring sees one snapshot.
        with ctl.lock:
            if ctl.busy:
                raise BusyError("Stop or finish the active run before changing career facts")
            with budget.process_lock(operations.operation_root()/"operation.lock"):
                conn=get_connection()
                action=body.get("action")
                if action=="import":
                    result={"added":career.import_resume(conn,root_path())}
                elif action=="mode":
                    career.set_mode(conn,body.get("local_only"),body.get("revision"))
                    result={}
                elif action in ("draft","approve","retire"):
                    if action in ("approve","retire") and body.get("confirmed") is not True:
                        raise ValueError("Confirm this exact fact revision")
                    result=career.save(conn,body.get("content"),body.get("id"),body.get("expected_revision"),
                                       approve=action=="approve",retire=action=="retire")
                else:
                    raise ValueError("Unknown career action")
                return {"result":result,**career.snapshot(conn)}

    @app.get("/api/settings")
    def settings():
        from applypilot import autonomy
        return {"values":budget.settings(),"revision":config_revision(),"maxima":budget.MAXIMA,
                "autonomy":autonomy.load_settings(load_search_config())}

    @app.post("/api/settings")
    def settings_write(body:dict):
        ctl.short_action("settings",lambda conn:save_settings(body["values"],body["revision"]))
        return {"status":"started"}

    @app.get("/api/answers")
    def answer_data():
        try:
            ident,data=approved_answers.load(workflow.application_root())
            return {"data":data,"approved":True,"id":ident}
        except (OSError,ValueError,KeyError):
            try:
                return {"data":approved_answers.draft(load_profile()),"approved":False}
            except FileNotFoundError:
                return {"data":{"version":1,"facts":{},"approved_routes":[],"job_answers":{}},"approved":False}

    @app.post("/api/answers")
    def approve_answers(body:dict):
        if body.get("confirmed") is not True:
            raise ValueError()
        ctl.short_action("answers",lambda conn:{"status":"approved","id":approved_answers.approve(
            workflow.application_root(),body["data"])})
        return {"status":"started"}

    @app.get("/api/source")
    def source():
        if not RESUME_PATH.is_file() or not RESUME_PDF_PATH.is_file():
            return {"available":False}
        text,pdf=RESUME_PATH.read_bytes(),RESUME_PDF_PATH.read_bytes()
        if len(text)>100_000 or len(pdf)>20_000_000:
            raise ValueError()
        try:
            ident,*_=load_approval(root_path())
        except Exception:
            ident=None
        return {"available":True,"text":text.decode("utf-8-sig"),"text_hash":sha(text),
                "pdf_hash":sha(pdf),"active_approval":ident}

    @app.get("/api/source-pdf")
    def source_pdf():
        if not RESUME_PDF_PATH.is_file() or RESUME_PDF_PATH.stat().st_size>20_000_000:
            raise HTTPException(404)
        return Response(RESUME_PDF_PATH.read_bytes(),media_type="application/pdf",
                        headers={"Content-Disposition":"attachment; filename=original-resume.pdf"})

    @app.post("/api/source")
    def approve_source(body:dict):
        if body.get("confirmed") is not True:
            raise ValueError()
        def action(conn):
            if sha(RESUME_PATH.read_bytes())!=body["text_hash"] or sha(RESUME_PDF_PATH.read_bytes())!=body["pdf_hash"]:
                raise ValueError("Source files changed")
            ident=snapshot(root_path(),RESUME_PATH,RESUME_PDF_PATH,cover_style=body.get("style","direct"),
                           expected_hashes=(body["text_hash"],body["pdf_hash"]))
            return {"status":"approved","id":ident}
        ctl.short_action("source",action)
        return {"status":"started"}

    @app.post("/api/availability")
    def availability_write(body:dict):
        from applypilot import availability,lifecycle,listing_verification
        from applypilot.materials import posting_hash
        command=body.get("action")
        if body.get("confirmed") is not True or command not in ("close","reopen","expire","revalidate","confirm_active"):
            raise ValueError("Confirm availability")
        def action(conn):
            if command in ("close","reopen"):
                availability.set_closed(conn,body["url"],body.get("posting_hash"),restore=command=="reopen")
                return {"status":"posting_reopened" if command=="reopen" else "posting_closed"}
            conn.execute("BEGIN IMMEDIATE")
            try:
                job=workflow.job_for(conn,body["url"])
                if posting_hash(job)!=body.get("posting_hash"):
                    raise ValueError("Posting changed; review again")
                if command=="expire":
                    lifecycle.archive(conn,job)
                    status="posting_archived"
                elif command=="revalidate":
                    status=listing_verification.request(conn,job,load_search_config() or {})
                else:
                    if availability.closed(conn,job):
                        raise ValueError("Reopen confirmed-closed postings separately")
                    lifecycle.mark_active(conn,job["url"],budget.stamp(),manual=True,seen=False)
                    status="posting_confirmed_active"
                conn.commit()
                return {"status":status}
            except BaseException:
                conn.rollback()
                raise
        return ctl.short_action("availability",action) or {"status":"started"}

    @app.post("/api/regenerate")
    def regenerate(body:dict):
        from applypilot import material_requests,availability
        from applypilot.materials import posting_hash
        if body.get("confirmed") is not True:
            raise ValueError("Confirm document regeneration")
        def action(conn):
            workflow.setup(conn)
            review.initialize(conn)
            job=workflow.job_for(conn,body["url"])
            if availability.inactive(conn,job) or posting_hash(job)!=body.get("posting_hash") or ledger.find_conflict(conn,job):
                raise ValueError("Job closed, changed or protected")
            if not job.get("full_description") or job.get("jobgetter_state") in ("reject","duplicate","closed"):
                raise ValueError("Posting is not eligible")
            guidance=body.get("guidance","")
            if not isinstance(guidance,str) or len(guidance)>1000:
                raise ValueError("Invalid guidance")
            review.decide(conn,job["url"],"approve",expected_hash=posting_hash(job))
            material_requests.request(conn,job,guidance)
            return {"status":"regeneration_queued","prepare_approved":True}
        return ctl.short_action("regenerate",action) or {"status":"started"}

    @app.post("/api/material-folder")
    def material_folder(body:dict):
        from applypilot.database import get_connection
        from applypilot.materials import root_path
        from applypilot import handoff
        from applypilot.jobgetter_policy import load_policy
        conn=get_connection()
        job=workflow.job_for(conn,body["url"])
        with ctl.lock:
            path,_,_=handoff.workspace(conn,root_path(),job,body.get("bundle_id"),workflow.application_root(),load_policy())
            return {"status":handoff.open_folder(path),"path":str(path)}

    @app.post("/api/begin-application")
    def begin_application(body:dict):
        from applypilot.database import get_connection
        from applypilot.materials import root_path
        from applypilot import handoff
        from applypilot.jobgetter_policy import load_policy
        if body.get("confirmed") is not True:
            raise ValueError("Confirm manual application start")
        with ctl.lock:
            conn=get_connection()
            workflow.setup(conn)
            review.initialize(conn)
            job=workflow.job_for(conn,body["url"])
            result=handoff.begin(conn,root_path(),job,body.get("posting_hash"),body.get("bundle_id"),workflow.application_root(),load_policy())
            ctl.safe_checkpoint()
            return result

    @app.post("/api/application-reference")
    def application_reference(body:dict):
        from applypilot.database import get_connection
        from applypilot import handoff
        from applypilot.jobgetter_policy import load_policy
        from applypilot.materials import posting_hash
        conn=get_connection()
        job=workflow.job_for(conn,body["url"])
        if body.get("posting_hash")!=posting_hash(job):
            raise ValueError("Posting changed")
        return {"answers":handoff.reference(job,workflow.application_root(),load_policy())}

    @app.post("/api/handoff-outcome")
    def handoff_outcome(body:dict):
        from applypilot import handoff
        if body.get("confirmed") is not True or body.get("outcome") not in ("blocked","interview_requested","employer_rejected","offer_received","employer_response"):
            raise ValueError("Confirm application outcome")
        def action(conn):
            workflow.setup(conn)
            review.initialize(conn)
            job=workflow.job_for(conn,body["url"])
            handoff.record(conn,job,body.get("posting_hash"),body["outcome"],body.get("note",""))
            return {"status":body["outcome"]}
        return ctl.short_action("handoff_outcome",action) or {"status":"started"}

    @app.post("/api/job-detail")
    def job_detail(body:dict):
        # Read-only request; use independent connection and do not create
        # arbitrary file paths from input.
        from applypilot.database import get_connection
        conn=get_connection()
        job=workflow.job_for(conn,body["url"])
        from applypilot.materials import posting_hash
        result={k:job.get(k) for k in ("url","title","location","salary","full_description","score_reasoning","description")}
        result["posting_hash"]=posting_hash(job)
        from applypilot import autonomy
        from applypilot.jobgetter_policy import load_policy
        result["autonomy"]=autonomy.safe_evaluate(conn,job,autonomy.load_settings(load_search_config()),load_policy(),autonomy.current_context(conn))
        from applypilot.discovery.quality import similar
        result["possible_duplicates"]=similar(conn,job)
        from applypilot import duplicates
        result["identity_disposition"]=duplicates.decision(conn,job)
        result["shared_description"]=duplicates.shared_description(conn,job)
        from applypilot import preferences
        result["identity_feedback"]=preferences.load(conn)[0].get(job["url"])
        from applypilot.duplicate_matcher import employer
        result["company"],result["company_basis"]=employer(job)
        result["discovered_at"]=job.get("discovered_at")
        try:
            bundle=latest_valid(conn,root_path(),job)
            if bundle:
                result["bundle_id"]=bundle["bundle_id"]
                result["available_files"]=[name for name in ("resume.pdf","cover.pdf","cover.txt") if name in bundle["paths"]]
                result["material_mode"]=bundle["manifest"]["mode"]
                if bundle["manifest"]["version"]==3:
                    from applypilot.creative_materials import evidence_for
                    from applypilot.materials_claims import load_approval
                    _,original,_,_=load_approval(root_path())
                    result["provenance"]={"plan":bundle["manifest"]["plan"],"evidence":evidence_for(original,bundle["manifest"]["career_facts"])[1]}
                result["resume"]=bundle["paths"]["resume.txt"].read_text(encoding="utf-8")
                result["cover"]=bundle["paths"]["cover.txt"].read_text(encoding="utf-8")
        except Exception:
            pass
        return result

    @app.post("/api/material-file")
    def material_file(body:dict):
        # Private manual handoff, not submission. Resolve only a named file
        # in the exact current verified bundle for this stored posting.
        from applypilot.database import get_connection
        name=body.get("name")
        if name not in ("resume.pdf","cover.pdf","cover.txt"):
            raise ValueError("Unsupported attachment")
        conn=get_connection()
        job=workflow.job_for(conn,body["url"])
        try:
            bundle=latest_valid(conn,root_path(),job)
            if not bundle or bundle["bundle_id"]!=body.get("bundle_id") or name not in bundle["paths"]:
                raise ValueError("Attachment is unavailable or stale")
            data=bundle["paths"][name].read_bytes()
            if sha(data)!=bundle["manifest"]["files"][name]:
                raise ValueError("Attachment changed after verification")
        except (OSError,KeyError,TypeError,ValueError):
            raise ValueError("Attachment is unavailable or stale") from None
        return Response(data,media_type="application/pdf" if name.endswith(".pdf") else "text/plain",
                        headers={"Content-Disposition":f'attachment; filename="{name}"'})

    return app


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser",action="store_true")
    args=parser.parse_args()
    load_env()
    if not enabled():
        parser.error("Set JOBGETTER_ROUTING=1")
    import uvicorn
    token=secrets.token_urlsafe(32)
    # Bind before selecting the port; no check-then-bind race.
    sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    sock.bind(("127.0.0.1",0))
    sock.listen(128)
    port=sock.getsockname()[1]
    ctl=Controller()
    app=create_app(token,port,ctl)
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,access_log=False,
        proxy_headers=False,server_header=False,log_level="warning"))
    url=f"http://127.0.0.1:{port}/#session={token}"
    def open_when_ready():
        for _ in range(200):
            if server.started:
                if not args.no_browser:
                    webbrowser.open(url)
                return
            time.sleep(.05)
    print("JobGetter3000 local interface. Close this terminal to stop the server.")
    print("Private launch URL (do not share): "+url)
    threading.Thread(target=open_when_ready,daemon=True).start()
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        print("Shutdown requested. Stopping background work at a safe boundary.")
    finally:
        ctl.stop()
        if ctl.thread:
            ctl.thread.join()
        sock.close()
        print("JobGetter3000 closed.")


if __name__=="__main__":
    main()
