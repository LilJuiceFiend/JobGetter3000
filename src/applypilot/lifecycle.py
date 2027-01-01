"""Posting freshness and reversible availability, independent of fit and feedback."""
from datetime import datetime, timezone, timedelta
import re


def parse(value):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value / 1000 if value > 10**11 else value, timezone.utc)
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return dt.replace(tzinfo=dt.tzinfo or timezone.utc).astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def posting_date(value, now=None):
    """Normalize publication dates; never promote an update or discovery date."""
    now = now or datetime.now(timezone.utc)
    dt = parse(value)
    if not dt or dt.year < 2000 or dt > now:
        return None
    # Preserve date-only precision (a calendar day does not establish <24h).
    return dt.date().isoformat() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)) else dt.isoformat()


def settings(cfg=None):
    from applypilot.operations_budget import settings as get
    return get(cfg)


def freshness(job, cfg=None, now=None, *, opts=None):
    now = now or datetime.now(timezone.utc)
    opts = opts or settings(cfg)
    posted = job.get("posted_at")
    dt = parse(posted)
    if dt and dt > now:
        dt = None
    first = parse(job.get("discovered_at"))
    age = (now - (dt or first)).total_seconds()/3600 if dt or first else None
    if age is not None:
        age = max(0, age)
    exact = bool(dt and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(posted)))
    adjustment = 0
    if age is None:
        bucket = "unknown"
    elif exact and age < opts["fresh_hours"]:
        bucket, adjustment = "just_posted", opts["fresh_boost_tenths"]/10
    elif dt and not exact and dt.date()==now.date():
        bucket, adjustment = "posted_today", min(1.0,opts["fresh_boost_tenths"]/10)
    elif age < 24*opts["fresh_days"]:
        bucket, adjustment = "fresh", 0.5 if dt else 0
    elif age < 24*opts["aging_days"]:
        bucket = "normal"
    elif age < 24*opts["stale_days"]:
        bucket, adjustment = "aging", -0.5
    elif age < 24*opts["archive_days"]:
        bucket, adjustment = "stale", -1
    else:
        bucket, adjustment = "old", -1.5
    return {"bucket":bucket,"adjustment":adjustment,"age_hours":age,
            "age_basis":"posted" if dt else "first_seen" if first else "unknown",
            "posted_at":posted if dt else None,"first_seen_at":job.get("discovered_at"),
            "last_seen_at":job.get("last_seen_at") or job.get("discovered_at"),
            "last_verified_at":job.get("last_verified_at"),"last_checked_at":job.get("last_checked_at"),
            "availability":job.get("availability_status") or "unverified",
            "verification_requested":bool(job.get("verification_requested_at")),
            "archived_at":job.get("archived_at"),"archive_reason":job.get("archive_reason")}


def observe(conn, url, posted=None, *, verified=False, now=None):
    """Record exact sightings; retain earliest reported publication on rediscovery.

    Search results alone are not proof of active applications. Only current
    employer listings (or explicit user confirmation) establish verification.
    Never undo a manually expired or confirmed-closed job by rediscovery.
    """
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat()
    posted = posting_date(posted, now)
    row = conn.execute("SELECT posted_at FROM jobs WHERE url=?", (url,)).fetchone()
    if not row:
        return
    old = row[0]
    more_precise=bool(old and posted and re.fullmatch(r"\d{4}-\d{2}-\d{2}",old)
                      and len(posted)>10 and posted[:10]==old)
    if old and not more_precise and (not posted or (parse(old) and parse(old) < parse(posted))):
        posted = old
    conn.execute("UPDATE jobs SET posted_at=?,last_seen_at=? WHERE url=?", (posted,stamp,url))
    if verified:
        from applypilot.duplicate_matcher import table_exists
        if not (table_exists(conn,"jobgetter_closed_postings") and
                conn.execute("SELECT 1 FROM jobgetter_closed_postings WHERE job_url=?",(url,)).fetchone()):
            mark_active(conn,url,stamp)


def mark_active(conn,url,stamp, *, manual=False, seen=True):
    # User-confirmed expiration is sticky unless explicitly revalidated.
    conn.execute("""UPDATE jobs SET availability_status='active',last_verified_at=?,
        last_checked_at=?,last_seen_at=CASE WHEN ? THEN ? ELSE last_seen_at END,
        archived_at=CASE WHEN archive_reason='age_unverified' OR ? OR verification_requested_at IS NOT NULL THEN NULL ELSE archived_at END,
        archive_reason=CASE WHEN archive_reason='age_unverified' OR ? OR verification_requested_at IS NOT NULL THEN NULL ELSE archive_reason END,
        jobgetter_state=CASE WHEN jobgetter_state='archived' AND (archive_reason='age_unverified' OR ? OR verification_requested_at IS NOT NULL) THEN NULL ELSE jobgetter_state END,
        verification_requested_at=NULL WHERE url=?""",(stamp,stamp,seen,stamp,manual,manual,manual,url))


def sweep(conn,cfg=None,now=None):
    """Retire stale unverified listings without deleting or changing decisions."""
    now=now or datetime.now(timezone.utc)
    opts=settings(cfg)
    count=0
    # The last check attempt is not positive evidence (including rate limits).
    rows=conn.execute("""SELECT * FROM jobs WHERE archived_at IS NULL AND applied_at IS NULL
        AND COALESCE(apply_status,'') IN ('','failed')
        AND COALESCE(jobgetter_state,'') NOT IN ('reject','duplicate','closed')""").fetchall()
    for row in rows:
        job=dict(row)
        info=freshness(job,now=now,opts=opts)
        age=info["age_hours"]
        if age is None or age < 24*opts["stale_days"]:
            continue
        verified=parse(job.get("last_verified_at"))
        window=opts["old_verified_days"] if age>=24*opts["archive_days"] else opts["verified_days"]
        if verified and now-timedelta(days=window)<=verified<=now:
            continue
        conn.execute("""UPDATE jobs SET archived_at=?,archive_reason='age_unverified'
            WHERE url=? AND archived_at IS NULL""",(now.isoformat(),job["url"]))
        count+=1
    conn.commit()
    return count


def archive(conn,job,now=None):
    now=now or datetime.now(timezone.utc)
    if job.get("applied_at") or job.get("apply_status") not in (None,"","failed"):
        raise ValueError("Application history is protected")
    conn.execute("""UPDATE jobs SET archived_at=?,archive_reason='manual',verification_requested_at=NULL
        WHERE url=?""",(now.isoformat(),job["url"]))


def records(conn,cfg=None,limit=500):
    from applypilot.materials import posting_hash
    opts=settings(cfg)
    now=datetime.now(timezone.utc)
    return [{"job_url":j["url"],"url":j["url"],"title":j["title"],"site":j["site"],
             "application_url":j.get("application_url"),"fit_score":j["fit_score"],
             "posting_hash":posting_hash(j),"freshness":freshness(j,now=now,opts=opts)}
            for row in conn.execute("SELECT * FROM jobs WHERE archived_at IS NOT NULL ORDER BY archived_at DESC LIMIT ?",(limit,))
            for j in [dict(row)]]
