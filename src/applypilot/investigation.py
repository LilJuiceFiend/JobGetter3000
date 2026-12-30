"""Read-only candidate accounting and ranking, never application eligibility."""
from collections import Counter, defaultdict
import hashlib
import re
from datetime import UTC, datetime

from applypilot import availability, duplicates, lifecycle
from applypilot.apply import ledger
from applypilot.apply.safe_routes import application_keys
from applypilot.materials import posting_hash

RECENT = {"published_under_24h", "published_within_7d", "discovered_within_7d_publication_unknown"}
FRESHNESS_ORDER = {
    "published_under_24h": 0, "published_within_7d": 1,
    "discovered_within_7d_publication_unknown": 2, "published_older": 3,
    "publication_unknown_discovery_old_or_unknown": 4,
}


def freshness(job, now=None):
    now = now or datetime.now(UTC)
    posted = lifecycle.posting_date(job.get("posted_at"), now)
    if posted:
        age = (now - lifecycle.parse(posted)).total_seconds()
        if "T" in posted and age < 86400:
            return "published_under_24h"
        return "published_within_7d" if age < 7 * 86400 else "published_older"
    first = lifecycle.parse(job.get("discovered_at"))
    if first and 0 <= (now - first).total_seconds() < 7 * 86400:
        return "discovered_within_7d_publication_unknown"
    return "publication_unknown_discovery_old_or_unknown"


def recent_discovery(job, now):
    first = lifecycle.parse(job.get("discovered_at"))
    return bool(first and 0 <= (now-first).total_seconds() < 7*86400)


def high_fit(job):
    return (job.get("fit_basis_points") or 0) >= 900 or (
        job.get("fit_basis_points") is None and (job.get("fit_score") or 0) >= 9)


# Investigation vocabulary only. No change to deterministic or application policy.
ROLE_HINTS = re.compile(r"\b(?:software|developer|programmer|full[\s-]?stack|back[\s-]?end|front[\s-]?end|"
                        r"engineer(?:ing)?|architect|devops|sre|coding|integration|applications?|"
                        r"technical lead|platform|web|API|QA|automation)\b|\.net\b|c#", re.I)
STACK_HINTS = re.compile(r"(?<!\w)(?:c#|\.net|asp\.net|blazor|entity framework|sql server|"
                         r"typescript|javascript|python|java|react|angular|azure|aws|rest api|"
                         r"microservices|kubernetes|docker)(?!\w)", re.I)


def unscored(job):
    # A legacy zero or low score is evidence, not an unscored record.
    return job.get("fit_score") is None and job.get("fit_basis_points") is None


def role_hints(job):
    title = str(job.get("title") or "")
    body = str(job.get("full_description") or job.get("description") or "")
    # Only fixed vocabulary matches, never verbatim listing text.
    role = sorted({m.group().lower() for m in ROLE_HINTS.finditer(title)})
    stack = sorted({m.group().lower() for m in STACK_HINTS.finditer(title+" "+body)})
    return role, stack


def relevant(job, cfg, policy, now=None):
    from applypilot.discovery.quality import signals
    sig = signals(job, cfg, policy, now)
    high = high_fit(job)
    role, stack = role_hints(job)
    hinted = bool(role or stack or sig["title_hits"] or sig["description_hits"])
    return high or (unscored(job) and hinted), high, sig["priority"] + min(3,len(role)+len(stack))


def bootstrap(job):
    """Unscored work may be investigated even without a positive role hint."""
    return unscored(job)


def score_band(job, threshold):
    raw, rounded = job.get("fit_basis_points"), job.get("fit_score")
    if unscored(job):
        return "unscored"
    if type(raw) is int and 0 <= raw <= 1000:
        return "raw_at_or_above_threshold" if raw >= threshold else "raw_below_threshold"
    if type(rounded) is int and 0 <= rounded <= 10:
        return "legacy_rounded_at_or_above_threshold_hint" if rounded*100 >= threshold else "legacy_rounded_below_threshold_hint"
    return "invalid_or_unclassified_score"


def active_reason(conn, job, suppressed, links=None):
    links = duplicates.links(conn) if links is None else links
    if job["url"] in suppressed:
        return "automatic_duplicate"
    if job["url"] in links or job.get("jobgetter_state") == "duplicate":
        return "manual_or_stored_duplicate"
    if job.get("archived_at"):
        return "archived"
    if job.get("jobgetter_state") == "closed" or availability.inactive(conn, job):
        return "closed_or_inactive"
    if job.get("jobgetter_state") == "reject":
        return "filtered_reject"
    if job.get("jobgetter_state") == "protected" or job.get("applied_at") or job.get("apply_status") not in (None, "failed"):
        return "application_protected"
    if ledger.find_conflict(conn, job):
        return "existing_application_identity"
    from applypilot.operations_budget import day
    row = conn.execute("SELECT decision,until_day FROM jobgetter_review_decisions WHERE job_url=? AND posting_sha256=?",
                       (job["url"], posting_hash(job))).fetchone()
    if row and (row[0] == "dismiss" or (row[0] == "defer" and row[1] and row[1]>day())):
        return "dismissed_or_deferred"
    return None


