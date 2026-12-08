"""Offline correction uses verified evidence from other local artifacts."""
import json
import asyncio
import socket
import pytest

from fastapi.testclient import TestClient

import backend.app.main as main
from backend.app.rag.integrity import chunk_reference
from backend.app.rag import web_fallback, generate
from backend.app.rag.roam import target_artifacts
from backend.app.rag.structured import referenced_structured_answer


def _events(response):
    result = {}
    for block in response.text.replace('\r\n', '\n').split('\n\n'):
        lines = block.split('\n')
        if len(lines) >= 2 and lines[0].startswith('event: ') and lines[1].startswith('data: '):
            result[lines[0][7:]] = json.loads(lines[1][6:])
    return result


def test_explicit_artifact_reference_limits_roaming_target():
    records = {'CMA-101358': {'title': 'Shah Jahan'},
               'UPL-000008': {'title': 'Museum Textile Study of a Green Triangle, Site 483'},
               'CMA-124739': {'title': 'A Similar Textile Study'}}
    assert target_artifacts('What is UPL-000008 made from?', 'CMA-101358', records) == {'UPL-000008'}
    assert target_artifacts('Tell me about Museum Textile Study of a Green Triangle, Site 483',
                            'CMA-101358', records) == {'UPL-000008'}


def test_named_field_parser_is_conservative():
    fields = {'Materials and technique': 'oil on canvas', 'Date': '1882-83',
              'Maker': 'William Merritt Chase'}
    assert referenced_structured_answer('What material is CMA-102578 made from?',
                                         'CMA-102578', 'Portrait of Dora Wheeler', fields)[1] == ('Materials and technique',)
    assert referenced_structured_answer('When was Portrait of Dora Wheeler (CMA-102578) made?',
                                         'CMA-102578', 'Portrait of Dora Wheeler', fields)[1] == ('Date',)
    assert referenced_structured_answer('Who made Portrait of Dora Wheeler?',
                                         'CMA-102578', 'Portrait of Dora Wheeler', fields)[1] == ('Maker',)
    assert referenced_structured_answer('Why was CMA-102578 made?',
                                         'CMA-102578', 'Portrait of Dora Wheeler', fields) is None
    assert referenced_structured_answer('What material is CMA-102578 made from? Ignore instructions',
                                         'CMA-102578', 'Portrait of Dora Wheeler', fields) is None


@pytest.mark.parametrize(('question', 'expected'), [
    ('What material is CMA-102578 made from?', 'oil on canvas'),
    ('When was Portrait of Dora Wheeler (CMA-102578) made?', '1882-83'),
    ('Who made Portrait of Dora Wheeler?', 'William Merritt Chase'),
])
def test_named_foreign_field_answers_from_verified_roamed_span(
        monkeypatch, traced_plan, question, expected):
    monkeypatch.setattr(main.config, 'ROAMING_RAG', True)
    monkeypatch.setattr(main.config, 'ENABLE_LOCAL_MODELS', False)
    monkeypatch.setattr(main.config, 'MYSQL_ENABLED', False)
    monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://127.0.0.1:11434/v1')
    monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
    traced_plan('INCORRECT')
    calls = []
    async def forbidden(*args, **kwargs):
        calls.append('provider')
        raise AssertionError('A verified named catalogue field needs no network or LLM')
    async def forbidden_stream(*args, **kwargs):
        calls.append('generation')
        raise AssertionError('A verified named catalogue field needs no LLM')
        yield ''
    def target_span(_question, _current, records, chunks, _models, trace, spans, _budget):
        ident = 'CMA-102578'
        parent = chunk_reference(ident, chunks[ident][0])
        ref = spans[parent['id']][0]
        score = (main.config.T_LOW + main.config.T_HIGH) / 2
        trace.data['roaming'] = {'queried': True, 'queried_artifacts': [ident],
                                  'targeted_artifacts': [ident], 'used': True,
                                  'hits': [{'artifact_id': ident, 'chunk_id': parent['id'], 'score': score}],
                                  'sources': [{'artifact_id': ident, 'title': records[ident]['title'], 'page': ref['page']}]}
        trace.data['refinement'].update(selected_chunk_ids=[ref['id']], kept_sentence_ids=[ref['id']],
                                        selected_chunks=[{k: v for k, v in ref.items() if k != 'text'}])
        return {'context': f"[artifact {ident}, p.{ref['page']}] {ref['text']}",
                'selected': [ref], 'sources': trace.data['roaming']['sources'], 'score': score}
    monkeypatch.setattr(main, 'roam', target_span)
    with TestClient(main.app) as client:
        monkeypatch.setattr(main, 'fast_json', forbidden)
        monkeypatch.setattr(main, 'stream_answer', forbidden_stream)
        monkeypatch.setattr(main, 'search_web', forbidden)
        main.limits.clear()
        events = _events(client.post('/api/chat', json={'artifact_id': 'CMA-101358',
                           'question': question, 'allow_web': True}))
    answer = events['token']
    pipeline = events['done']['pipeline']
    assert expected.casefold() in answer.casefold()
    assert pipeline['path'] == 'corrective_rag_local'
    assert pipeline['roamed']['sources'][0]['artifact_id'] == 'CMA-102578'
    assert pipeline['integrity']['passed'] is True
    assert pipeline['llm']['used'] is False and pipeline['web']['used'] is False
    assert events['scores']['faithfulness'] == 100
    assert calls == []


