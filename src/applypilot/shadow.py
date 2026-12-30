"""Pass 8.6: advisory, local evidence; no submission authority or quota charges."""
from collections import Counter, defaultdict, deque
from dataclasses import asdict
from datetime import UTC, datetime
import json
import secrets
from pathlib import Path

import httpx

from applypilot import autonomy, duplicates, lifecycle
from applypilot.apply import approved_answers, authority, ledger, workflow
from applypilot.apply.native_browser import NativeBrowser, build_plan
from applypilot.apply.provider_qualification import describe
from applypilot.apply.safe_routes import approved_route, current_posting
from applypilot.materials import latest_valid, root_path
from applypilot.materials_claims import canonical, sha

VERSION = 3
TARGET = 100
COHORTS = {"representative", "promising"}
BULK_REASONS = {"Raw fit below autonomy threshold", "Disclosed lower compensation bound below autonomy minimum",
                "Posting archived, closed, filtered or application protected", "Existing application or duplicate identity",
                "Complete description must be reviewed within scoring context",
                "Precise fit provenance missing or stale; reassess this posting"}
VERDICTS = {"agree", "hard_gate_violation", "missed_eligible", "plan_problem", "unresolved"}


def initialize(conn):
    # Additive tables only. Neither shadow rows nor feedback are application history.
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_shadow_runs (
        id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT,
        state TEXT NOT NULL, evidence_class TEXT NOT NULL, mode TEXT NOT NULL,
        inventory_count INTEGER NOT NULL, distinct_count INTEGER NOT NULL,
        sample_count INTEGER NOT NULL, policy_sha256 TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_shadow_cases (
        id TEXT PRIMARY KEY, run_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
        job_url TEXT NOT NULL, job_sha256 TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
        evidence_json TEXT NOT NULL, UNIQUE(run_id,ordinal))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS jobgetter_shadow_feedback (
        id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, verdict TEXT NOT NULL,
        at TEXT NOT NULL, evidence_sha256 TEXT NOT NULL)""")
    for table, name, declaration in (
            ("jobgetter_shadow_runs", "cohort", "TEXT NOT NULL DEFAULT 'representative'"),
            ("jobgetter_shadow_runs", "selection_json", "TEXT"),
            ("jobgetter_shadow_feedback", "method", "TEXT NOT NULL DEFAULT 'individual'")):
        if name not in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
    conn.commit()


def _now():
    return datetime.now(UTC).isoformat()


def _sample(conn, jobs, opts, limit, cohort="representative", *, cfg=None, policy=None, diagnostics=None, context=None):
    """One representative per connected exact identity group; balance provider
    and likely eligibility strata, favor verified publication freshness within
    each. This is a purposive sample, not a random population estimate.
    """
    from applypilot import investigation as inv
    identities, automatic, links = inv.identity_groups(conn,jobs)
    ranks = {}
    def rank(job):
        if job["url"] in ranks:
            return ranks[job["url"]]
        posted = job.get("posted_at") or ""
        dt = lifecycle.parse(posted)
        recent = bool(dt and "T" in str(posted) and
                      0 <= (datetime.now(UTC) - dt).total_seconds() < 86400)
        ranks[job["url"]] = (job["url"] in automatic or job.get("jobgetter_state") == "duplicate",
                not (opts and opts["prioritize_postings_under_24_hours"] and recent),
                -(job.get("fit_basis_points") or 0),
                -(lifecycle.parse(job.get("posted_at") or job.get("discovered_at")) or
                  datetime(1970, 1, 1, tzinfo=UTC)).timestamp(), job["url"])
        return ranks[job["url"]]
    groups = {}
    for job in jobs:
        key = identities[job["url"]]
        if key not in groups or rank(job) < rank(groups[key]):
            groups[key] = job
    if cohort == "promising":
        from applypilot.jobgetter_policy import load_policy, assess
        policy=policy or load_policy()
        opts=opts or autonomy.DEFAULTS
        cfg=cfg or {}
        funnel=inv.Funnel(list(groups.values()),distinct=len(groups),opts=opts,policy=policy,context=context)
        ranked=[]
        for job in groups.values():
            reason=inv.active_reason(conn,job,automatic,links)
            if reason:
                funnel.exclude(reason,job)
                continue
            funnel.mark_active(job)
            plausible,high,priority=inv.relevant(job,cfg,policy,funnel.now)
            if plausible:
                funnel.relevant+=1
            freshness=inv.freshness(job,funnel.now)
            if assess(job,policy)["state"]=="reject":
                funnel.exclude("deterministic_policy_reject",job)
            elif not plausible and not inv.bootstrap(job):
                funnel.exclude("historical_score_without_high_fit_hint",job)
            elif freshness not in inv.RECENT and not high:
                funnel.exclude("older_or_undated_without_high_fit",job)
            else:
                funnel.bootstrap_runnable+=int(inv.bootstrap(job))
                ranked.append((inv.rank(job,high,priority,opts,funnel.now,hinted=plausible),job,freshness))
        recent_runnable=any(fresh in inv.RECENT for _,_,fresh in ranked)
        selected=[]
        for _,job,fresh in sorted(ranked,key=lambda item:item[0]):
            if recent_runnable and fresh not in inv.RECENT:
                funnel.exclude("older_active_fallback_not_needed",job)
            elif len(selected)>=limit:
                funnel.exclude("bounded_sample_limit",job)
            else:
                selected.append(job)
                funnel.bootstrap_selected+=int(inv.bootstrap(job))
        if diagnostics is not None:
            diagnostics.update(funnel.finish(selected,unit="distinct_identity_representatives"))
            diagnostics["older_active_fallback_used"]=bool(selected and not recent_runnable)
            diagnostics["stored_listing_rows"]=len(jobs)
        return selected, len(groups)
    strata = defaultdict(deque)
    for job in sorted(groups.values(), key=rank):
        provider = describe(job)["provider"] or "unknown"
        protected = (job.get("applied_at") or job.get("apply_status") not in (None, "failed")
                     or job.get("archived_at") or job.get("jobgetter_state") in
                     ("reject", "closed", "duplicate", "protected"))
        likely = "protected" if protected else (
            "high_fit" if (job.get("fit_basis_points") or 0) >= 950 else "other_fit")
        strata[(provider, likely)].append(job)
    # Round robin prevents a single provider or high-score stratum dominating.
    order = sorted(strata, key=lambda k: rank(strata[k][0]))
    selected = []
    while order and len(selected) < limit:
        for key in list(order):
            selected.append(strata[key].popleft())
            if not strata[key]:
                order.remove(key)
            if len(selected) == limit:
                break
    return selected, len(groups)


class ShadowBrowser(NativeBrowser):
    """Exact GET of one permitted form only. Never execute page JS, fill or POST."""

    def _intercept(self, routed):
        request = routed.request
        if request.method.upper() not in ("GET", "HEAD") or request.url != self.route.form_url:
            routed.abort()
            return
        # Parent can only receive this GET/HEAD; its redirect rejection remains.
        super()._intercept(routed)

    def fill(self, *_):
        raise RuntimeError("Shadow inspection cannot fill fields or upload files")

    def submit(self, *_):
        raise RuntimeError("Shadow inspection cannot submit")


def _inspect(job, route, answers, bundle, policy):
    """No use of inspect_or_submit, reservation, confirmation, or browser fill.
    Only the exact public API and exact form GET; no caller-supplied URLs.
    """
    with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
        live, _, digest = current_posting(client, route, job, policy)
    if not workflow.equivalent_posting(job, live):
        return {"state": "posting_changed", "live_posting_sha256": digest}
    with ShadowBrowser(route, headless=True) as browser:
        plan = build_plan(browser.inspect(), route, answers, bundle)
    # Persist only coverage, not arbitrary labels, selected answers, filenames,
    # raw DOM, or an answer-derived reusable application plan.
    kinds = Counter(op["kind"] for op in plan["operations"])
    # Fixed categories only, never raw employer labels embedded in blockers.
    def category(reason):
        if reason.startswith(("Unanswered field", "No exact approved option")):
            return "missing_approved_answer"
        if reason.startswith("Sensitive or attestation"):
            return "sensitive_or_attestation"
        if reason.startswith(("Login, CAPTCHA", "Embedded frame")):
            return "challenge_or_embedded"
        if reason.startswith(("Unsupported form destination", "Exactly one", "Unrecognized submit")):
            return "unsupported_form"
        if reason.startswith(("No verified supported upload", "No recognized resume")):
            return "unsupported_upload"
        return "unsupported_control"
    blockers = Counter(category(r) for r in plan["blockers"])
    return {"state": "form_review_required" if plan["blockers"] else "form_plan_ready",
            "live_posting_sha256": digest, "form_sha256": plan.get("fingerprint"),
            "field_counts": dict(kinds), "blocker_count": len(plan["blockers"]),
            "blocker_categories": dict(blockers)}


def _evidence(conn, job, opts, policy, context, answer_id, answers, material_root, inspect_forms):
    assessment = autonomy.safe_evaluate(conn, job, opts, policy, context)
    provider = describe(job, answers["approved_routes"] if answers else ())
    conflict = bool(ledger.find_conflict(conn, job))
    # Independently fence protected identity even if the advisory evaluator regresses.
    from applypilot.shadow_repair import compensation_evidence
    from applypilot.investigation import freshness as investigation_freshness
    evidence = {"version": VERSION, "investigation_freshness":investigation_freshness(job), "compensation_evidence": compensation_evidence(job), "eligible": assessment["eligible"],
                "reasons": assessment["reasons"], "raw_fit_basis_points": assessment["raw_fit_basis_points"],
                "priority_under_24h": bool(assessment.get("priority_under_24h")),
                "freshness": lifecycle.freshness(job)["bucket"], "provider": provider["provider"] or "unknown",
                "route_status": provider["status"], "permission": provider["permission"],
                "identity_conflict": conflict, "submission_authorized": False}
    if conflict or not assessment["eligible"]:
        evidence["state"] = "screening_held"
        return evidence
    if provider["status"] != "fixture_covered":
        evidence["state"] = "manual_provider"
        return evidence
    if not answers or provider["permission"] != "recorded":
        evidence["state"] = "route_or_answers_required"
        return evidence
    try:
        route = approved_route(job, answers["approved_routes"])
        bundle = latest_valid(conn, material_root, job)
    except (ValueError, OSError):
        bundle = None
    if not bundle or bundle["manifest"]["version"] == 3:
        evidence["state"] = "verified_materials_required"
        return evidence
    evidence.update({"answer_approval_sha256": answer_id, "bundle_id": bundle["bundle_id"]})
    if not inspect_forms:
        evidence["state"] = "local_plan_uninspected"
        return evidence
    try:
        evidence.update(_inspect(job, route, answers, bundle, policy))
    except Exception:
        # Restriction, timeout, malformed response, unsupported browser, etc.
        # Never log remote exception text, URLs, answers or HTML.
        evidence["state"] = "inspection_unavailable"
    return evidence


def run(conn, cfg=None, *, limit=TARGET, inspect_forms=False, permission_confirmed=False,
        material_root=None, answer_root=None, stop_requested=lambda:False, notify=lambda _:None,
        evidence_class="local_inventory", cohort="representative"):
    """Opt-in batch; only shadow tables are written after normal schema setup."""
    if not isinstance(cohort,str) or cohort not in COHORTS:
        raise ValueError("Invalid shadow cohort")
    if type(limit) is not int or not 1 <= limit <= TARGET:
        raise ValueError("Shadow sample size must be 1–100")
    if type(inspect_forms) is not bool or (inspect_forms and permission_confirmed is not True):
        raise ValueError("Confirm permitted automated read-only access before inspection")
    if evidence_class not in ("local_inventory", "synthetic"):
        raise ValueError("Invalid shadow evidence class")
    from applypilot.config import load_search_config
    from applypilot.jobgetter_policy import load_policy
    from applypilot.operations_review import initialize as review_initialize
    cfg = load_search_config() if cfg is None else cfg
    opts = autonomy.settings(cfg)
    policy = load_policy()
    workflow.setup(conn)
    review_initialize(conn)
    initialize(conn)
    context = autonomy.current_context(conn)
    material_root = Path(material_root or root_path())
    answer_root = Path(answer_root or workflow.application_root())
    try:
        answer_id, answers = approved_answers.load(answer_root)
    except (ValueError, OSError):
        answer_id, answers = None, None
    jobs = [dict(r) for r in conn.execute("SELECT * FROM jobs")]
    diagnostics={}
    selected, distinct = _sample(conn, jobs, opts, limit, cohort,cfg=cfg,policy=policy,diagnostics=diagnostics,context=context)
    run_id = secrets.token_hex(16)
    policy_hash = sha(canonical({"autonomy": opts, "score_policy": asdict(policy), "candidate": context}))
    conn.execute("INSERT INTO jobgetter_shadow_runs (id,started_at,ended_at,state,evidence_class,mode,inventory_count,distinct_count,sample_count,policy_sha256,cohort,selection_json) VALUES (?,?,NULL,'running',?,?,?,?,?,?,?,?)",
                 (run_id, _now(), evidence_class, "inspect" if inspect_forms else "local",
                  len(jobs), distinct, len(selected), policy_hash, cohort, json.dumps(diagnostics) if diagnostics else None))
    conn.commit()
    state = "complete" if selected else "no_work"
    if not selected:
        notify("No cases selected: inspect the selection funnel" if diagnostics else "No stored identities available for this trial")
    deferred_providers = set()
    try:
        for i, sampled in enumerate(selected, 1):
            if stop_requested():
                state = "stopped"
                break
            row = conn.execute("SELECT * FROM jobs WHERE url=?", (sampled["url"],)).fetchone()
            if row is None:
                continue
            job = dict(row)
            before = authority.job_hash(job)
            # Do not inspect a changed requisition selected from an earlier
            # inventory snapshot; preserve its hold rather than counting twice.
            provider = describe(job)["provider"]
            permission_current = False
            if inspect_forms and answers:
                try:
                    permission_current = approved_answers.load(answer_root)[0] == answer_id
                except (ValueError, OSError):
                    pass
            evidence = _evidence(conn, job, opts, policy, context, answer_id, answers, material_root,
                                 inspect_forms and permission_current and provider not in deferred_providers
                                 and before == authority.job_hash(sampled))
            if evidence["state"] == "inspection_unavailable":
                # A restriction or outage stops further attempts to this provider
                # this run, without retry, alternate credentials or evasion.
                deferred_providers.add(provider)
            elif inspect_forms and evidence["state"] == "local_plan_uninspected":
                if not permission_current:
                    evidence["state"] = "permissions_changed"
                elif provider in deferred_providers:
                    evidence["state"] = "inspection_deferred_provider"
            # A changed score/posting invalidates the observed plan. Never replace
            # the current job or its decisions with our historical snapshot.
            row = conn.execute("SELECT * FROM jobs WHERE url=?", (job["url"],)).fetchone()
            current = dict(row) if row else None
            if (before != authority.job_hash(sampled) or not current or before != authority.job_hash(current)
                    or (not evidence["identity_conflict"] and ledger.find_conflict(conn, current))
                    or (evidence["eligible"] and not autonomy.safe_evaluate(conn, current, opts, policy, context)["eligible"])):
                evidence["state"] = "inputs_changed"
                evidence["eligible"] = False
                evidence["reasons"].append("Inputs changed during shadow observation; reassess")
            blob = canonical(evidence)
            conn.execute("INSERT INTO jobgetter_shadow_cases VALUES (?,?,?,?,?,?,?)",
                         (secrets.token_hex(16), run_id, i, job["url"], before, sha(blob), blob.decode()))
            conn.commit()
            notify(f"Shadow cases recorded: {i}/{len(selected)}")
    except BaseException:
        state = "interrupted"
        raise
    finally:
        conn.execute("UPDATE jobgetter_shadow_runs SET state=?,ended_at=? WHERE id=?", (state, _now(), run_id))
        conn.commit()
    return report(conn, run_id)["metrics"] | {"status": state, "run_id": run_id,
            **({"reason":"no_candidates_after_exclusions" if diagnostics else "inventory_empty"} if not selected else {})}


def review(conn, case_id, expected_sha, verdict):
    initialize(conn)
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise ValueError("Choose a shadow verdict")
    row = conn.execute("SELECT * FROM jobgetter_shadow_cases WHERE id=?", (case_id,)).fetchone()
    if not row or row["evidence_sha256"] != expected_sha:
        raise ValueError("Shadow evidence changed or missing")
    evidence = json.loads(row["evidence_json"])
    job = conn.execute("SELECT * FROM jobs WHERE url=?", (row["job_url"],)).fetchone()
    if verdict != "unresolved" and (not job or authority.job_hash(dict(job)) != row["job_sha256"]):
        raise ValueError("Stored posting or assessment changed; mark unresolved and rerun")
    if (verdict == "hard_gate_violation" and not evidence["eligible"]) or (
            verdict == "missed_eligible" and evidence["eligible"]):
        raise ValueError("Verdict conflicts with recorded screening decision")
    # Append-only feedback; user may correct an earlier review without erasing it.
    conn.execute("INSERT INTO jobgetter_shadow_feedback(case_id,verdict,at,evidence_sha256) VALUES (?,?,?,?)",
                 (case_id, verdict, _now(), expected_sha))
    conn.commit()
    return {"status": "shadow_feedback_saved"}


def review_bulk(conn, run_id, reason, items, confirmed, cfg=None):
    """Append explicit grouped held-case attestations atomically, never count
    them as independent qualification reviews or overwrite existing verdicts."""
    if confirmed is not True or not isinstance(reason,str) or reason not in BULK_REASONS or not isinstance(items,list) or not 1 <= len(items) <= TARGET:
        raise ValueError("Select and confirm a deterministic hold group")
    if any(not isinstance(x,dict) or set(x)!={"case_id","evidence_sha256"} or not all(isinstance(v,str) for v in x.values()) for x in items):
        raise ValueError("Invalid bulk evidence selection")
    if len({x["case_id"] for x in items}) != len(items):
        raise ValueError("Duplicate case selection")
    from applypilot.config import load_search_config
    from applypilot.jobgetter_policy import load_policy
    cfg = load_search_config() if cfg is None else cfg
    opts, policy, context = autonomy.settings(cfg), load_policy(), autonomy.current_context(conn)
    initialize(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        for item in items:
            row = conn.execute("SELECT * FROM jobgetter_shadow_cases WHERE id=? AND run_id=?", (item["case_id"],run_id)).fetchone()
            if not row or row["evidence_sha256"] != item["evidence_sha256"]:
                raise ValueError("Shadow evidence changed or missing")
            evidence = json.loads(row["evidence_json"])
            if evidence["eligible"] or evidence["state"]!="screening_held" or reason not in evidence["reasons"]:
                raise ValueError("Case is not in the selected deterministic hold group")
            if conn.execute("SELECT 1 FROM jobgetter_shadow_feedback WHERE case_id=?", (row["id"],)).fetchone():
                raise ValueError("Case already reviewed; refresh selection")
            job = conn.execute("SELECT * FROM jobs WHERE url=?", (row["job_url"],)).fetchone()
            if not job or authority.job_hash(dict(job)) != row["job_sha256"] or reason not in autonomy.safe_evaluate(conn,dict(job),opts,policy,context)["reasons"]:
                raise ValueError("Posting, assessment or hold changed; rerun")
            conn.execute("INSERT INTO jobgetter_shadow_feedback(case_id,verdict,at,evidence_sha256,method) VALUES (?,'agree',?,?,'bulk')",
                         (row["id"],_now(),row["evidence_sha256"]))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {"status":"shadow_bulk_feedback_saved","count":len(items)}


def report(conn, run_id=None, cohort=None):
    """Historical evidence, not a release decision or a current authorization."""
    initialize(conn)
    history = [dict(r) for r in conn.execute("SELECT * FROM jobgetter_shadow_runs ORDER BY started_at DESC LIMIT 20")]
    run_row = (conn.execute("SELECT * FROM jobgetter_shadow_runs WHERE id=?", (run_id,)).fetchone()
               if run_id else (conn.execute("SELECT * FROM jobgetter_shadow_runs WHERE cohort=? ORDER BY started_at DESC LIMIT 1",(cohort,)).fetchone() if cohort else (history[0] if history else None)))
    cases = []
    if run_row:
        run_row = dict(run_row)
        for row in conn.execute("""SELECT c.*, j.title,
                (SELECT verdict FROM jobgetter_shadow_feedback f WHERE f.case_id=c.id
                 AND f.evidence_sha256=c.evidence_sha256 ORDER BY f.id DESC LIMIT 1) AS verdict,
                (SELECT method FROM jobgetter_shadow_feedback f WHERE f.case_id=c.id
                 AND f.evidence_sha256=c.evidence_sha256 ORDER BY f.id DESC LIMIT 1) AS review_method
                FROM jobgetter_shadow_cases c LEFT JOIN jobs j ON j.url=c.job_url
                WHERE c.run_id=? ORDER BY ordinal""", (run_row["id"],)):
            e = json.loads(row["evidence_json"])
            cases.append({"id": row["id"], "url": row["job_url"], "title": row["title"],
                          "evidence_sha256": row["evidence_sha256"], "verdict": row["verdict"], "review_method":row["review_method"], **e})
    statuses = Counter(c["state"] for c in cases)
    verdicts = Counter(c["verdict"] or "unreviewed" for c in cases)
    by_provider = defaultdict(Counter)
    for c in cases:
        by_provider[c["provider"]]["sampled"] += 1
        by_provider[c["provider"]][c["state"]] += 1
        if c["eligible"]:
            by_provider[c["provider"]]["screen_eligible"] += 1
    reviewed = sum(v for k, v in verdicts.items() if k not in ("unresolved", "unreviewed"))
    real = bool(run_row and run_row["evidence_class"] == "local_inventory")
    bulk = sum(c["review_method"]=="bulk" for c in cases)
    independent = reviewed - bulk
    representative = bool(run_row and run_row["cohort"]=="representative")
    reviewed_eligible = sum(c["eligible"] and c["verdict"] in ("agree","hard_gate_violation") for c in cases)
    reviewed_held = sum(not c["eligible"] and c["review_method"]=="individual" and c["verdict"] in ("agree","missed_eligible") for c in cases)
    metrics = {"target": TARGET, "recorded": len(cases), "reviewed": reviewed,
               "qualification_reviewed": independent if real and representative else 0,
               "bulk_reviewed":bulk, "independent_reviewed":independent,
               "compensation_evidence_counts":dict(Counter(c.get("compensation_evidence","not_recorded_in_legacy_trial") for c in cases)),
               "reviewed_target_met": bool(real and representative and run_row["state"] == "complete" and independent >= TARGET),
               "reviewed_eligible_gate_decisions": reviewed_eligible,
               "eligible_gate_validation": "reviewed" if reviewed_eligible else "not_measured",
               "reviewed_held_gate_decisions":reviewed_held,
               "missed_eligible_rate": verdicts["missed_eligible"]/reviewed_held if reviewed_held else None,
               "hard_gate_violation_rate": (verdicts["hard_gate_violation"] / reviewed_eligible
                                              if reviewed_eligible else None),
               "screen_eligible": sum(c["eligible"] for c in cases),
               "fully_inspected_plans": statuses["form_plan_ready"],
               "fresh_under_24h": sum(c["priority_under_24h"] for c in cases),
               "identity_holds": sum(c["identity_conflict"] for c in cases),
               "identity_false_eligible": sum(c["identity_conflict"] and c["eligible"] for c in cases),
               "hard_gate_violations_reviewed": verdicts["hard_gate_violation"],
               "missed_eligible_reviewed": verdicts["missed_eligible"],
               "plan_problems_reviewed": verdicts["plan_problem"],
               "unresolved": verdicts["unresolved"] + verdicts["unreviewed"],
               "status_counts": dict(statuses), "verdict_counts": dict(verdicts),
               "freshness_counts": dict(Counter(c["freshness"] for c in cases)),
               "withhold_reasons": dict(Counter(r for c in cases for r in c["reasons"])),
               "by_provider": {k: dict(v) for k, v in sorted(by_provider.items())},
               "form_blocker_categories": dict(Counter(category for c in cases
                   for category, count in c.get("blocker_categories", {}).items() for _ in range(count))),
               "unattended_enabled": False, "release_authorized": False}
    selection=json.loads(run_row["selection_json"]) if run_row and run_row.get("selection_json") else None
    return {"run": run_row, "history": history, "metrics": metrics, "cases": cases,"selection":selection}
