from applypilot import operations_budget as budget
from applypilot.database import init_db,close_connection
from applypilot.scoring import retry
from applypilot.jobgetter_router import Quota
from applypilot.materials import posting_hash
from test_jobgetter_pass4 import POST,insert

def test_uncapped_work_accounting_and_diagnostics(tmp_path):
    path=tmp_path/"work.db"
    conn=init_db(path)
    try:
        budget.initialize(conn)
        first,day=budget.start_run(conn)
        assert budget.start_stage(conn,first,day,"scoring_jobs",None,1000)==1000
        budget.finish_stage(conn,first,day,"scoring_jobs",1000,"partial",{"scored":900,"errors":100,"cloud_requests":100,"local_requests":150})
        second,_=budget.start_run(conn)
        assert budget.start_stage(conn,second,day,"scoring_jobs",None,20)==20
        info=budget.scoring_activity(conn,day)
        assert info["successful"]==900 and info["failed"]==100 and info["in_flight"]==20
        assert info["cloud_requests"]==100 and info["local_requests"]==150
        budget.start_run(conn)
        assert budget.scoring_activity(conn,day)["interrupted"]==20
        assert budget.usage(conn,date=day)["scoring_jobs"]["used"]==1020
        assert budget.usage(conn,date=day)["scoring_jobs"]["limit"] is None
        assert budget.usage(conn,date=day)["application_attempts"]["limit"] is not None
    finally:
        close_connection(path)

def test_score_retry_is_revision_bound_and_exponential(tmp_path):
    path=tmp_path/"retry.db"
    conn=init_db(path)
    try:
        insert(conn,POST)
        job=dict(conn.execute("SELECT * FROM jobs").fetchone())
        retry.initialize(conn)
        assert retry.defer(conn,job,"ValueError",now=100)==900
        conn.commit()
        assert retry.due(conn,[job],now=999)==[]
        assert retry.due(conn,[job],now=1000)==[job]
        assert retry.defer(conn,job,"ValueError",now=1000)==1800
        conn.commit()
        changed={**job,"full_description":"new revision"}
        assert retry.due(conn,[changed],now=1001)==[changed]
        retry.clear(conn,job["url"],posting_hash(job))
        conn.commit()
        assert retry.due(conn,[job],now=1001)==[job]
    finally:
        close_connection(path)

def test_cloud_shared_rolling_cap_survives_restart(tmp_path):
    now=[100000.0]
    path=tmp_path/"quota.db"
    a=Quota(path,clock=lambda:now[0],daily_requests=1)
    assert a.reserve("gemini-3.5-flash-lite",100)==(True,0)
    b=Quota(path,clock=lambda:now[0],daily_requests=1)
    assert b.reserve("gemini-3.1-flash-lite",100)==(False,None)
    now[0]+=86401
    assert b.reserve("gemini-3.1-flash-lite",100)==(True,0)
    c=Quota(path,clock=lambda:now[0],daily_requests=0)
    assert c.reserve("gemini-3.5-flash-lite",100)==(False,None)
