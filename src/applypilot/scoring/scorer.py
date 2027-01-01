"""Job fit scoring: LLM-powered evaluation of candidate-job match quality.

Scores jobs on a 1-10 scale by comparing the user's resume against each
job description. All personal data is loaded at runtime from the user's
profile and resume file.
"""

import json
import logging
import re
import time
from datetime import datetime, timezone

from applypilot.config import RESUME_PATH, load_profile
from applypilot.database import get_connection, get_jobs_by_stage
from applypilot.llm import get_client

log = logging.getLogger(__name__)


# ── Scoring Prompt ────────────────────────────────────────────────────────

SCORE_PROMPT = """You are a job fit evaluator. Given a candidate's resume and a job description, score how well the candidate fits the role.

SCORING CRITERIA:
- 9-10: Perfect match. Candidate has direct experience in nearly all required skills and qualifications.
- 7-8: Strong match. Candidate has most required skills, minor gaps easily bridged.
- 5-6: Moderate match. Candidate has some relevant skills but missing key requirements.
- 3-4: Weak match. Significant skill gaps, would need substantial ramp-up.
- 1-2: Poor match. Completely different field or experience level.

IMPORTANT FACTORS:
- Weight technical skills heavily (programming languages, frameworks, tools)
- Consider transferable experience (automation, scripting, API work)
- Factor in the candidate's project experience
- Be realistic about experience level vs. job requirements (years of experience, seniority)

RESPOND IN EXACTLY THIS FORMAT (no other text):
SCORE: [1-10]
KEYWORDS: [comma-separated ATS keywords from the job description that match or could match the candidate]
REASONING: [2-3 sentences explaining the score]"""


def _parse_score_response(response: str) -> dict:
    """Parse the LLM's score response into structured data.

    Args:
        response: Raw LLM response text.

    Returns:
        {"score": int, "keywords": str, "reasoning": str}
    """
    score = 0
    keywords = ""
    reasoning = response

    for line in response.split("\n"):
        line = line.strip()
        if line.startswith("SCORE:"):
            try:
                score = int(re.search(r"\d+", line).group())
                score = score if 1 <= score <= 10 else 0
            except (AttributeError, ValueError):
                score = 0
        elif line.startswith("KEYWORDS:"):
            keywords = line.replace("KEYWORDS:", "").strip()
        elif line.startswith("REASONING:"):
            reasoning = line.replace("REASONING:", "").strip()

    return {"score": score, "keywords": keywords, "reasoning": reasoning}


def score_job(resume_text: str, job: dict) -> dict:
    """Score a single job against the resume.

    Args:
        resume_text: The candidate's full resume text.
        job: Job dict with keys: title, site, location, full_description.

    Returns:
        {"score": int, "keywords": str, "reasoning": str}
    """
    job_text = (
        f"TITLE: {job['title']}\n"
        f"COMPANY: {job['site']}\n"
        f"LOCATION: {job.get('location', 'N/A')}\n\n"
        f"DESCRIPTION:\n{(job.get('full_description') or '')[:6000]}"
    )

    messages = [
        {"role": "system", "content": SCORE_PROMPT},
        {"role": "user", "content": f"RESUME:\n{resume_text}\n\n---\n\nJOB POSTING:\n{job_text}"},
    ]

    try:
        client = get_client()
        response = client.chat(messages, max_tokens=512, temperature=0.2)
        return _parse_score_response(response)
    except Exception as e:
        log.error("LLM error scoring job '%s': %s", job.get("title", "?"), e)
        return {"score": 0, "keywords": "", "reasoning": f"LLM error: {e}"}


