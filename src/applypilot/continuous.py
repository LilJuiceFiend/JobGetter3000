"""Opt-in continuous mode in the local GUI process, never a submission daemon."""
from __future__ import annotations
import time
from applypilot import operations, operations_budget as budget
from applypilot.config import load_search_config
from applypilot.database import init_db

ORDER=("verification_jobs","material_jobs","scoring_jobs","enrichment_jobs","discovery_runs")
CAPS={"verification_jobs":5,"material_jobs":3,"scoring_jobs":20,"enrichment_jobs":10,"discovery_runs":1}
IDLE=120
ERROR=900
DISCOVERY=300
MAX_WAIT=300

def run(stop_requested,wait,notify,progress,update=lambda _:None,
        clock=time.monotonic,config=load_search_config,connection=init_db,run_cycle=operations.run):
    """Each cycle uses bounded batches, durable accounting and the process lock.

    Wait is interruptible by the GUI stop/wake event. Cooldowns are session-local;
    provider-specific pauses and usage records remain durable. No network
    work is repeated immediately after an error or an empty cycle.
    """
    next_due={k:0.0 for k in ORDER}
    cooling=set()
    cycles=0
    totals={k:0 for k in ORDER}
    day=None
    def wake_review():
        for k in ("verification_jobs","material_jobs","scoring_jobs","enrichment_jobs"):
            if k not in cooling:
                next_due[k]=min(next_due[k],clock())

    while not stop_requested():
        cfg=config()
        conn=connection()
        budget.initialize(conn)
        today=budget.day()
        if day!=today:
            if day is not None:
                notify("New local calendar day; daily usage reporting renewed.")
                progress()
            day=today
            # Midnight changes reporting only; never clear cooldowns.
        usage=budget.usage(conn,cfg,day)
        now=clock()
        ready=[k for k in ORDER if usage[k]["enabled"] and next_due[k]<=now]
        if not ready:
            possible=[next_due[k]-now for k in ORDER if usage[k]["enabled"]]
            delay=max(1,min(MAX_WAIT,min(possible) if possible else MAX_WAIT))
            reason="Waiting for available work" if possible else "All work stages disabled; waiting for settings changes"
            update({"phase":"waiting","reason":reason,"next_check_seconds":round(delay),"cycles":cycles,"attempts":dict(totals)})
            notify(reason+" (next check in "+str(round(delay))+"s).")
            woken=wait(delay)
            if woken and not stop_requested():
                # New review decisions may make material work available. Do not
                # override error backoff, discovery interval or disabled stages.
                wake_review()
            continue
        cycles+=1
        update({"phase":"working","reason":"Processing bounded work batches","stages":ready,"cycles":cycles,"attempts":dict(totals)})
        notify("Continuous cycle "+str(cycles)+": "+", ".join(ready))
        try:
            report,_=run_cycle(conn=conn,cfg=cfg,notify=notify,stop_requested=stop_requested,
                               progress=progress,stage_order=ready,stage_caps=CAPS)
        except Exception as exc:
            # A lock collision or report failure is not a reason to spin.
            notify("Continuous cycle deferred: "+type(exc).__name__)
            for k in ready:
                next_due[k]=clock()+ERROR
                cooling.add(k)
            continue
        for k in ready:
            result=report["stages"].get(k,{})
            actual=result.get("actual",0)
            totals[k]+=actual
            state=result.get("state")
            # Discovery source failures already have durable per-source backoff.
            # Do not delay healthy independent sources because one provider failed.
            if state=="failed" or (state=="partial" and not
                                   (k=="discovery_runs" and result.get("attempted",0)>0)):
                next_due[k]=clock()+ERROR
                cooling.add(k)
            else:
                cooling.discard(k)
                if k=="discovery_runs":
                    next_due[k]=clock()+60*budget.settings(cfg)["discovery_interval_minutes"]
                elif k=="verification_jobs":
                    next_due[k]=clock()+max(60,IDLE)
                elif k=="enrichment_jobs" and result.get("enriched",0)>0:
                    next_due[k]=clock()
                    if "scoring_jobs" not in cooling:
                        next_due["scoring_jobs"]=clock()
                elif actual==0:
                    next_due[k]=clock()+IDLE
                else:
                    next_due[k]=clock()
        if stop_requested():
            break
        # Always yield briefly, even for productive cycles.
        if wait(1) and not stop_requested():
            wake_review()
    update({"phase":"stopped","reason":"Continuous work stopped","cycles":cycles,"attempts":dict(totals)})
    return {"status":"stopped","cycles":cycles,"attempts":totals}
