"""Read-only scoring benchmark; never changes job records or opens a browser."""
import argparse
import json
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from applypilot.config import RESUME_PATH
from applypilot.jobgetter_policy import load_policy
from applypilot.jobgetter_router import approved_summary, make_router
from applypilot.scoring.batch import score_batches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="Existing job database, opened read-only")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    if not 1 <= args.limit <= 500:
        parser.error("--limit must be between 1 and 500")
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        jobs = [dict(row) for row in conn.execute("""
            SELECT * FROM (
                SELECT title, location, salary, full_description, fit_score, url,
                       ROW_NUMBER() OVER (PARTITION BY fit_score ORDER BY url) AS bucket
                FROM jobs WHERE full_description IS NOT NULL AND full_description != ''
            ) ORDER BY bucket, fit_score DESC, url LIMIT ?
        """, (args.limit,))]
    if not jobs:
        parser.error("No enriched jobs available")
    policy = load_policy()
    summary = approved_summary()
    resume = summary or RESUME_PATH.read_text(encoding="utf-8")
    router = make_router()
    started = time.monotonic()
    counts = Counter()
    failed = 0
    try:
        for batch, results in score_batches(router, resume, summary, jobs, policy):
            for job, result in zip(batch, results, strict=True):
                if result:
                    counts[result["model"]] += 1
                else:
                    failed += 1
                print(json.dumps({"title": job["title"], "old": job["fit_score"],
                                  "new": result}, ensure_ascii=True))
        print(json.dumps({"sample": len(jobs), "failed": failed, "seconds": round(time.monotonic()-started, 2),
                          "jobs_by_model": dict(counts), "requests_by_model": dict(Counter(router.attempts))}))
    finally:
        router.close()
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
