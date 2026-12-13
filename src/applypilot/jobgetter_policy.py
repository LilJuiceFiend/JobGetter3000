"""Conservative, deterministic discovery and match policy.

Missing or ambiguous information is not a rejection. A salary floor is a
minimum, not a maximum. Never infer citizenship, clearance, or eligibility
from a resume omission. Unknown constraints stay visible for human review.
"""
from dataclasses import dataclass
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING = {"source", "ref", "referrer", "trackingid", "gh_src", "lever-source",
            "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term"}
REMOTE = re.compile(r"\b(remote|work from home|wfh|anywhere|distributed)\b", re.I)
FOREIGN = re.compile(r"\b(canada|india|philippines|united kingdom|uk|germany|australia|"
                     r"singapore|europe|emea|apac)\b", re.I)
US = re.compile(r"\b(united states|u\.s\.a?\.?|usa|us)\b", re.I)
EXCLUDED = re.compile(r"\b(intern(?:ship)?|co-op|vice president|chief executive|"
                      r"chief technology officer|senior director|recruiter)\b", re.I)
NONDEV = re.compile(r"\b(nurse|accountant|warehouse associate|sales representative|"
                    r"truck driver|cashier|customer service representative)\b", re.I)
NUM = r"\d+(?:,\d{3})*(?:\.\d+)?"


@dataclass(frozen=True)
class Policy:
    salary_floor: int | None = None
    salary_target: int | None = None
    local_places: tuple[str, ...] = ()
    country: str = "USA"
    excluded_titles: tuple[str, ...] = ()
    require_us_remote: bool = True

    @classmethod
    def from_config(cls, cfg, profile=None):
        profile = profile or {}
        opts = cfg.get("jobgetter", {})
        comp = profile.get("compensation", {})
        usd = comp.get("salary_currency", "USD").upper() == "USD"
        def number(value):
            try:
                n = int(str(value).replace(",", ""))
                return n if n > 0 else None
            except (ValueError, TypeError):
                return None
        floor = number(opts.get("salary_floor", comp.get("salary_range_min") if usd else None))
        target = number(opts.get("salary_target", comp.get("salary_expectation") if usd else None))
        places = opts.get("local_places")
        if places is None:
            places = [x["location"] for x in cfg.get("locations", [])
                      if not x.get("remote") and x.get("location")]
        return cls(floor, target, tuple(places), cfg.get("country", "USA"),
                   tuple(cfg.get("exclude_titles", [])),
                   bool(opts.get("require_us_remote", True)))


def load_policy():
    from applypilot.config import load_search_config, load_profile
    try:
        profile = load_profile()
    except FileNotFoundError:
        profile = {}
    return Policy.from_config(load_search_config(), profile)


def canonical_url(url):
    """Only remove known tracking parameters; never drop job identity queries."""
    try:
        p = urlsplit(url or "")
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            return None
        query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                                 if k.lower() not in TRACKING))
        path = p.path.rstrip("/") or "/"
        host = p.netloc.lower()
        if host in ("boards.greenhouse.io", "job-boards.greenhouse.io"):
            host = "job-boards.greenhouse.io"
        if host in ("jobs.lever.co", "jobs.eu.lever.co") and re.search(r"/[0-9a-f-]{36}/apply$", path, re.I):
            path = path[:-6]
        return urlunsplit((p.scheme.lower(), host, path, query, p.fragment))
    except ValueError:
        return None