def identity_groups(conn, jobs):
    """Same connected identity relation as representative shadow trials."""
    parent=list(range(len(jobs)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    owners={}
    links=duplicates.links(conn)
    for i,job in enumerate(jobs):
        for key in application_keys(job) | {"manual:"+links.get(job["url"],job["url"])}:
            if key in owners:
                parent[root(i)]=root(owners[key])
            else:
                owners[key]=i
    automatic=duplicates.automatic_groups(conn,jobs)
    positions={job["url"]:i for i,job in enumerate(jobs)}
    for alias,canonical in automatic.items():
        parent[root(positions[alias])]=root(positions[canonical])
    return {job["url"]:root(i) for i,job in enumerate(jobs)},automatic,links


class Funnel:
    """First-exclusion counts reconcile exactly; descriptive counts overlap."""
    def __init__(self, jobs, *, distinct=None, now=None, opts=None, policy=None, context=None):
        self.now=now or datetime.now(UTC)
        self.inventory=len(jobs)
        self.distinct=distinct if distinct is not None else len(jobs)
        self.excluded=Counter()
        self.samples=defaultdict(list)
        self.excluded_scores=defaultdict(Counter)
        self.active_score_distribution=Counter()
        self.threshold=(opts or {}).get("minimum_raw_fit_basis_points",950)
        self.score_distribution=Counter(score_band(j,self.threshold) for j in jobs)
        self.provenance_distribution=Counter()
        if policy is not None and context is not None:
            from applypilot.autonomy import valid_provenance
            for j in jobs:
                key=("unscored" if unscored(j) else
                     "current" if valid_provenance(j,policy,context) is not None else "missing_or_stale")
                self.provenance_distribution[key]+=1
        self.bootstrap_runnable=0
        self.bootstrap_selected=0
        self.freshness=Counter(freshness(j,self.now) for j in jobs)
        self.recent_discovery=sum(recent_discovery(j,self.now) for j in jobs)
        self.active=0
        self.relevant=0
        self.high_fit=sum(high_fit(j) for j in jobs)
        self.missing_description=sum(not j.get("full_description") for j in jobs)
        self.selected_freshness=Counter()

    def mark_active(self, job):
        self.active+=1
        self.active_score_distribution[score_band(job,self.threshold)]+=1

    def exclude(self, reason, job):
        self.excluded[reason]+=1
        self.excluded_scores[reason][score_band(job,self.threshold)]+=1
        # Up to three examples per reason, bounded and safe for durable reports.
        # Do not persist URLs, company, raw title/body, compensation or personal data.
        examples=self.samples[reason]
        if len(examples)<3:
            role, stack=role_hints(job)
            examples.append({"posting_ref":hashlib.sha256(job["url"].encode()).hexdigest()[:16],
                             "role_terms":role[:6], "stack_terms":stack[:6],
                             "score_band":score_band(job,self.threshold),
                             "raw_fit_basis_points":job.get("fit_basis_points") if type(job.get("fit_basis_points")) is int else None,
                             "rounded_fit":job.get("fit_score") if type(job.get("fit_score")) is int else None,
                             "freshness":freshness(job,self.now),
                             "has_full_description":bool(job.get("full_description"))})

    def finish(self, selected, *, unit="listing_rows"):
        self.selected_freshness.update(freshness(j,self.now) for j in selected)
        # Input units are listing rows for repairs and identity representatives
        # for promising trials. The summary always identifies its denominator.
        return {"version":2,"unit":unit,"input":self.inventory,
                "distinct_identities":self.distinct,"active":self.active,
                "relevant":self.relevant,"high_fit_hint":self.high_fit,
                "missing_description":self.missing_description,
                "recently_discovered":self.recent_discovery,
                "publication_unknown":sum(v for k,v in self.freshness.items() if "publication_unknown" in k),
                "inventory_freshness":dict(self.freshness),"excluded":dict(self.excluded),
                "score_distribution":dict(self.score_distribution),
                "active_score_distribution":dict(self.active_score_distribution),
                "excluded_score_distribution":{k:dict(v) for k,v in self.excluded_scores.items()},
                "provenance_distribution":dict(self.provenance_distribution),
                "minimum_raw_fit_basis_points":self.threshold,
                "bootstrap_runnable":self.bootstrap_runnable,"bootstrap_selected":self.bootstrap_selected,
                "exclusion_samples":dict(self.samples),
                "selected":len(selected),"selected_freshness":dict(self.selected_freshness),
                "no_work_reason":("no_candidates_after_exclusions" if not selected else None)}


def rank(job, high, priority, opts, now, *, hinted=True):
    category=freshness(job,now)
    priority24=opts.get("prioritize_postings_under_24_hours",True)
    age_order=FRESHNESS_ORDER[category]
    if not priority24 and age_order==0:
        age_order=1
    return (age_order,not high,not hinted,-(job.get("fit_basis_points") or (job.get("fit_score") or 0)*100),
            -priority,job["url"])
