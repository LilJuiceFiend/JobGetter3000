"""Pass 8.1 policy screening, never an authorization to submit.

Only narrowly recognizable posting facts are screened automatically. Ambiguous
facts remain reviewable; the existing manual queue and scores remain independent.
"""
import json
import re
import sqlite3
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal

from applypilot.materials import posting_hash
from applypilot.materials_claims import canonical, sha

VERSION = "8.1"
SCORING_VERSION = "weighted-8.1"
DEFAULTS = {
    "version": VERSION,
    "minimum_raw_fit_basis_points": 950,
    "maximum_daily_applications": 50,
    "minimum_remote_annual_salary": 110000,
    "minimum_remote_contract_hourly": 60,
    "minimum_remote_1099_hourly": 60,
    "allow_undisclosed_compensation": False,
    "prioritize_postings_under_24_hours": True,
    "max_business_trips_per_year": 2,
    "white_onsite_hourly_proposal": 65,
    "yellow_onsite_hourly_proposal": 72,
    "white_onsite_hourly_effective": None,
    "yellow_onsite_hourly_effective": None,
    "onsite_annual_salary_effective": None,
    "unattended_submission_enabled": False,
}
# Approved map corrections only; no invented metro boundaries or state colors.
MAP_CORRECTIONS = {
    "New England": "generally eligible", "Long Island": "red",
    "dense NYC metro": "red", "Philadelphia": "red", "DC metro": "red",
    "Chicago": "yellow", "Detroit": "red",
}
AMOUNT = r"(?:USD\s*|\$\s*)?(\d+(?:,\d{3})*(?:\.\d+)?)(k)?"
PAY = re.compile(rf"{AMOUNT}(?:\s*(?:-|–|—|to)\s*{AMOUNT})?\s*"
                 r"(?:(?:/|per\s+)(hour|hr|hourly|year|yr|yearly|annual)|"
                 r"(hourly|annually|annual|a year))", re.IGNORECASE)
CONTRACT = re.compile(r"\b(?:contract(?:or)?|1099|w[ -]?2 contract)\b", re.IGNORECASE)
# Explicit US-wide wording only. A bare "remote" is not a country claim.
US_SCOPE = r"(?:United States(?: of America)?|U\.?S\.?A?\.?|USA)"
REMOTE_SCOPE = r"(?:100%\s+)?(?:remote|fully remote|work from home)"
REMOTE_US = rf"{REMOTE_SCOPE}\s*(?:[-–—,:|(/]\s*|(?:in|within)\s+(?:the\s+)?|anywhere\s+(?:in|within)\s+(?:the\s+)?)?{US_SCOPE}(?!\w)"
US_REMOTE = rf"{US_SCOPE}\s*(?:[-–—,:|(/]\s*|[- ]based\s+)?{REMOTE_SCOPE}\b"
NATIONWIDE = re.compile(
    rf"(?<!\w)(?:{REMOTE_US}|{US_REMOTE}|"
    rf"anywhere (?:in|within) (?:the )?{US_SCOPE}(?!\w)|"
    r"all 50 states|nationwide (?:US|U\.S\.) remote)(?!\w)", re.IGNORECASE)
NATIONWIDE_LOCATION = re.compile(
    rf"(?:{REMOTE_US}(?:\s+only)?\s*\)?|{US_REMOTE}\s*\)?|"
    rf"{REMOTE_SCOPE}|anywhere (?:in|within) (?:the )?{US_SCOPE}|"
    r"all 50 states)", re.IGNORECASE)
ONSITE = re.compile(r"\b(?:hybrid|on[ -]?site|in[ -]office|office attendance|commut(?:e|ing)|relocat(?:e|ion))\b", re.IGNORECASE)
RESTRICTION = re.compile(
    r"\b(?:must (?:live|reside|be located|be based|work) (?:in|within)|"
    r"(?:only|eligible|approved|select|certain|following) states|"
    r"(?:states? (?:only|excluded)|not (?:available|eligible|hiring) in|"
    r"except(?:ing)?|exclud(?:e|es|ed|ing)|residency|location restrictions)|"
    r"within \d+ miles|state restrictions|restricted to|reside in|residents of|only in|"
    r"candidates (?:located|based|residing) in|(?:remote|work) (?:only )?from (?:the following|select|certain)|"
    r"not (?:accepting|considering) (?:applications|candidates) from)\b", re.IGNORECASE)


