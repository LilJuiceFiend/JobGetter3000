"""Deterministic tests with fake clocks and no network/model calls."""
import threading
import pytest
from applypilot import continuous,operations,operations_budget as budget,database

@pytest.fixture
def db(tmp_path,monkeypatch):
    path=tmp_path/"jobs.db"
    monkeypatch.setenv("JOBGETTER_ROUTING","1")
    conn=database.init_db(path)
    yield conn
    database.close_connection(path)

def test_stage_caps_are_per_run_not_daily(db,tmp_path,monkeypatch):
    cfg={"jobgetter":{"operations":{"scoring_jobs":25}}}
    seen=[]
    def scoring(n):
        seen.append(n)
        return {"actual":n,"scored":n,"errors":0}
    # Only the real reservation/settlement path is tested, not model requests.
    for _ in range(3):
        operations.run(db,cfg,tmp_path/"ops",stages={"scoring_jobs":scoring},
                       notify=lambda _:None,stage_order=["scoring_jobs"],stage_caps={"scoring_jobs":20})
    assert seen==[20,20,20]
    assert budget.usage(db,cfg)["scoring_jobs"]["remaining"] is None
    assert budget.usage(db,cfg)["scoring_jobs"]["used"]==60
    assert budget.usage(db,cfg)["material_jobs"]["used"]==0

def simulate(db,details,waits_to_stop=4,signal_at=None,limits=None):
    cfg={"jobgetter":{"operations":limits or {"discovery_runs":2,"enrichment_jobs":20,"scoring_jobs":40,"material_jobs":6}}}
    now=[100.0]
    calls=[]; waits=[]; updates=[]; notes=[]
    def stopped():
        return len(waits)>=waits_to_stop
    def wait(seconds):
        waits.append(seconds)
        if signal_at==len(waits):
            now[0]+=1
            return True
        now[0]+=seconds
        return False
    def cycle(**kwargs):
        order=kwargs["stage_order"]
        calls.append((now[0],list(order),dict(kwargs["stage_caps"])))
        return {"stages":{k:details.get(k,{"actual":0,"state":"complete"}) for k in order}},None
    result=continuous.run(stopped,wait,notes.append,lambda:None,updates.append,
                          clock=lambda:now[0],config=lambda:cfg,connection=lambda:db,run_cycle=cycle)
    return calls,waits,updates,result

def test_empty_work_sleeps_and_discovery_is_spaced(db):
    calls,waits,updates,result=simulate(db,{})
    assert calls[0][1]==list(continuous.ORDER)
    assert calls[0][2]==continuous.CAPS
    assert waits[0]==1
    assert waits[1]>=100
    assert "discovery_runs" not in calls[1][1]
    assert any(u["phase"]=="waiting" for u in updates)
    assert result["status"]=="stopped"

def test_failure_cools_only_that_stage_and_wakeup_does_not_override(db):
    calls,waits,updates,result=simulate(db,{"scoring_jobs":{"actual":20,"state":"partial"}},signal_at=1)
    assert "scoring_jobs" in calls[0][1]
    assert "scoring_jobs" not in calls[1][1]
    assert "material_jobs" in calls[1][1]
    assert result["attempts"]["scoring_jobs"]==20

def test_all_budgets_disabled_sleeps_without_running_stages(db):
    calls,waits,updates,result=simulate(db,{},waits_to_stop=1,
        limits={k:0 for k in continuous.ORDER})
    assert calls==[]
    assert waits==[continuous.MAX_WAIT]
    assert updates[0]["phase"]=="waiting"

def test_continuous_can_accept_local_review_and_stop_while_waiting(tmp_path,monkeypatch):
    from applypilot import gui_controller
    monkeypatch.setattr(database,"DB_PATH",tmp_path/"jobs.db")
    ctl=gui_controller.Controller()
    monkeypatch.setattr(ctl,"refresh",lambda:None)
    monkeypatch.setattr(ctl,"refresh_checkpoint",lambda:None)
    entered=threading.Event()
    def fake(stop_requested,wait,notify,progress,update):
        update({"phase":"waiting","cycles":0})
        entered.set()
        while not stop_requested():
            wait(30)
        return {"status":"stopped"}
    monkeypatch.setattr(continuous,"run",fake)
    ctl.run_daily(continuous=True)
    try:
        assert entered.wait(3)
        assert ctl.status()["kind"]=="continuous"
        result=ctl.short_action("decision",lambda conn:{"status":"saved","prepare_approved":True})
        assert result["status"]=="saved" and ctl.status()["busy"]
        with pytest.raises(gui_controller.BusyError):
            ctl.short_action("source",lambda conn:None)
    finally:
        ctl.stop()
        ctl.thread.join(5)
    assert not ctl.thread.is_alive()
    assert not ctl.status()["busy"]
    assert ctl.status()["result"]["status"]=="stopped"

def test_score_ready_diagnostics_exclude_missing_and_protected(db):
    database.ensure_columns(db)
    for url,desc,score,state in [
        ("https://example.invalid/a","Full text",None,"keep"),
        ("https://example.invalid/b",None,None,"review"),
        ("https://example.invalid/c","Full text",None,"closed"),
        ("https://example.invalid/d","Full text",9,"keep"),
    ]:
        db.execute("INSERT INTO jobs(url,title,full_description,fit_score,jobgetter_state) VALUES(?,?,?,?,?)",
                   (url,"Developer",desc,score,state))
    db.commit()
    stats=database.get_stats(db)
    assert (stats["score_ready"],stats["needs_description"],stats["excluded_unscored"],stats["scored"])==(1,1,1,1)
    assert len(database.get_jobs_by_stage(db,"pending_score"))==1
