"""Simple candidate decisions and advisory professional fit; no submission authority."""
from datetime import date, timedelta
from applypilot import autonomy, investigation
from applypilot.materials import posting_hash

PROFESSIONAL_VERSION = "professional-fit-diagnostic-v1"
REVIEW_SELECTION_VERSION = "professional-review-v1"


def professional_fit(job, policy, context):
    """Recompute only from current validated components. Never update fit_score."""
    p = autonomy.valid_provenance(job, policy, context)
    if p is None:
        return None
    d = p["components"]
    points = 35*d["technical"] + 25*d["transferable"] + 15*d["seniority"]
    return {"version": PROFESSIONAL_VERSION, "basis_points": (points*100+37)//75,
            "components": {k:d[k] for k in ("technical","transferable","seniority")},
            "source_scoring_version":p["version"],"source_input_sha256":p["input_sha256"],
            "posting_sha256":p["posting"],"candidate_sha256":p["candidate"],
            "policy_sha256":p["policy"],"source_raw_basis_points":p["raw"],
            "submission_authorized":False}


def review_candidate(job, min_score, policy, context):
    """Advisory review only; a current professional score is not raw eligibility."""
    if (job.get("fit_score") or 0)>=min_score:
        return True
    fit=professional_fit(job,policy,context)
    return bool(fit and fit["basis_points"]>=min_score*100)


def choice(conn, url, expected, decision, min_score, policy):
    """Yes means intent to apply/prepare, never authorization to submit.
    Later means tomorrow in the local calendar. Reject uses adaptive_feedback.
    """
    from applypilot import operations_review, duplicates
    from applypilot.apply import workflow
    from applypilot.jobgetter_policy import assess
    from applypilot.operations_budget import day,stamp
    if decision not in ("yes","later") or not isinstance(expected,str):
        raise ValueError("Invalid choice")
    workflow.setup(conn)
    operations_review.initialize(conn)
    context=autonomy.current_context(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        job=workflow.job_for(conn,url)
        if (job["url"]!=url or posting_hash(job)!=expected or investigation.active_reason(conn,job,duplicates.automatic_groups(conn))
                or not job.get("full_description") or not review_candidate(job,min_score,policy,context)
                or assess(job,policy)["state"]=="reject"):
            raise ValueError("Posting no longer reviewable")
        # Do not overwrite approval or an older rejection; restore in advanced inventory.
        prior=conn.execute("SELECT decision FROM jobgetter_review_decisions WHERE job_url=? AND posting_sha256=?",
                           (url,expected)).fetchone()
        if prior and prior[0] != "defer" and not (prior[0]=="approve" and decision=="yes"):
            raise ValueError("Decision already recorded")
        value="approve" if decision=="yes" else "defer"
        until=(date.fromisoformat(day())+timedelta(days=1)).isoformat() if value=="defer" else None
        conn.execute("""INSERT INTO jobgetter_review_decisions VALUES(?,?,?,?,?)
            ON CONFLICT(job_url,posting_sha256) DO UPDATE SET decision=excluded.decision,
            until_day=excluded.until_day,changed_at=excluded.changed_at""",(url,expected,value,until,stamp()))
        conn.commit()
        return {"status":"approved_for_preparation" if decision=="yes" else "deferred",
                "prepare_approved":decision=="yes","submission_authorized":False}
    except BaseException:
        conn.rollback()
        raise