def identity_keys(job):
    """Use only URL identities, never collapse same title/company requisitions."""
    keys = set()
    primary = canonical_url(job.get("url"))
    if primary:
        keys.add(primary)
    for field in ("application_url", "apply_url"):
        key = canonical_url(job.get(field))
        if not key:
            continue
        p = urlsplit(key)
        # Shared career pages or generic application links are not identities.
        if (re.search(r"/(?:job|jobs|posting|postings|position)/[^/]*[0-9][^/]*", p.path, re.I)
                or re.search(r"(?:^|&)(?:jk|gh_jid|jobId|job_id|requisitionId)=[^&]+", p.query, re.I)
                or re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", p.path, re.I)):
            keys.add(key)
    return keys


def salary_band(value):
    """Conservative USD annual parsing; return None for unsupported units/currencies."""
    text = str(value or "").strip().lower()
    if not text or re.search(r"\b(cad|eur|gbp|aud|inr|bonus|ote|commission)\b|[£€]", text):
        return None
    if re.search(r"(?:/|\bper\s+)(?:hour|hr|month|mo|week|day)\b|\bhourly\b|\bmonthly\b", text):
        return None
    # Only structured salary strings, not arbitrary description numbers.
    pat = rf"(?:usd\s*|\$\s*)?({NUM})\s*(k)?"
    match = re.fullmatch(pat + rf"(?:\s*(?:-|–|—|to)\s*{pat})?"
                         r"\s*(?:(?:/|\bper\s+)(?:yearly|year|yr|annual)|annually|annual|a year)?", text)
    if not match:
        return None
    low = float(match[1].replace(",", "")) * (1000 if match[2] else 1)
    high = float(match[3].replace(",", "")) * (1000 if match[4] else 1) if match[3] else low
    if match[4] and not match[2] and low < 1000:
        low *= 1000
    if not 10000 <= low <= high <= 2_000_000:
        return None
    # One amount without a range might be a lower bound; do not reject on it.
    return int(low), int(high) if match[3] else None


def location_rating(location, policy):
    """Return (0..10, hard rejection reason or None, review reason or None)."""
    loc = str(location or "").strip()
    if not loc or loc.lower() in ("nan", "none", "<na>", "n/a", "unknown"):
        return 5, None, "location unspecified"
    if policy.require_us_remote and policy.country.lower() in ("usa", "us", "united states"):
        foreign = FOREIGN.search(loc)
        usa = US.search(loc)
        # Multi-country or otherwise ambiguous jobs must survive.
        if foreign and not usa and not re.search(r"\b(global|worldwide|anywhere)\b", loc, re.I):
            return 0, "explicit non-US location", None
    if REMOTE.search(loc):
        if re.search(r"\b(hybrid|onsite|on-site)\b", loc, re.I):
            return 5, None, "mixed remote/on-site wording"
        if US.search(loc) or re.search(r"\b(worldwide|global|anywhere)\b", loc, re.I):
            return 10, None, None
        return 8, None, "confirm remote geographic restrictions"
    for place in policy.local_places:
        # Preserve city + state matching where both are available.
        parts = [x.strip() for x in place.split(",") if x.strip()]
        if parts and all(re.search(r"(?<!\w)" + re.escape(x) + r"(?!\w)", loc, re.I) for x in parts):
            return 9, None, None
        if parts and re.search(r"(?<!\w)" + re.escape(parts[0]) + r"(?!\w)", loc, re.I):
            return 7, None, "confirm local state"
    if policy.local_places and re.search(r"\b(?:on-site|onsite|in-office|hybrid)\b", loc, re.I):
        return 3, None, "explicit office arrangement outside configured locations; verify before applying"
    # Board location often lists HQ rather than remote eligibility.
    return 5, None, "confirm work arrangement/location"


def salary_rating(value, policy):
    band = salary_band(value)
    if not band or not policy.salary_floor:
        return 6, None, "salary unknown" if not band else None
    low, high = band
    target = max(policy.salary_floor, policy.salary_target or policy.salary_floor)
    if high is not None and high < policy.salary_floor:
        return 0, "advertised annual salary maximum below floor", None
    if low >= target:
        return 10, None, None
    if high is None:
        return 6, None, "confirm compensation range"
    if low >= policy.salary_floor:
        return 9, None, None
    return (8 if high >= target else 6), None, "salary range overlaps floor"


def assess(job, policy):
    """Return reject/keep/review, explicit reason list and deterministic ratings."""
    title = str(job.get("title") or "")
    if title.lower() in ("nan", "none", "<na>"):
        title = ""
    loc, loc_reject, loc_review = location_rating(job.get("location"), policy)
    pay, pay_reject, pay_review = salary_rating(job.get("salary"), policy)
    rejected = [r for r in (loc_reject, pay_reject) if r]
    reviews = [r for r in (loc_review, pay_review) if r]
    if EXCLUDED.search(title) or NONDEV.search(title):
        rejected.append("explicit excluded role")
    for pattern in policy.excluded_titles:
        # Word boundaries prevent 'intern' excluding 'internal'.
        phrase = str(pattern).strip()
        if phrase and re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", title, re.I):
            rejected.append("configured excluded title: " + phrase)
    if not title:
        reviews.append("title unspecified")
    return {"state": "reject" if rejected else "review" if reviews else "keep",
            "reasons": rejected + reviews, "salary": pay, "location": loc}


def weighted_score(technical, transferable, seniority, pay, location):
    values = (technical, transferable, seniority, pay, location)
    if any(type(v) is not int or not 0 <= v <= 10 for v in values):
        raise ValueError("Each match component must be an integer from 0 to 10")
    points = 35*technical + 25*transferable + 15*seniority + 15*pay + 10*location
    return max(1, (points + 50) // 100), points / 100
