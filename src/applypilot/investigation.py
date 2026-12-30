"""Read-only candidate accounting and ranking, never application eligibility."""
from collections import Counter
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


def relevant(job, cfg, policy, now=None):
    from applypilot.discovery.quality import signals
    from applypilot.discovery.public_ats import ROLE
    sig = signals(job, cfg, policy, now)
    high = high_fit(job)
    # Existing generic-role searches can have no non-generic technical
    # tokens at all. A developer/engineering title is an investigation hint,
    # not a fabricated fit score or proof of suitability.
    role = bool(ROLE.search(str(job.get("title") or "")))
    unscored = job.get("fit_score") is None and job.get("fit_basis_points") is None
    return high or (unscored and (sig["title_hits"] or sig["description_hits"] or role)), high, sig["priority"]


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
    def __init__(self, jobs, *, distinct=None, now=None):
        self.now=now or datetime.now(UTC)
        self.inventory=len(jobs)
        self.distinct=distinct if distinct is not None else len(jobs)
        self.excluded=Counter()
        self.freshness=Counter(freshness(j,self.now) for j in jobs)
        self.recent_discovery=sum(recent_discovery(j,self.now) for j in jobs)
        self.active=0
        self.relevant=0
        self.high_fit=sum(high_fit(j) for j in jobs)
        self.missing_description=sum(not j.get("full_description") for j in jobs)
        self.selected_freshness=Counter()

    def finish(self, selected, *, unit="listing_rows"):
        self.selected_freshness.update(freshness(j,self.now) for j in selected)
        # Input units are listing rows for repairs and identity representatives
        # for promising trials. The summary always identifies its denominator.
        return {"version":1,"unit":unit,"input":self.inventory,
                "distinct_identities":self.distinct,"active":self.active,
                "relevant":self.relevant,"high_fit_hint":self.high_fit,
                "missing_description":self.missing_description,
                "recently_discovered":self.recent_discovery,
                "publication_unknown":sum(v for k,v in self.freshness.items() if "publication_unknown" in k),
                "inventory_freshness":dict(self.freshness),"excluded":dict(self.excluded),
                "selected":len(selected),"selected_freshness":dict(self.selected_freshness),
                "no_work_reason":("no_candidates_after_exclusions" if not selected else None)}


def rank(job, high, priority, opts, now):
    category=freshness(job,now)
    priority24=opts.get("prioritize_postings_under_24_hours",True)
    age_order=FRESHNESS_ORDER[category]
    if not priority24 and age_order==0:
        age_order=1
    return (age_order,not high,-(job.get("fit_basis_points") or (job.get("fit_score") or 0)*100),
            -priority,job["url"])
