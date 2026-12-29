"""Persistent daily work budgets, process lock and run history."""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import secrets

DEFAULTS = {"discovery_runs": 2, "enrichment_jobs": 40, "scoring_jobs": 200,
            "material_jobs": 40, "application_attempts": 30, "review_items": 60,
            "min_score": 8, "cloud_requests": 1000, "discovery_interval_minutes": 5,
            "verification_jobs": 5, "fresh_hours": 24, "fresh_days": 7, "aging_days": 14,
            "stale_days": 30, "archive_days": 60, "verified_days": 7, "old_verified_days": 3,
            "fresh_boost_tenths": 15}
MAXIMA = {"discovery_runs": 12, "enrichment_jobs": 500, "scoring_jobs": 1000,
          "material_jobs": 500, "application_attempts": 100, "review_items": 500,
          "min_score": 10, "cloud_requests": 1000, "discovery_interval_minutes": 60,
          "verification_jobs": 20, "fresh_hours": 72, "fresh_days": 30, "aging_days": 60,
          "stale_days": 180, "archive_days": 365, "verified_days": 30, "old_verified_days": 30,
          "fresh_boost_tenths": 30}

LIFECYCLE_KEYS = {"fresh_hours","fresh_days","aging_days","stale_days","archive_days",
                  "verified_days","old_verified_days","fresh_boost_tenths"}


def settings(cfg=None):
    if cfg is None:
        from applypilot.config import load_search_config
        cfg = load_search_config()
    opts = (cfg or {}).get("jobgetter", {}).get("operations", {})
    result = dict(DEFAULTS)
    if not isinstance(opts, dict) or set(opts) - set(DEFAULTS):
        raise ValueError("Unknown operations settings")
    for key,value in opts.items():
        if type(value) is not int or not (1 if key in ("min_score","review_items","discovery_interval_minutes",*(LIFECYCLE_KEYS-{"fresh_boost_tenths"})) else 0) <= value <= MAXIMA[key]:
            raise ValueError("Invalid operations setting: " + key)
        result[key] = value
    if not (result["fresh_hours"] <= 24*result["fresh_days"] < 24*result["aging_days"]
            < 24*result["stale_days"] < 24*result["archive_days"]):
        raise ValueError("Freshness thresholds must increase")
    if result["old_verified_days"] > result["verified_days"]:
        raise ValueError("Old verification window cannot exceed stale verification window")
    return result


