import asyncio
import json
import threading
import time
from fastapi.testclient import TestClient
import backend.app.main as main

def test_warm_dedup_skip_and_failure(monkeypatch):
    started=threading.Event();release=threading.Event();calls=[]
    async def warm(client,prefix):
        calls.append(prefix);started.set()
        while not release.is_set():await asyncio.sleep(.01)
    async def startup(client,question,context):yield 'ready'
    monkeypatch.setattr(main,'stream_answer',startup)
    monkeypatch.setattr(main,'warm_prefix',warm)
    with TestClient(main.app) as client:
        first=client.post('/api/artifacts/CMA-101358/warm');assert first.json()['status']=='scheduled'
        assert started.wait(3)
        assert client.post('/api/artifacts/CMA-101358/warm').json()['status']=='busy'
        release.set()
        deadline=time.time()+3
        while not main.state.get('last_warmed') and time.time()<deadline:time.sleep(.02)
        assert client.post('/api/artifacts/CMA-101358/warm').json()['status']=='already warm'
        assert len(calls)==1
        main.state['chat_active']=1
        assert client.post('/api/artifacts/CMA-102578/warm').json()['status']=='busy'
        main.state['chat_active']=0
        assert client.post('/api/artifacts/unknown/warm').status_code==404

def test_status_arrives_before_token_and_field_has_no_model(monkeypatch):
    async def startup(client,question,context):yield 'ready'
    monkeypatch.setattr(main,'stream_answer',startup)
    monkeypatch.setattr(main.config,'DEBUG_TRACE',True)
    with TestClient(main.app) as client:
        main.limits.clear()
        response=client.post('/api/chat',json={'artifact_id':'CMA-101358','question':'What materials were used?'})
        assert response.text.index('event: status')<response.text.index('event: token')
        trace=next(json.loads(line[6:]) for block in response.text.split('\n\n') if block.startswith('event: trace') for line in block.splitlines() if line.startswith('data: '))
        assert trace['branch']=='structured_fast_path' and trace['llm_calls']==0
        assert trace['status_ms']<300
        metrics=client.get('/api/metrics').json()
        assert metrics['chat_requests']>=1 and metrics['cache_hit_rate'] is None

def test_failed_warm_is_silent(monkeypatch):
    async def startup(client,question,context):yield 'ready'
    async def fail(client,prefix):raise main.ProviderError('unavailable')
    monkeypatch.setattr(main,'stream_answer',startup);monkeypatch.setattr(main,'warm_prefix',fail)
    with TestClient(main.app) as client:
        main.limits.clear()
        assert client.post('/api/artifacts/CMA-101358/warm').json()['status']=='scheduled'
        deadline=time.time()+3
        while main.state['warm_task'] and not main.state['warm_task'].done() and time.time()<deadline:time.sleep(.02)
        assert main.state['warm_task'].done() and main.state['warm_task'].exception() is None
        assert client.get('/api/artifacts/CMA-101358').status_code==200

def test_cache_metrics_count_hits(monkeypatch):
    async def answer(*args,**kwargs):yield 'This artwork depicts a figure on a horse.'
    monkeypatch.setattr(main,'stream_answer',answer)
    monkeypatch.setattr(main.config,'ENABLE_ANSWER_CACHE',True)
    evidence={'page':1,'text':'This artwork depicts a figure on a horse.','section':'catalogue'}
    monkeypatch.setattr(main,'plan',lambda *args:{'branch':'CORRECT','score':1,'context':'','pages':[1],'ranked':[(1,evidence)]})
    with TestClient(main.app) as client:
        main.limits.clear()
        for _ in range(2):
            assert client.post('/api/chat',json={'artifact_id':'CMA-101358','question':'Describe the figure on the horse'}).status_code==200
        metrics=client.get('/api/metrics').json()
        assert metrics['cache_hits']==1 and metrics['cache_eligible']==2 and metrics['cache_hit_rate']==.5
