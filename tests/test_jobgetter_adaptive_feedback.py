import json
import pytest
from applypilot import adaptive_feedback as adaptive, preferences, operations_review
from applypilot.database import init_db,close_connection
from applypilot.materials import posting_hash
from applypilot.apply import workflow
from applypilot.scoring.batch import score_batch
from applypilot.discovery.board_adapters import query_slice,queries
from test_jobgetter_pass4 import POST,insert

@pytest.fixture
def db(tmp_path):
    path=tmp_path/"feedback.db"
    conn=init_db(path)
    workflow.setup(conn)
    operations_review.initialize(conn)
    yield conn
    close_connection(path)

def job(db,n,title):
    url="https://example.invalid/job/"+str(n)
    insert(db,{**POST,"url":url,"application_url":None,"title":title,"site":"fixture"})
    return workflow.job_for(db,url)

def save(db,j,rating,reasons,note="",reject=False):
    adaptive.save(db,j,rating,note,posting_hash(j),reasons,reject)

def test_reject_and_feedback_are_atomic_and_reversible(db):
    a=job(db,1,"Java Developer")
    with pytest.raises(ValueError):
        adaptive.save(db,a,"poor","note","stale",["stack"],True)
    assert not preferences.load(db)[0]
    save(db,a,"poor",["stack"],"Not my stack",True)
    assert preferences.load(db)[0][a["url"]]["reasons"]==["stack"]
    assert adaptive.not_dismissed([a],db)==[]
    assert not operations_review.approved(db,a)
    operations_review.decide(db,a["url"],"restore")
    assert adaptive.not_dismissed([a],db)==[a]
    save(db,a,"clear",[])
    assert not preferences.load(db)[0]
    assert not adaptive.reasons_for(db)

def test_compensation_rejection_not_generalized_to_technology(db):
    a=job(db,1,"C# API Developer")
    b=job(db,2,"C# API Engineer")
    c=job(db,3,"C# API Specialist")
    save(db,a,"poor",["salary"],reject=True)
    save(db,b,"poor",["location"],reject=True)
    model=preferences.load(db)
    assert preferences.rank(c,model)["adjustment"]==0
    assert preferences.rank(a,model)["adjustment"]==-1
    assert len(adaptive.snapshot(db)["examples"])==2

def test_adaptive_discovery_uses_only_configured_queries_and_keeps_baseline(db):
    cfg={"queries":[{"query":"Java Developer"},{"query":"C# API Developer"},{"query":"Python Developer"}]}
    assert adaptive.query_plan(cfg,adaptive.snapshot(db),4)==(cfg,4)
    for i in (1,2):
        save(db,job(db,i,"C# API Developer"),"excellent",[],"private text never sent")
    for i in (3,4):
        save(db,job(db,i,"Java Developer"),"irrelevant",["stack"],reject=True)
    data=adaptive.snapshot(db)
    plan,attempt=adaptive.query_plan(cfg,data,3)
    assert query_slice(plan,attempt,1)==["C# API Developer"]
    assert set(queries(plan))==set(queries(cfg))
    assert "private text" not in json.dumps(plan)
    explored=[]
    for i in (1,2,4):
        baseline,n=adaptive.query_plan(cfg,data,i)
        explored.extend(query_slice(baseline,n,1))
    assert explored==queries(cfg)
    assert queries(cfg)[0]=="Java Developer"

def test_feedback_notes_are_local_and_not_candidate_facts(db):
    old=job(db,1,"C# API Developer")
    new=job(db,2,"C# API Engineer")
    unrelated=job(db,3,"Accountant")
    save(db,old,"poor",["role"],"Private preference note",True)
    data=adaptive.snapshot(db)
    class Router:
        last_route="local"
        def complete(self,task,local,cloud,validate,max_tokens):
            self.cloud=cloud
            self.payload=json.loads(local[1]["content"])
            return validate(json.dumps([{"id":0,"score":8,"keywords":[],"reasoning":"Suitable."}])),"fixture"
    r=Router()
    result=score_batch(r,"Original resume","Anonymous summary",[new],feedback=data)[0]
    assert r.cloud is None
    assert r.payload["candidate_facts"]=="Original resume"
    assert r.payload["related_preference_examples"][0]["user_note"]=="Private preference note"
    assert result["score"]==8
    assert "Private preference examples supplied" in result["reasoning"]
    score_batch(r,"Original resume","Anonymous summary",[unrelated],feedback=data)
    assert r.cloud is not None
    assert "related_preference_examples" not in r.payload
    assert not adaptive.relevant(data,[old])
