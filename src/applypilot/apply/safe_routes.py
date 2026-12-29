"""Exact job identities, route approval and read-only posting verification."""
from dataclasses import dataclass
from urllib.parse import urlsplit
import re
import httpx

from applypilot.jobgetter_policy import identity_keys, assess, load_policy
from applypilot.discovery.public_ats import normalize, plain
from applypilot.materials_claims import canonical, sha

TENANT = r"[A-Za-z0-9_-]{1,100}"
UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
GH_HOSTS = {"boards.greenhouse.io", "job-boards.greenhouse.io"}
LEVER_HOSTS = {"jobs.lever.co", "jobs.eu.lever.co"}


def https_parts(url):
    try:
        if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url) or "\\" in url:
            return None
        p = urlsplit(url)
        if p.scheme != "https" or not p.hostname or p.username is not None or p.password is not None or p.port not in (None,443):
            return None
        return p
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Route:
    provider: str
    tenant: str
    requisition: str
    host: str

    @property
    def key(self):
        return f"ats:{self.provider}:{self.tenant.casefold()}:{self.requisition.lower()}"

    @property
    def permission(self):
        return self.provider + ":" + self.tenant

    @property
    def posting_url(self):
        path = f"/{self.tenant}/jobs/{self.requisition}" if self.provider == "greenhouse" else f"/{self.tenant}/{self.requisition}"
        return "https://" + self.host + path

    @property
    def form_url(self):
        return self.posting_url if self.provider == "greenhouse" else self.posting_url + "/apply"

    @property
    def api_url(self):
        if self.provider == "greenhouse":
            return f"https://boards-api.greenhouse.io/v1/boards/{self.tenant}/jobs/{self.requisition}"
        api_host = "api.eu.lever.co" if self.provider == "lever_eu" else "api.lever.co"
        return f"https://{api_host}/v0/postings/{self.tenant}/{self.requisition}"


def route_for(url):
    p = https_parts(url)
    if not p:
        return None
    if p.hostname in GH_HOSTS:
        match = re.fullmatch(rf"/({TENANT})/jobs/([0-9]{{1,20}})/?", p.path)
        if match:
            return Route("greenhouse", *match.groups(), "job-boards.greenhouse.io")
    elif p.hostname in LEVER_HOSTS:
        match = re.fullmatch(rf"/({TENANT})/({UUID})(?:/apply)?/?", p.path)
        if match:
            return Route("lever_eu" if p.hostname == "jobs.eu.lever.co" else "lever",
                         *match.groups(), p.hostname)
    return None


def application_keys(job):
    keys = set(identity_keys(job))
    for field in ("url","application_url"):
        route = route_for(job.get(field))
        if route:
            keys.add(route.key)
    return keys


def approved_route(job, approved):
    routes = [r for k in ("url", "application_url") if (r := route_for(job.get(k)))]
    if not routes:
        raise ValueError("No supported direct employer posting; manual application required")
    if len({r.key for r in routes}) != 1:
        raise ValueError("Posting and application link refer to different requisitions")
    route = routes[0]
    # Do not silently replace an external application destination with an ATS link.
    target = job.get("application_url")
    if target and route_for(target) is None:
        raise ValueError("Application URL is not the verified direct employer posting")
    if route.permission not in approved:
        raise ValueError("Employer route is not explicitly approved for automated assistance")
    return route


def normalize_title(title):
    return " ".join(str(title or "").casefold().split())


def current_posting(client, route, job, policy=None, *, allow_title_change=False):
    """Published GET only; never invoke a submission API."""
    res = client.get(route.api_url, params={"questions":"true"} if route.provider=="greenhouse" else {"mode":"json"})
    res.raise_for_status()
    data = res.json()
    if str(data.get("id", "")).lower() != route.requisition.lower():
        raise ValueError("Live posting ID differs")
    if route.provider == "greenhouse":
        live = next(normalize("greenhouse",route.tenant,{"jobs":[data]}))
    else:
        live = next(normalize("lever",route.tenant,[data]))
    # Both advertised links must describe the same exact requisition. A
    # correct applyUrl must not mask an unrelated hostedUrl (or vice versa).
    for link in (live.get("url"), live.get("application_url") if route.provider != "greenhouse" else live.get("url")):
        linked = route_for(link)
        if not linked or linked.key != route.key:
            raise ValueError("Live posting application destination differs")
    if not allow_title_change and normalize_title(live["title"]) != normalize_title(job.get("title")):
        raise ValueError("Live posting title differs; refresh job and materials")
    if not live.get("full_description") or len(live["full_description"]) < 100:
        raise ValueError("Live posting lacks a usable job description")
    decision = assess(live, policy or load_policy())
    if decision["state"] == "reject":
        raise ValueError("Live posting no longer meets configured eligibility constraints")
    # User reviews the actual live posting, not a claim that scoring proves eligibility.
    return live, decision, sha(canonical(live))


def same_origin(url, route):
    p = https_parts(url)
    return bool(p and p.hostname == route.host)


def exact_form_action(url, route):
    """Only native same-posting application paths, no generic/cross-tenant forms."""
    p = https_parts(url)
    if not p or p.hostname != route.host or p.fragment:
        return False
    allowed = {urlsplit(route.form_url).path.rstrip("/")}
    if route.provider == "greenhouse":
        allowed.add(urlsplit(route.posting_url).path + "/apply")
    return p.path.rstrip("/") in allowed and not p.query