def day():
    # Local machine calendar day, not the user's IP address or provider clock.
    return datetime.now().astimezone().date().isoformat()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def initialize(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS jobgetter_daily_budget (
            day TEXT NOT NULL, kind TEXT NOT NULL, used INTEGER NOT NULL,
            PRIMARY KEY(day,kind)
        );
        CREATE TABLE IF NOT EXISTS jobgetter_operation_runs (
            id TEXT PRIMARY KEY, day TEXT NOT NULL, started TEXT NOT NULL,
            ended TEXT, state TEXT NOT NULL, report TEXT
        );
        CREATE TABLE IF NOT EXISTS jobgetter_operation_stages (
            run_id TEXT NOT NULL, stage TEXT NOT NULL, state TEXT NOT NULL,
            reserved INTEGER NOT NULL, actual INTEGER, started TEXT NOT NULL,
            ended TEXT, detail TEXT, PRIMARY KEY(run_id,stage)
        );
    """)


def reserve_in_transaction(conn, kind, amount, maximum, date=None):
    """Caller holds BEGIN IMMEDIATE. None means accounting only; finite limits are enforced."""
    date = date or day()
    used = conn.execute("SELECT used FROM jobgetter_daily_budget WHERE day=? AND kind=?",
                        (date,kind)).fetchone()
    count = max(0,amount if maximum is None else min(amount,maximum-(used[0] if used else 0)))
    if count:
        conn.execute("""INSERT INTO jobgetter_daily_budget VALUES(?,?,?)
            ON CONFLICT(day,kind) DO UPDATE SET used=used+excluded.used""", (date,kind,count))
    return count


def start_run(conn):
    ident = secrets.token_hex(12)
    date = day()
    # Caller holds the operating-system lock. A previous run that never ended
    # is interrupted. Its reserved units remain charged conservatively.
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE jobgetter_operation_runs SET state='interrupted',ended=? WHERE state='running'", (stamp(),))
        conn.execute("UPDATE jobgetter_operation_stages SET state='interrupted',ended=? WHERE state='running'", (stamp(),))
        conn.execute("INSERT INTO jobgetter_operation_runs(id,day,started,state) VALUES(?,?,?,'running')",
                     (ident,date,stamp()))
        conn.commit()
        return ident,date
    except BaseException:
        conn.rollback()
        raise


def start_stage(conn, run_id, date, kind, maximum, amount):
    conn.execute("BEGIN IMMEDIATE")
    try:
        count=reserve_in_transaction(conn,kind,amount,maximum,date)
        conn.execute("""INSERT INTO jobgetter_operation_stages(run_id,stage,state,reserved,started)
            VALUES(?,?,?,?,?)""",(run_id,kind,"running" if count else "disabled" if maximum is None else "budget_exhausted",count,stamp()))
        conn.commit()
        return count
    except BaseException:
        conn.rollback()
        raise


def finish_stage(conn,run_id,date,kind,actual,state,detail):
    conn.execute("BEGIN IMMEDIATE")
    try:
        row=conn.execute("SELECT reserved,state FROM jobgetter_operation_stages WHERE run_id=? AND stage=?",
                         (run_id,kind)).fetchone()
        if not row or row["state"]!="running" or not 0<=actual<=row["reserved"]:
            raise ValueError("Invalid stage settlement")
        conn.execute("UPDATE jobgetter_daily_budget SET used=used-? WHERE day=? AND kind=?",
                     (row["reserved"]-actual,date,kind))
        conn.execute("""UPDATE jobgetter_operation_stages SET state=?,actual=?,ended=?,detail=?
            WHERE run_id=? AND stage=?""",(state,actual,stamp(),json.dumps(detail),run_id,kind))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def finish_run(conn,ident,state,report):
    conn.execute("UPDATE jobgetter_operation_runs SET state=?,ended=?,report=? WHERE id=?",
                 (state,stamp(),json.dumps(report),ident))
    conn.commit()


def usage(conn,cfg=None,date=None):
    limits=settings(cfg)
    from applypilot.apply import authority
    try:
        limits["application_attempts"]=authority.limit(cfg)
    except ValueError:
        limits["application_attempts"]=0  # Invalid autonomy policy blocks attempts.
    date=date or day()
    used={row[0]:row[1] for row in conn.execute("SELECT kind,used FROM jobgetter_daily_budget WHERE day=?",(date,))}
    # Keep daily counters for reporting; only actual application authorization
    # retains a hard local-calendar-day limit. Zero disables a work stage.
    return {k:{"used":used.get(k,0),
               "limit":v if k=="application_attempts" or v==0 else None,
               "remaining":max(0,v-used.get(k,0)) if k=="application_attempts" or v==0 else None,
               "enabled":v>0,"run_limit":v}
            for k,v in limits.items() if k not in ("review_items","min_score","cloud_requests","discovery_interval_minutes") and k not in LIFECYCLE_KEYS}

def scoring_activity(conn,date=None):
    """Distinguish validated assessments, failures and unsettled reservations."""
    date=date or day()
    result={"successful":0,"failed":0,"unclassified":0,"in_flight":0,
            "interrupted":0,"cloud_requests":0,"local_requests":0,"routes_known":0}
    for row in conn.execute("""SELECT s.state,s.reserved,s.actual,s.detail FROM jobgetter_operation_stages s
        JOIN jobgetter_operation_runs r ON r.id=s.run_id WHERE r.day=? AND s.stage='scoring_jobs'""",(date,)):
        state,reserved,actual,raw=row
        if state=="running":
            result["in_flight"]+=reserved
            continue
        if state=="interrupted":
            result["interrupted"]+=reserved
            continue
        try:
            detail=json.loads(raw or "{}")
            if not isinstance(detail,dict):
                detail={}
        except (ValueError,TypeError):
            detail={}
        total=actual or 0
        good=detail.get("scored",0)
        bad=detail.get("errors",0)
        if type(good) is not int or type(bad) is not int or min(good,bad)<0 or good+bad>total:
            good=bad=0
        result["successful"]+=good
        result["failed"]+=bad
        result["unclassified"]+=total-good-bad
        if "cloud_requests" in detail and "local_requests" in detail:
            result["cloud_requests"]+=detail["cloud_requests"]
            result["local_requests"]+=detail["local_requests"]
            result["routes_known"]+=total
    return result


@contextmanager
def process_lock(path):
    """Kernel-owned lock, released on exit/crash. Never delete the lock file."""
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("a+b") as f:
        f.seek(0,2)
        if f.tell()==0:
            f.write(b"\0")
            f.flush()
        f.seek(0)
        import os
        try:
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Another JobGetter operation is active for this data directory") from None
        try:
            yield
        finally:
            f.seek(0)
            if os.name=="nt":
                msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(f.fileno(),fcntl.LOCK_UN)