def run_scoring(limit: int = 0, rescore: bool = False, stop_requested=lambda:False, progress=lambda:None) -> dict:
    """Score unscored jobs that have full descriptions.

    Args:
        limit: Maximum number of jobs to score in this run.
        rescore: If True, re-score all jobs (not just unscored ones).

    Returns:
        {"scored": int, "errors": int, "elapsed": float, "distribution": list}
    """
    resume_text = RESUME_PATH.read_text(encoding="utf-8")
    conn = get_connection()
    from applypilot.jobgetter_router import enabled
    if enabled():
        from applypilot.database import ensure_columns
        from applypilot.jobgetter_triage import triage
        ensure_columns(conn)
        triage(conn)

    deferred=0
    if rescore:
        query = "SELECT * FROM jobs WHERE full_description IS NOT NULL AND applied_at IS NULL AND tailored_resume_path IS NULL"
        if enabled():
            from applypilot.jobgetter_triage import active_condition
            query += " AND " + active_condition()
        if limit > 0 and not enabled():
            query += f" LIMIT {limit}"
        jobs = conn.execute(query).fetchall()
    else:
        if enabled():
            from applypilot.scoring.review_requests import pending
            requested=pending(conn,0)
            seen={j["url"] for j in requested}
            from applypilot.discovery.quality import rank_pending
            from applypilot.config import load_search_config
            from applypilot.jobgetter_policy import load_policy
            from applypilot.preferences import load as load_feedback
            from applypilot.adaptive_feedback import not_dismissed
            normal=rank_pending(not_dismissed(get_jobs_by_stage(conn=conn,stage="pending_score",limit=0),conn),load_search_config() or {},load_policy(),load_feedback(conn))
            jobs=requested+[j for j in normal if j["url"] not in seen]
        else:
            jobs = get_jobs_by_stage(conn=conn, stage="pending_score", limit=limit)

    if enabled():
        from applypilot.scoring.retry import due
        from applypilot import duplicates
        identity=duplicates.index(conn)
        jobs=[dict(j) for j in jobs if not identity.blocked(j["url"])]
        before=len(jobs)
        jobs=due(conn,jobs)
        deferred=before-len(jobs)
        if limit>0:
            jobs=jobs[:limit]
    if not jobs:
        log.info("No unscored jobs with descriptions found.")
        return {"scored": 0, "errors": 0, "elapsed": 0.0, "distribution": [],"retry_deferred":deferred,"cloud_requests":0,"local_requests":0}

    # Convert sqlite3.Row to dicts if needed
    if jobs and not isinstance(jobs[0], dict):
        columns = jobs[0].keys()
        jobs = [dict(zip(columns, row)) for row in jobs]

    if enabled():
        return {**_run_batched(conn, resume_text, jobs, stop_requested, progress),"retry_deferred":deferred}

    log.info("Scoring %d jobs sequentially...", len(jobs))
    t0 = time.time()
    completed = 0
    errors = 0
    results: list[dict] = []

    for job in jobs:
        result = score_job(resume_text, job)
        result["url"] = job["url"]
        completed += 1

        if result["score"] == 0:
            errors += 1

        results.append(result)

        log.info(
            "[%d/%d] score=%d  %s",
            completed, len(jobs), result["score"], job.get("title", "?")[:60],
        )

    # Write scores to DB
    now = datetime.now(timezone.utc).isoformat()
    for r in results:
        if r["score"] == 0:
            continue  # Transport/parse errors are not a fit assessment.
        conn.execute(
            "UPDATE jobs SET fit_score = ?, score_reasoning = ?, scored_at = ?, fit_basis_points=NULL, fit_provenance=NULL WHERE url = ?",
            (r["score"], f"{r['keywords']}\n{r['reasoning']}", now, r["url"]),
        )
    conn.commit()

    elapsed = time.time() - t0
    log.info("Done: %d scored in %.1fs (%.1f jobs/sec)", len(results), elapsed, len(results) / elapsed if elapsed > 0 else 0)

    # Score distribution
    dist = conn.execute("""
        SELECT fit_score, COUNT(*) FROM jobs
        WHERE fit_score IS NOT NULL
        GROUP BY fit_score ORDER BY fit_score DESC
    """).fetchall()
    distribution = [(row[0], row[1]) for row in dist]

    return {
        "scored": len(results) - errors,
        "errors": errors,
        "elapsed": elapsed,
        "distribution": distribution,
    }


def _run_batched(conn, resume_text, jobs, stop_requested=lambda:False, progress=lambda:None, *, protect_history=False):
    from applypilot.jobgetter_router import approved_summary, make_router
    from applypilot.scoring.batch import score_batches
    from applypilot.scoring.review_requests import initialize,store
    initialize(conn)
    from applypilot.scoring import retry
    from applypilot.materials import posting_hash
    retry.initialize(conn)
    conn.commit()

    from applypilot.jobgetter_policy import load_policy
    policy = load_policy()
    from applypilot.career import approved_snapshot
    career_data=approved_snapshot(conn)
    from applypilot.adaptive_feedback import snapshot
    feedback=snapshot(conn)
    summary=None if career_data["local_only"] else approved_summary()
    router = make_router()
    router.stop_requested=stop_requested
    t0 = time.time()
    scored = errors = stale = 0
    try:
        for batch, results in score_batches(router, resume_text, summary, jobs, policy, stop_requested=stop_requested, career_data=career_data if career_data["facts"] or career_data["local_only"] else None, feedback=feedback if feedback["examples"] else None):
            now = datetime.now(timezone.utc).isoformat()
            conn.execute("BEGIN IMMEDIATE")
            for job, result in zip(batch, results, strict=True):
                if result is None:
                    if not stop_requested():
                        retry.defer(conn,job,getattr(router,"last_failure_kind","Model assessment failed"))
                    errors += 1
                    continue
                if protect_history:
                    from applypilot.scoring.calibration import reassessment_still_safe
                    if not reassessment_still_safe(conn,job):
                        stale += 1
                        errors += 1
                        continue
                if store(conn,job,result,now):
                    retry.clear(conn,job["url"],posting_hash(job))
                    scored += 1
                else:
                    stale += 1
                    errors += 1
            conn.commit()
            log.info("Score progress: %d scored, %d deferred of %d (%.1fs elapsed)", scored, errors, len(jobs), time.time()-t0)
            progress()
    finally:
        router.close()
    elapsed = time.time() - t0
    distribution = [tuple(row) for row in conn.execute(
        "SELECT fit_score, COUNT(*) FROM jobs WHERE fit_score IS NOT NULL GROUP BY fit_score ORDER BY fit_score DESC"
    )]
    requests=getattr(router,"request_counts",{})
    return {"scored": scored, "errors": errors, "stale_results":stale,"elapsed": elapsed, "distribution": distribution,
            "cloud_requests":requests.get("cloud",0),"local_requests":requests.get("local",0)}
