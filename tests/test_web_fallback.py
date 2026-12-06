import httpx
import pytest
import asyncio
from fastapi.testclient import TestClient
import backend.app.main as main
from backend.app.rag.web_fallback import search

@pytest.mark.parametrize('enabled,ontopic,branch,expected',[(False,True,'INCORRECT',False),(True,False,'INCORRECT',False),(True,True,'CORRECT',False),(True,True,'INCORRECT',False)])
def test_web_generation_is_reserved_for_later(monkeypatch,enabled,ontopic,branch,expected):
    async def warm(*args,**kwargs):yield 'ready'
    monkeypatch.setattr(main,'stream_answer',warm)
    with TestClient(main.app) as client:
        monkeypatch.setattr(main.config,'ENABLE_WEB_FALLBACK',enabled)
        monkeypatch.setattr(main.config,'LLM_BASE_URL','https://mock.invalid/v1')
        monkeypatch.setattr(main.config,'LLM_MODEL','mock')
        calls=[]
        async def fast(*args):return {'question':'object historical background','supported':ontopic}
        async def web(*args):calls.append('search');return {'url':'https://museum.example/source','snippet':'This object was made in ancient Italy.'}
        async def answer(*args,**kwargs):yield 'The object is described as ancient.'
        monkeypatch.setattr(main,'fast_json',fast);monkeypatch.setattr(main,'search_web',web);monkeypatch.setattr(main,'stream_answer',answer)
        n=[0]
        def plan(*args):
            n[0]+=1
            return {'branch':'INCORRECT' if n[0]==1 else branch,'score':.00002,'context':'','pages':[],'ranked':[]}
        monkeypatch.setattr(main,'plan',plan);main.limits.clear();main.state['cache'].clear()
        response=client.post('/api/chat',json={'artifact_id':'CMA-101358','question':'Explain its ceremonial background'})
        assert response.status_code==200
        assert bool(calls)==expected
        assert ('Outside museum records' in response.text)==expected
        if expected:assert 'https://museum.example/source' in response.text

def test_search_adapter_off_and_on(monkeypatch):
    from backend.app import config
    calls=[]
    async def handler(request):
        calls.append(str(request.url));return httpx.Response(200,json={'results':[{'url':'https://museum.example/item','snippet':'Museum information.'}]})
    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            monkeypatch.setattr(config,'WEB_SEARCH_URL','https://search.example/api')
            monkeypatch.setattr(config,'ENABLE_WEB_FALLBACK',False)
            assert await search(client,'history') is None and not calls
            monkeypatch.setattr(config,'ENABLE_WEB_FALLBACK',True)
            assert (await search(client,'history'))['url']=='https://museum.example/item' and len(calls)==1
    asyncio.run(check())