def settings(cfg=None):
    """Separate versioned YAML namespace, deliberately incapable of enabling submission."""
    cfg = cfg or {}
    opts = cfg.get("jobgetter", {}).get("autonomy", {})
    if not isinstance(opts, dict) or set(opts) - set(DEFAULTS):
        raise ValueError("Unknown autonomy settings")
    result = {**DEFAULTS, **opts}
    for key, default in DEFAULTS.items():
        value = result[key]
        if key == "version":
            if value != VERSION:
                raise ValueError("Unsupported autonomy policy version")
        elif type(default) is bool:
            if type(value) is not bool or (key == "unattended_submission_enabled" and value):
                raise ValueError("Invalid autonomy setting: " + key)
        elif default is None:
            if value is not None and (type(value) is not int or value <= 0):
                raise ValueError("Invalid autonomy setting: " + key)
        elif type(value) is not int or not 1 <= value <= 2_000_000:
            raise ValueError("Invalid autonomy setting: " + key)
    if result["minimum_raw_fit_basis_points"] > 1000 or result["maximum_daily_applications"] > 50 or result["max_business_trips_per_year"] > 2:
        raise ValueError("Autonomy limits exceed approved bounds")
    if result["allow_undisclosed_compensation"]:
        raise ValueError("Undisclosed compensation is not approved")
    return result


def compensation(job):
    """Parse an explicit USD base rate from the structured salary field only."""
    text = str(job.get("salary") or "").strip()
    if not re.match(r"^(?:USD|\$)", text, re.IGNORECASE):
        return None
    m = PAY.fullmatch(text)
    if not m:
        return None
    def amount(n, k):
        return Decimal(n.replace(",", "")) * (1000 if k else 1)
    low = amount(m[1], m[2])
    high = amount(m[3], m[4]) if m[3] else low
    unit = "hour" if (m[5] or m[6]).lower() in ("hour", "hr", "hourly") else "year"
    if not 0 < low <= high or (unit == "hour" and (m[2] or m[4] or high > 1000)) or (unit == "year" and not 10000 <= low <= high <= 2_000_000):
        return None
    # A single amount is a disclosed rate, not an implied upper/lower range.
    wording = " ".join(str(job.get(k) or "") for k in ("title", "full_description"))
    if re.search(r"\b(?:c2c|corp.to.corp|commission.only|ote|on.target earnings|up to|depending on location)\b", wording, re.IGNORECASE):
        return None
    if unit == "hour" and CONTRACT.search(wording) and not re.search(r"\b(?:not (?:a )?contract|no contract|permanent employee)\b", wording, re.IGNORECASE):
        kind = "1099" if re.search(r"\b1099\b", wording) else "contract"
    elif unit == "year" and not CONTRACT.search(wording):
        kind = "salary"
    else:
        return None
    # Conflicting monetary figures in the posting require human review. This
    # intentionally also holds unrelated dollar amounts rather than guessing.
    for amount_match in re.finditer(r"(?:USD\s*|\$\s*)(\d+(?:,\d{3})*(?:\.\d+)?)(k)?", wording, re.IGNORECASE):
        if amount(amount_match[1], amount_match[2]) not in (low, high):
            return None
    return kind, low, high


def scoring_pay(job, old_rating):
    """Correct the hourly blind spot in new weighted scoring, not legacy triage."""
    pay = compensation(job)
    if pay and pay[0] in ("contract", "1099") and pay[1] >= 60:
        return 10
    return old_rating


def policy_hash(policy):
    return sha(canonical(asdict(policy)))


def candidate_context(resume, summary, career_data, route):
    if route not in ("local", "cloud"):
        return None
    career_data = career_data or {"facts": [], "local_only": False}
    if route == "cloud" and (not summary or career_data["local_only"]):
        return None
    return sha(canonical({
        "resume": sha(resume.encode()),
        "summary": sha(summary.encode()) if route == "cloud" else None,
        "career": career_data.get("revision") or sha(canonical(career_data["facts"])),
        "local_only": career_data["local_only"], "route": route,
    }))


def current_context(conn):
    from applypilot.career import approved_snapshot
    from applypilot.config import RESUME_PATH
    from applypilot.jobgetter_router import approved_summary
    try:
        resume = RESUME_PATH.read_text(encoding="utf-8")
        career = approved_snapshot(conn)
    except (OSError, ValueError, sqlite3.Error):
        return {}
    try:
        summary = approved_summary()
    except (OSError, ValueError):
        summary = None
    return {route: candidate_context(resume, summary, career, route) for route in ("local", "cloud")}


