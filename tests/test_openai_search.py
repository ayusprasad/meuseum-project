import asyncio
import json
import httpx
import pytest
from backend.app import config
from backend.app.rag import web_fallback as web
from backend.app.rag.openai_search import discover_urls


def transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: original(transport=httpx.MockTransport(handler), **kw))


def test_openai_uses_real_search_citations_not_generated_prose(monkeypatch):
    monkeypatch.setattr(config, 'OPENAI_API_KEY', 'test-only-not-a-real-key')
    def handler(req):
        assert str(req.url) == 'https://api.openai.com/v1/responses'
        assert req.headers['authorization'] == 'Bearer test-only-not-a-real-key'
        body = json.loads(req.content)
        assert body['store'] is False and body['tool_choice'] == 'required'
        assert body['max_tool_calls'] == 1 and body['tools'][0]['type'] == 'web_search'
        assert body['include'] == ['web_search_call.action.sources']
        return httpx.Response(200, json={'status': 'completed', 'output': [
            {'type': 'web_search_call', 'status': 'completed', 'action': {'sources': [
                {'url': 'https://en.wikipedia.org/wiki/Shah_Jahan'}, {'url': 'http://127.0.0.1/private'},
                {'url': 'https://en.wikipedia.org/wiki/Bad?api_key=secret'}, {'url': 'https://facebook.com/story'}]}},
            {'type': 'message', 'content': [{'text': 'Invented facts https://en.wikipedia.org/wiki/Fabricated', 'annotations': [
                {'type': 'url_citation', 'url': 'https://en.wikipedia.org/wiki/Shah_Jahan'}]}]},
        ]})
    transport(monkeypatch, handler)
    assert asyncio.run(discover_urls('Shah Jahan')) == ['https://en.wikipedia.org/wiki/Shah_Jahan']


@pytest.mark.parametrize('code', [401, 429, 500])
def test_openai_http_failures_do_not_leak_response_or_credentials(monkeypatch, code):
    monkeypatch.setattr(config, 'OPENAI_API_KEY', 'test-only-not-a-real-key')
    transport(monkeypatch, lambda req: httpx.Response(code, json={'error': 'private-provider-detail'}))
    with pytest.raises(web.SearchFailure, match='^OpenAI web search unavailable$') as err:
        asyncio.run(web.OpenAIProvider().search('topic'))
    assert 'private-provider-detail' not in str(err.value)


def test_openai_missing_key_does_not_call_api(monkeypatch):
    monkeypatch.setattr(config, 'OPENAI_API_KEY', '')
    monkeypatch.setattr(config, 'WEB_SEARCH_PROVIDER', 'openai')
    p = web.OpenAIProvider()
    with pytest.raises(web.SearchFailure, match='key missing'):
        asyncio.run(p.search('topic'))
    assert p.call_count == 0 and web.provider_chain_names() == ['wikipedia', 'ddgs']


def test_openai_auto_configuration_and_timeout_budget(monkeypatch):
    monkeypatch.setattr(config, 'OPENAI_API_KEY', 'test-only-not-a-real-key')
    monkeypatch.setattr(config, 'WEB_SEARCH_PROVIDER', 'auto')
    assert web.provider_chain_names() == ['openai', 'wikipedia', 'ddgs']
    health = web.web_runtime_config()
    assert health['provider'] == 'openai' and health['api_key_set']
    assert health['total_budget_s'] > config.OPENAI_WEB_TIMEOUT_S
    assert 'test-only-not-a-real-key' not in json.dumps(health)


def test_openai_prose_without_completed_search_is_rejected(monkeypatch):
    monkeypatch.setattr(config, 'OPENAI_API_KEY', 'test-only-not-a-real-key')
    transport(monkeypatch, lambda req: httpx.Response(200, json={'status': 'completed', 'output': [
        {'type': 'message', 'content': [{'text': 'I know the answer.'}]}]}))
    with pytest.raises(ValueError, match='No completed web search'):
        asyncio.run(discover_urls('topic'))