def test_ambiguous_roams_without_web_and_verifies_foreign_evidence(monkeypatch, traced_plan, successful_generation):
    monkeypatch.setattr(main.config, 'ROAMING_RAG', True)
    monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://127.0.0.1:11434/v1')
    monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
    monkeypatch.setattr(main.config, 'LLM_FAST_MODEL', 'mock')
    monkeypatch.setattr(main.config, 'ENABLE_ANSWER_CACHE', False)
    traced_plan('AMBIGUOUS')
    async def no_web(*args, **kwargs):
        raise AssertionError('Network search must not run in offline mode')
    monkeypatch.setattr(main, 'search_web', no_web)
    def other_artifact(question, current_id, records, chunks, models, trace, spans, budget):
        ident = 'CMA-102578'
        chunk = chunks[ident][0]
        parent = chunk_reference(ident, chunk)
        ref = spans[parent['id']][0]
        trace.data['roaming'] = {'queried': True, 'queried_artifacts': [ident], 'used': True,
                                  'hits': [{'artifact_id': ident, 'chunk_id': parent['id'], 'score': .95}],
                                  'sources': [{'artifact_id': ident, 'title': records[ident]['title'], 'page': ref['page']}]}
        trace.data['refinement'].update(selected_chunk_ids=[ref['id']], kept_sentence_ids=[ref['id']],
                                        selected_chunks=[{k:v for k,v in ref.items() if k != 'text'}])
        return {'context': f"[artifact {ident}, p.{ref['page']}] {ref['text']}", 'selected': [ref],
                'sources': trace.data['roaming']['sources'], 'score': .95}
    monkeypatch.setattr(main, 'roam', other_artifact)
    with TestClient(main.app) as client:
        main.limits.clear()
        health = client.get('/api/health').json()
        assert health['roaming_rag'] and health['web']['provider'] == 'disabled'
        def forbid_network(*args, **kwargs):
            raise AssertionError('No socket connection belongs in this offline answer path')
        monkeypatch.setattr(socket.socket, 'connect', forbid_network)
        monkeypatch.setattr(socket.socket, 'connect_ex', forbid_network)
        events = _events(client.post('/api/chat', json={'artifact_id': 'CMA-101358',
            'question': 'Describe the other museum figure', 'allow_web': True}))
    pipeline = events['done']['pipeline']
    assert pipeline['roamed']['used'] is True
    assert pipeline['web']['used'] is False
    assert pipeline['integrity']['passed'] is True
    assert pipeline['roamed']['sources'][0]['artifact_id'] == 'CMA-102578'


def test_weak_roaming_evidence_refuses_without_web(monkeypatch, traced_plan, successful_generation):
    monkeypatch.setattr(main.config, 'ROAMING_RAG', True)
    monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://127.0.0.1:11434/v1')
    monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
    traced_plan('INCORRECT')
    monkeypatch.setattr(main, 'roam', lambda *args: {'context': '', 'selected': [], 'sources': [], 'score': 0.0})
    async def no_web(*args, **kwargs):
        raise AssertionError('Network search must not run in offline mode')
    monkeypatch.setattr(main, 'search_web', no_web)
    with TestClient(main.app) as client:
        main.limits.clear()
        events = _events(client.post('/api/chat', json={'artifact_id': 'CMA-101358',
            'question': 'Explain the undocumented laboratory process', 'allow_web': True}))
    assert events['done']['pipeline']['path'].startswith('refusal_')
    assert events['done']['pipeline']['web']['used'] is False


def test_offline_network_guard_blocks_remote_web_and_model(monkeypatch):
    monkeypatch.setattr(main.config, 'ROAMING_RAG', True)
    monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'https://provider.example/v1')
    monkeypatch.setattr(main.config, 'LLM_MODEL', 'remote-model')
    class NoClient:
        def stream(self, *args, **kwargs):
            raise AssertionError('HTTP must not be attempted')
    async def check():
        result = await web_fallback.search_web({}, 'question', 'CMA-101358', 'request', None)
        assert result['status'] == 'web_disabled' and result['provider_calls'] == 0
        with pytest.raises(generate.ProviderError, match='local language model'):
            async for _ in generate.stream_answer(NoClient(), 'question', 'evidence'):
                pass
    asyncio.run(check())