def provenance(job, result, now):
    """Only weighted validated batch provenance can establish a precise score."""
    p = result.get("provenance")
    if "weighted_fit" not in result or "components" not in result:
        return None, None
    from applypilot.jobgetter_policy import weighted_score
    dims = result["components"]
    rounded, exact = weighted_score(dims["technical"], dims["transferable"], dims["seniority"], dims["salary"], dims["location"])
    raw = round(exact * 100)
    if result["weighted_fit"] != exact or result["score"] != (min(rounded, 3) if result["state"] == "reject" else rounded):
        raise ValueError("Inconsistent weighted score")
    if not isinstance(p, dict) or p.get("version") != SCORING_VERSION or not p.get("candidate") or p.get("posting") != posting_hash(job):
        return raw, None
    return raw, canonical({**p, "raw": raw, "score": result["score"], "scored_at": now,
                          "gaps": result["gaps"], "state": result["state"],
                          "components": dims, "model": result["model"]}).decode()


def geography(job):
    loc = str(job.get("location") or "")
    desc = str(job.get("full_description") or "")
    if ONSITE.search(loc + " " + desc):
        if re.search(r"\b(long island|new york city|nyc|brooklyn|manhattan|queens|bronx|staten island|philadelphia|washington[, ]+d\.?c\.?|dc metro|detroit)\b", loc, re.IGNORECASE):
            return "Red zone: relocation or regular on-site prohibited"
        if re.search(r"\bchicago\b", loc, re.IGNORECASE):
            return "Yellow zone: excellent transit without driving and approved compensation required"
        return "On-site/hybrid: geographic boundaries, transit and compensation require review"
    if not re.search(r"\b(?:remote|work from home)\b",loc+" "+desc,re.I) or not NATIONWIDE.search(loc + " " + desc) or RESTRICTION.search(loc + " " + desc) or (re.search(r"\b(?:only|restricted to|based in|available in|eligible in|hiring in)\b", loc, re.IGNORECASE) and not NATIONWIDE_LOCATION.fullmatch(loc.strip())):
        return "US remote eligibility at candidate residence is not established"
    # If location itself advertises remote, extra geographic qualifiers cannot
    # be silently ignored (e.g. "Remote US - California only").
    if re.search(r"\b(?:remote|work from home)\b", loc, re.IGNORECASE) and not NATIONWIDE_LOCATION.fullmatch(loc.strip()):
        return "Remote location has additional qualifiers; confirm residence eligibility"
    # Mixed remote scope, alternate territories or explicit regional metadata need review.
    if re.search(r"\b(?:Canada|Europe|EMEA|APAC|UK|India|international only)\b", loc, re.IGNORECASE):
        return "Mixed or non-US remote geography requires review"
    # Compensated travel up to twice annually is permitted in any color, but
    # reasonableness and frequency are unapproved metrics, not inferred facts.
    travel_text = re.sub(r"\bno travel required\b", "", desc, flags=re.IGNORECASE)
    if re.search(r"\b(?:travel|business trips?|site visits?)\b", travel_text, re.IGNORECASE):
        return "Verify travel frequency and reasonable compensation (maximum two annual trips)"
    return None


def valid_provenance(job, score_policy, context):
    """Validate existing assessment independently of application gates."""
    raw = job.get("fit_basis_points")
    try:
        p = json.loads(job.get("fit_provenance") or "null")
        valid = (isinstance(p, dict) and p["version"] == SCORING_VERSION
                 and type(raw) is int and 0 <= raw <= 1000 and p["raw"] == raw
                 and p["score"] == job.get("fit_score") and p["scored_at"] == job.get("scored_at")
                 and p["posting"] == posting_hash(job) and p["policy"] == policy_hash(score_policy)
                 and p["candidate"] and p["candidate"] == context.get(p["route"]))
    except (ValueError, TypeError, KeyError):
        valid = False
    if valid:
        from applypilot.jobgetter_policy import weighted_score
        try:
            d = p["components"]
            rounded, exact = weighted_score(d["technical"],d["transferable"],d["seniority"],d["salary"],d["location"])
            valid = round(exact * 100) == raw and p["score"] == (min(rounded, 3) if p["state"] == "reject" else rounded) and bool(p["model"] and p["input_sha256"])
        except (ValueError, TypeError, KeyError):
            valid = False
    return p if valid else None


