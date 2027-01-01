"""Local GUI task controller. One operation at a time; no unattended submission."""
from __future__ import annotations
import logging
import threading
import secrets
import time
from copy import deepcopy

from applypilot import operations, operations_budget as budget
from applypilot.database import close_connection, init_db
from applypilot.config import load_search_config
from applypilot.apply import workflow


class BusyError(RuntimeError):
    pass


class Controller:
    def __init__(self):
        self.lock = threading.RLock()
        self.busy = False
        self.kind = None
        self.messages = []
        self.result = None
        self.review = None
        self.reply = None
        self.cancel = threading.Event()
        self.answer_event = threading.Event()
        self.cached = None
        self.thread = None
        self.pending_prepare = False
        self.wake = threading.Event()
        self.continuous = None

    def status(self):
        with self.lock:
            return deepcopy({"busy":self.busy,"kind":self.kind,"messages":self.messages,
                "result":self.result,"review":self.review,"snapshot":self.cached,
                "stop_requested":self.cancel.is_set(),"continuous":self.continuous})

    def note(self, message):
        with self.lock:
            self.messages = (self.messages + [str(message)[:500]])[-50:]

    def refresh(self):
        with budget.process_lock(operations.operation_root()/"operation.lock"):
            self.refresh_checkpoint()

    def refresh_checkpoint(self):
        # Daily worker owns the process lock. Refresh only after committed
        # stages/batches; short review actions use their own SQLite connection.
        with self.lock:
            conn=init_db()
            budget.initialize(conn)
            cfg=load_search_config()
            report=operations.build_report(conn,"gui",budget.day(),"snapshot",{},cfg,budget.settings(cfg))
            history=[dict(row) for row in conn.execute("""SELECT a.id,a.job_url,a.state,a.updated_at,a.evidence,j.title
                FROM jobgetter_application_attempts a LEFT JOIN jobs j ON a.job_url=j.url
                ORDER BY a.updated_at DESC LIMIT 500""")]
            legacy=[dict(row) for row in conn.execute("""SELECT url,title,applied_at,verification_confidence
                FROM jobs WHERE applied_at IS NOT NULL AND NOT EXISTS(
                SELECT 1 FROM jobgetter_application_attempts a WHERE a.job_url=jobs.url AND a.state IN ('submitted','manual_applied'))
                ORDER BY applied_at DESC LIMIT 500""")]
            decisions=[dict(row) for row in conn.execute("""SELECT d.job_url,d.decision,d.until_day,j.title
                FROM jobgetter_review_decisions d LEFT JOIN jobs j ON d.job_url=j.url
                ORDER BY d.changed_at DESC LIMIT 500""")]
            runs=[dict(row) for row in conn.execute("""SELECT id,day,started,ended,state FROM jobgetter_operation_runs
                ORDER BY started DESC LIMIT 30""")]
            from applypilot.shadow import report as shadow_report
            shadow=shadow_report(conn)
            shadow_cohorts={name:shadow_report(conn,cohort=name) for name in ("representative","promising")}
            from applypilot.shadow_repair import latest_report as latest_repair
            shadow_repair=latest_repair(conn)
            from applypilot.scoring import calibration
            from applypilot import autonomy
            from applypilot.jobgetter_policy import load_policy
            calibration_distribution=calibration.distribution(conn,load_policy(),autonomy.settings(cfg),autonomy.current_context(conn))
            calibration_report=calibration.latest_report(conn)
            with self.lock:
                self.cached={"report":report,"history":history,"legacy":legacy,"decisions":decisions,"runs":runs,
                             "settings":budget.settings(cfg),"shadow":shadow,"shadow_cohorts":shadow_cohorts,"shadow_repair":shadow_repair,"calibration_distribution":calibration_distribution,"calibration_report":calibration_report}

    def safe_checkpoint(self):
        try:
            self.refresh_checkpoint()
        except Exception as exc:
            self.note("Live refresh failed: "+type(exc).__name__)

    def start(self, kind, work, refresh=True):
        with self.lock:
            if self.busy:
                raise BusyError("An operation is already running")
            self.busy=True
            self.kind=kind
            self.messages=[]
            self.result=None
            self.review=None
            self.reply=None
            self.cancel.clear()
            self.wake.clear()
            self.continuous=None
            self.pending_prepare=False
            self.answer_event.clear()
            def execute():
                try:
                    result=work()
                    with self.lock:
                        self.result=result
                    from applypilot.diagnostics import record
                    record("controller",kind=kind,state=result.get("status") if isinstance(result,dict) else "complete")
                except Exception as exc:
                    with self.lock:
                        self.result={"status":"review_required","reason":type(exc).__name__}
                    from applypilot.diagnostics import record
                    record("controller",kind=kind,state="review_required")
                finally:
                    # Private review contents are only in memory while awaiting confirmation.
                    with self.lock:
                        self.review=None
                        self.reply=None
                    if refresh:
                        try:
                            self.refresh()
                        except Exception as exc:
                            self.note("Dashboard refresh failed: "+type(exc).__name__)
                    close_connection()
                    with self.lock:
                        prepare=(self.pending_prepare or (isinstance(self.result,dict) and self.result.get("prepare_approved") is True))
                        self.busy=False
                        if prepare and not self.cancel.is_set() and self.kind in ("daily","decision","description","regenerate"):
                            self.run_daily(materials_only=True)
            self.thread=threading.Thread(target=execute,name="jobgetter-gui-worker",daemon=False)
            self.thread.start()

    def run_daily(self,materials_only=False,scoring_only=False,discovery_only=False,continuous=False):
        def work():
            # Forward only selected scoring messages from this worker. Never
            # capture HTTP bodies, credentials, prompts or arbitrary loggers.
            owner=threading.get_ident()
            prefixes=("Evaluating jobs ","Retrying job: ","Score progress:",
                      "Scoring/provider request: ","Local model request: ",
                      "Cloud model ","Batch failed (","Single score failed (","Preparing tailored documents: ","Tailoring fell back (","Discovery ","Dice detail: ")
            controller=self
            class ProgressHandler(logging.Handler):
                def emit(self, record):
                    if record.thread==owner:
                        message=record.getMessage()
                        if message.startswith(prefixes):
                            controller.note(time.strftime("%H:%M:%S")+"  "+message)
            handler=ProgressHandler()
            loggers=[logging.getLogger(name) for name in (
                "applypilot.scoring.batch","applypilot.scoring.scorer","applypilot.jobgetter_router","applypilot.materials","applypilot.discovery.scheduler","applypilot.discovery.dice_details")]
            levels=[logger.level for logger in loggers]
            try:
                for logger in loggers:
                    logger.addHandler(handler)
                    logger.setLevel(logging.INFO)
                if continuous:
                    from applypilot.continuous import run
                    def wait(seconds):
                        signaled=self.wake.wait(seconds)
                        self.wake.clear()
                        return signaled
                    def update(status):
                        with self.lock:
                            self.continuous=status
                    return run(self.cancel.is_set,wait,self.note,self.safe_checkpoint,update)
                report,_=operations.run(notify=self.note, stop_requested=self.cancel.is_set,
                                        progress=self.safe_checkpoint,materials_only=materials_only,scoring_only=scoring_only,discovery_only=discovery_only)
                return {"status":report["state"],"run_id":report["run_id"]}
            finally:
                for logger,level in zip(loggers,levels):
                    logger.removeHandler(handler)
                    logger.setLevel(level)
        self.start("continuous" if continuous else "daily",work)

    def application(self,url,submit):
        def work():
            lines=[]
            def display(text):
                lines.append(str(text))
            def confirm(prompt):
                # Existing workflow has already displayed the live job and exact
                # answers. Bind the reply to this one pending review.
                with self.lock:
                    if self.cancel.is_set():
                        return ""
                    nonce=secrets.token_urlsafe(24)
                    self.review={"id":nonce,"lines":lines[:],"prompt":prompt,
                                 "expires_at":time.time()+180}
                self.answer_event.wait(180)
                with self.lock:
                    reply=self.reply if self.answer_event.is_set() and not self.cancel.is_set() else ""
                    self.review=None
                    self.reply=None
                    lines.clear()
                    return reply or ""
            with budget.process_lock(operations.operation_root()/"operation.lock"):
                conn=init_db()
                if self.cancel.is_set():
                    return {"status":"cancelled"}
                return workflow.inspect_or_submit(conn,url,live_submit=submit,
                    min_score=budget.settings()["min_score"],headless=True,confirm=confirm,display=display,stop_requested=self.cancel.is_set)
        self.start("application_review" if submit else "inspection",work)

    def respond(self,nonce,reply):
        with self.lock:
            if not self.review or self.review["id"]!=nonce or self.answer_event.is_set():
                raise BusyError("Review is no longer pending")
            if time.time()>=self.review["expires_at"]:
                raise BusyError("Review expired")
            self.reply=reply
            self.answer_event.set()
            self.review=None

    def stop(self):
        with self.lock:
            if self.busy:
                self.cancel.set()
                self.wake.set()
                # A submission already confirmed cannot be recalled. The ledger
                # retains the result/uncertain hold.
                if self.review:
                    self.reply=""
                    self.review=None
                    self.answer_event.set()

    def short_action(self,kind,action):
        # Only local review writes are allowed alongside the daily worker.
        # No other operation (particularly submission or source mutation) can
        # bypass the process lock. Commit each decision before acknowledging.
        with self.lock:
            if self.busy and self.kind in ("daily","continuous") and kind in ("decision","match_feedback","manual","description","document_approval","duplicate","rescore","availability","import_posting","dice_details","handoff_outcome"):
                conn=init_db()
                try:
                    result=action(conn)
                    from applypilot.diagnostics import record
                    record("decision",kind=kind,state=result.get("status") if isinstance(result,dict) else "saved")
                    if isinstance(result,dict) and result.get("prepare_approved") is True:
                        self.pending_prepare=True
                    if self.kind=="continuous":
                        self.wake.set()
                    try:
                        self.refresh_checkpoint()
                    except Exception as exc:
                        self.note("Decision saved; dashboard refresh failed: "+type(exc).__name__)
                    return result
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    close_connection()
            if kind=="duplicate" and not self.busy:
                with budget.process_lock(operations.operation_root()/"operation.lock"):
                    conn=init_db()
                    try:
                        result=action(conn)
                        self.safe_checkpoint()
                        return result
                    finally:
                        close_connection()
        def work():
            with budget.process_lock(operations.operation_root()/"operation.lock"):
                return action(init_db())
        self.start(kind,work)
