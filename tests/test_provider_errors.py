import asyncio
import httpx
import pytest
from fastapi.testclient import TestClient
import backend.app.main as main
from backend.app.rag.generate import ThinkFilter,fast_json,request_stats

def test_thinking_filter_handles_split_tags():
    f=ThinkFilter()
    assert ''.join(f.feed(x) for x in ['Hello <th','ink>secret','</thi','nk> world'])+f.feed('',final=True)=='Hello  world'

def test_malformed_fast_json_makes_only_one_call(monkeypatch):
    from backend.app import config
    calls=[]
    async def handler(request):
        calls.append(1);return httpx.Response(200,json={'choices':[{'message':{'content':'not json'}}]})
    monkeypatch.setattr(config,'LLM_BASE_URL','https://mock.invalid/v1')
    monkeypatch.setattr(config,'LLM_FAST_MODEL','mock')
    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await fast_json(client,'Return {"supported": boolean}.',{}) is None
    asyncio.run(check());assert len(calls)==1

@pytest.fixture(scope='module')
def client():
    async def warm(client, question, context): yield 'ready'
    original=main.stream_answer
    main.stream_answer=warm
    try:
        with TestClient(main.app) as instance:
            main.stream_answer=original
            yield instance
    finally:
        main.stream_answer=original

@pytest.mark.parametrize('failure', ['timeout','unauthorized','rate_limit','not_found','empty'])
def test_stream_errors_are_sse_and_retryable(client, monkeypatch, failure):
    async def handler(request):
        if failure=='timeout': raise httpx.ReadTimeout('timeout',request=request)
        if failure=='empty': return httpx.Response(200,text='data: [DONE]\n\n')
        return httpx.Response({'unauthorized':401,'rate_limit':429,'not_found':404}[failure])
    monkeypatch.setattr(main.config,'LLM_BASE_URL','http://provider.invalid/v1')
    monkeypatch.setattr(main.config,'LLM_MODEL','mock')
    evidence={'page':1,'text':'The material of this object is bronze.','section':'catalogue'}
    monkeypatch.setattr(main,'plan',lambda *args:{'branch':'CORRECT','score':1,'context':'[page 1] bronze','pages':[1],'ranked':[(1,evidence)]})
    old=main.state['client'];main.state['client']=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    main.state['cache'].clear();main.limits.clear()
    response=client.post('/api/chat',json={'artifact_id':'CMA-101358','question':'material?'})
    assert response.status_code==200 and 'event: error' in response.text and 'retry' in response.text.lower()
    assert 'event: done' in response.text
    asyncio.run(main.state['client'].aclose());main.state['client']=old
