import json
import threading
import pytest
from fastapi.testclient import TestClient
import backend.app.main as main
from backend.app.rag.generate import request_stats
from backend.app.scoring.worker import ScoringWorker


def events(response):
    result=[]
    for block in response.text.split('\n\n'):
        lines=block.splitlines()
        if len(lines)>1 and lines[0].startswith('event: ') and lines[1].startswith('data: '):
            result.append((lines[0][7:],json.loads(lines[1][6:])))
    return result


@pytest.fixture
def client(monkeypatch,successful_generation):
    monkeypatch.setattr(main.config,'LLM_BASE_URL','http://provider.invalid/v1')
    monkeypatch.setattr(main.config,'LLM_MODEL','mock')
    monkeypatch.setattr(main.config,'ENABLE_ANSWER_CACHE',False)
    with TestClient(main.app) as c:
        main.limits.clear()
        yield c


def ask(client,question):
    return events(client.post('/api/chat',json={'artifact_id':'CMA-101358','question':question,'session_id':'test-session'}))


@pytest.mark.parametrize('case',['structured','correct','refusal'])
def test_scores_follow_done_for_every_path(client,traced_plan,case):
    if case=='correct':traced_plan()
    question={'structured':'What materials were used?','correct':'Describe the figure on the horse','refusal':'What is the weather on Mars?'}[case]
    response=ask(client,question);names=[x[0] for x in response];scores=dict(response)['scores']
    assert names.index('status')<names.index('token')<names.index('done')<names.index('scores')
    assert names.index('scores')==names.index('done')+1
    assert scores['status']=='ready'
    if case=='refusal':assert scores['faithfulness'] is None and scores['refusal']=={'refused':True,'reason_code':'off_topic'} and scores['estimated_accuracy'] is None and scores['calibrated'] is False
    elif case=='structured':assert scores['estimated_accuracy'] is None and scores['calibrated'] is False
    else:assert 0<=scores['faithfulness']<=100 and scores['estimated_accuracy'] is None and scores['calibrated'] is False
    if case=='structured':assert scores['sources']['structured'] and scores['faithfulness']>=80


def test_fabricated_answer_is_never_streamed(client,monkeypatch,traced_plan):
    traced_plan()
    calls=[]
    async def fake(*args,**kwargs):
        calls.append(kwargs.get('strict',False))
        stats=request_stats.get();stats['llm_calls']+=1;stats['generation_calls']=1
        stats['response_model']='mock';stats['usage']={'prompt_tokens':20,'completion_tokens':8}
        trace=kwargs['trace']; trace.data['generation']['chunk_ids']=list(trace.data['refinement']['selected_chunk_ids'])
        trace.data['generation']['evidence']=list(trace.data['refinement']['selected_chunks'])
        yield 'Zephyria invented this object in 987654.'
    monkeypatch.setattr(main,'stream_answer',fake)
    response=ask(client,'Describe the figure on the horse')
    streamed=''.join(x for kind,x in response if kind=='token')
    scores=dict(response)['scores']
    assert calls==[False,True]
    assert 'Zephyria' not in streamed and scores['refusal']['refused']


def test_unavailable_does_not_break_stream(client,monkeypatch):
    monkeypatch.setattr(main.state['scoring'],'submit',lambda *args:None)
    response=ask(client,'What materials were used?')
    assert [x[0] for x in response][-2:]==['done','scores']
    assert dict(response)['scores']['status']=='unavailable'


def test_scorer_timeout_still_finishes_stream(client,monkeypatch):
    from concurrent.futures import Future
    monkeypatch.setattr(main.state['scoring'],'submit',lambda *args:Future())
    response=ask(client,'What materials were used?')
    assert [x[0] for x in response][-2:]==['done','scores']
    scores=dict(response)['scores']
    assert {key:value for key,value in scores.items() if key!='qa_id'}=={'status':'unavailable','reason':'Scoring timed out'}


def test_worker_has_no_queue_and_limits_session():
    worker=ScoringWorker();started=threading.Event();release=threading.Event()
    try:
        job=worker.submit('one',lambda:(started.set(),release.wait(3)))
        assert started.wait(1) and worker.submit('one',lambda:None) is None and worker.submit('two',lambda:None) is None
        release.set();job.result(timeout=2)
        assert worker.submit('one',lambda:42).result(timeout=2)==42
    finally:release.set();worker.close()
