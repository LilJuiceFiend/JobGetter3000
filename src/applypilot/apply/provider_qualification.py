"""Pass 8.5 capability inventory, not a submission authority.

Only exact routes supported by safe_routes can be fixture-covered. Recognition
of another ATS or a discovery board is informational and grants no access.
"""
from applypilot.apply.safe_routes import approved_route, https_parts, route_for

VERSION = 1
FIXTURE_VARIANTS = {
    "greenhouse": ("canonical_native", "legacy_alias_native"),
    "lever": ("us_native",),
    "lever_eu": ("eu_native",),
}
LABELS = {"greenhouse": "Greenhouse", "lever": "Lever US", "lever_eu": "Lever EU",
          "workday": "Workday", "icims": "iCIMS", "bamboohr": "BambooHR",
          "ashby": "Ashby", "smartrecruiters": "SmartRecruiters",
          "linkedin": "LinkedIn", "indeed": "Indeed", "dice": "Dice", "monster": "Monster"}
# These are host-family hints only, never application endpoints.
MANUAL_DOMAINS = {
    "myworkdayjobs.com": "workday", "myworkdaysite.com": "workday",
    "icims.com": "icims", "bamboohr.com": "bamboohr",
    "jobs.ashbyhq.com": "ashby", "jobs.smartrecruiters.com": "smartrecruiters",
    "linkedin.com": "linkedin", "indeed.com": "indeed", "dice.com": "dice",
    "monster.com": "monster",
    "boards.greenhouse.io": "greenhouse", "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever", "jobs.eu.lever.co": "lever_eu",
}


def describe(job, approvals=()):
    """Report route capability/permission separately from candidate eligibility."""
    target = job.get("application_url") or job.get("url")
    route = route_for(target)
    parsed = https_parts(target)
    host = parsed.hostname if parsed else ""
    provider = route.provider if route else next(
        (name for domain, name in MANUAL_DOMAINS.items()
         if host == domain or host.endswith("." + domain)), None)
    result = {"version": VERSION, "provider": provider,
              "label": LABELS.get(provider, "Unknown provider"),
              "fixture_variants": [], "status": "manual_only",
              "permission": "not_applicable", "live_qualified": False,
              "reason": "No exact fixture-covered direct employer route; manual application only."}
    if not route:
        return result
    result["fixture_variants"] = list(FIXTURE_VARIANTS.get(route.provider, ()))
    if not result["fixture_variants"]:
        return result
    # Use the actual route verifier, not a host-only or source-board inference.
    try:
        approved_route(job, [route.permission])
    except ValueError:
        result["reason"] = "Conflicting posting/application destinations; manual review required."
        return result
    result["status"] = "fixture_covered"
    result["permission"] = "recorded" if route.permission in approvals else "required"
    result["reason"] = ("Synthetic native-form coverage only; exact employer permission "
                        + ("recorded, not independently verified." if result["permission"] == "recorded"
                           else "still required."))
    return result