def evaluate(conn, job, opts, score_policy, context):
    """Read-only advisory decision; never grant a browser or submission permission."""
    from applypilot import availability
    from applypilot.apply import ledger
    from applypilot.jobgetter_policy import assess
    from applypilot.operations_budget import day
    reasons = []
    raw = job.get("fit_basis_points")
    p = valid_provenance(job, score_policy, context)
    valid = p is not None
    if not valid:
        reasons.append("Precise fit provenance missing or stale; reassess this posting")
    else:
        if raw < opts["minimum_raw_fit_basis_points"]:
            reasons.append("Raw fit below autonomy threshold")
        if p.get("gaps") != [] or p.get("state") == "reject":
            reasons.append("Unresolved qualification gaps or disqualifier")
    if not job.get("full_description") or len(job["full_description"]) > 10000:
        reasons.append("Complete description must be reviewed within scoring context")
    if availability.inactive(conn, job) or job.get("jobgetter_state") in ("reject", "closed", "duplicate", "protected") or job.get("applied_at") or job.get("apply_status") not in (None, "failed"):
        reasons.append("Posting archived, closed, filtered or application protected")
    if assess(job, score_policy)["state"] == "reject":
        reasons.append("Existing deterministic policy rejects posting")
    if ledger.find_conflict(conn, job):
        reasons.append("Existing application or duplicate identity")
    decision = conn.execute("SELECT decision,until_day FROM jobgetter_review_decisions WHERE job_url=? AND posting_sha256=?", (job["url"], posting_hash(job))).fetchone()
    if decision and (decision[0] == "dismiss" or (decision[0] == "defer" and decision[1] > day())):
        reasons.append("Candidate dismissed or deferred posting")
    if conn.execute("SELECT 1 FROM jobgetter_rescore_requests WHERE job_url=? AND posting_sha256=?", (job["url"], posting_hash(job))).fetchone():
        reasons.append("Reassessment requested; wait for replacement")
    pay = compensation(job)
    if not pay:
        reasons.append("Compensation undisclosed, ambiguous or unsupported")
    else:
        floor = opts[{"salary": "minimum_remote_annual_salary", "contract": "minimum_remote_contract_hourly", "1099": "minimum_remote_1099_hourly"}[pay[0]]]
        if pay[1] < floor:
            reasons.append("Disclosed lower compensation bound below autonomy minimum")
    geo = geography(job)
    if geo:
        reasons.append(geo)
    # Do not treat an empty model gap list as proof of legal eligibility.
    if re.search(r"\b(?:security clearance|citizenship|citizen(?:s)? only|visa sponsorship|work authorization|licen[sc]ure|background check)\b", str(job.get("full_description") or ""), re.IGNORECASE):
        reasons.append("Mandatory/legal attestation requires review")
    if not reasons:
        from applypilot.duplicates import search, automatic_groups
        matches = search(conn, job["url"], limit=100)
        auto = automatic_groups(conn) if any(x.get("automatic_duplicate") for x in matches) else {}
        if job["url"] in auto:
            reasons.append("Exact company, role and pay duplicate suppressed")
        elif any(x["similarity"] >= 55 and "Different requisition IDs on same employer ATS" not in x["warnings"]
                 and not x.get("canonical_url") and auto.get(x["url"]) != job["url"] for x in matches):
            reasons.append("Potential duplicate requires review")
    fresh = False
    try:
        published = job.get("posted_at") or ""
        if "T" in published and opts["prioritize_postings_under_24_hours"]:
            age = (datetime.now(UTC) - datetime.fromisoformat(published)).total_seconds()
            fresh = 0 <= age < 86400
    except (ValueError, TypeError):
        pass
    return {"eligible": not reasons, "priority_under_24h": fresh, "reasons": reasons, "raw_fit_basis_points": raw if valid else None,
            "policy_version": VERSION, "policy_sha256": sha(canonical(opts)), "submission_authorized": False}


def safe_evaluate(conn, job, opts, score_policy, context):
    try:
        if opts is None:
            raise ValueError("Invalid autonomy policy")
        return evaluate(conn, job, opts, score_policy, context)
    except (ValueError, TypeError, KeyError, sqlite3.Error):
        return {"eligible": False, "reasons": ["Autonomy evidence or configuration unavailable; review required"],
                "raw_fit_basis_points": None, "policy_version": VERSION, "submission_authorized": False}


def load_settings(cfg):
    try:
        return settings(cfg)
    except (TypeError, ValueError, AttributeError):
        return None
