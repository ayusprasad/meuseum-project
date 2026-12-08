"""Phase 3 resilience tests: Ollama faults, disconnect cancellation, bounded LLM queue, cache races, atomic writes."""
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
import backend.app.main as main
from backend.app.db.sqlite_util import atomic_write_json
from backend.app.rag.generate import ProviderError, request_stats, stream_answer
from backend.app.rag.trace import PipelineTrace, append_trace


def _parse_sse(text):
    out = []
    kind = None
    for line in text.splitlines():
        if line.startswith('event: '):
            kind = line[7:]
        elif line.startswith('data: ') and kind:
            out.append((kind, json.loads(line[6:])))
    return out


def test_ollama_midstream_drop_and_first_token_timeout(monkeypatch):
    monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://provider.invalid/v1')
    monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
    monkeypatch.setattr(main.config, 'FIRST_TOKEN_TIMEOUT_S', 0.15)

    # 1. Slow/hung stream before first token -> ProviderError
    async def slow_handler(_req):
        class SlowStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                await asyncio.sleep(0.5)
                yield b'data: {"choices":[{"delta":{"content":"late"}}]}\n\n'
        return httpx.Response(200, stream=SlowStream())

    async def run_slow():
        async with httpx.AsyncClient(transport=httpx.MockTransport(slow_handler)) as c:
            with pytest.raises(ProviderError, match='too long'):
                async for _ in stream_answer(c, 'q', 'ctx'):
                    pass
    asyncio.run(run_slow())

    # 2. Mid-stream network error after 1st token -> ProviderError (never fabricates answer)
    async def drop_handler(_req):
        class DropStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"choices":[{"delta":{"content":"Partial"}}]}\n\n'
                raise httpx.ReadError('connection reset')
        return httpx.Response(200, stream=DropStream())

    async def run_drop():
        async with httpx.AsyncClient(transport=httpx.MockTransport(drop_handler)) as c:
            chunks = []
            with pytest.raises(ProviderError):
                async for tok in stream_answer(c, 'q', 'ctx'):
                    chunks.append(tok)
            assert chunks == ['Partial']
    asyncio.run(run_drop())


def test_native_ollama_404_reloads_once(monkeypatch):
    monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://127.0.0.1:11434/v1')
    monkeypatch.setattr(main.config, 'LLM_MODEL', 'museum-guide:1.5b')
    calls = []

    async def handler(request):
        body = json.loads(request.content)
        calls.append((len(calls), body.get('stream')))
        if len(calls) == 1:
            return httpx.Response(404, json={'error': 'model unloaded'})
        if len(calls) == 2:
            return httpx.Response(200, json={'message': {'content': 'ready'}})
        return httpx.Response(200, text=json.dumps({'model': 'museum-guide:1.5b', 'message': {'content': 'Recovered.'}, 'done': True, 'prompt_eval_count': 10, 'eval_count': 2}) + '\n')

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            toks = [t async for t in stream_answer(c, 'q', 'ctx')]
            assert ''.join(toks) == 'Recovered.'
    asyncio.run(run())
    assert len(calls) == 3


def test_grader_failure_falls_back_conservatively(monkeypatch):
    async def warm(*args, **kwargs):
        yield 'ready'
    monkeypatch.setattr(main, 'stream_answer', warm)
    with TestClient(main.app) as client:
        main.limits.clear()
        main.state['cache'].clear()
        monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://provider.invalid/v1')
        monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
        monkeypatch.setattr(main.config, 'ENABLE_ANSWER_CACHE', False)
        monkeypatch.setattr(main.config, 'ENABLE_WEB_FALLBACK', False)

        class M:
            pass
        monkeypatch.setitem(main.state, 'models', M())

        def ambig_plan(q, chunks, models, ident, trace=None):
            if trace is not None:
                trace.data['vector_db'].update(queried=True, artifact_id=ident, hits=[{'chunk_id': 'x'}], chunk_ids=['x'], pages=[1])
                trace.data['crag_label'] = 'AMBIGUOUS'
            return {'branch': 'AMBIGUOUS', 'score': 0.5, 'ranked': [(0.5, chunks[1])]}

        monkeypatch.setattr(main, 'plan', ambig_plan)
        monkeypatch.setattr(main, 'select_verified_context', lambda ident, q, ranked, b, trace, spans: ('ctx', [1], [
            {'id': 'x', 'artifact_id': ident, 'page': 1, 'section': '', 'text': chunks_text(ident), 'text_sha256': 'h'}
        ]))
        monkeypatch.setattr(main, 'pre_generation_gate', lambda *a, **kw: {'passed': True, 'checks': [{'name': 'ok', 'ok': True}]})

        async def fail_fast_json(*a, **kw):
            raise ProviderError('grader timed out')

        monkeypatch.setattr(main, 'fast_json', fail_fast_json)
        r = client.post('/api/chat', json={'artifact_id': 'CMA-101358', 'question': 'Tell me a subtle detail'})
        ev = _parse_sse(r.text)
        done = dict(ev)['done']
        assert done['pipeline']['path'] == 'refusal_no_llm'


def chunks_text(ident):
    return main.state['chunks'][ident][0]['text']


def test_client_disconnect_releases_llm_slot_and_stops_stream(monkeypatch):
    async def warm(*args, **kwargs):
        yield 'ready'
    monkeypatch.setattr(main, 'stream_answer', warm)

    async def run():
        async with main.lifespan(main.app):
            main.limits.clear()
            main.state['cache'].clear()
            monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://provider.invalid/v1')
            monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
            monkeypatch.setattr(main.config, 'ENABLE_ANSWER_CACHE', False)
            monkeypatch.setattr(main.config, 'ENABLE_WEB_FALLBACK', False)
            monkeypatch.setattr(main, 'plan', lambda q, c, m, ident, trace=None: {'branch': 'CORRECT', 'score': 0.9, 'ranked': [(0.9, c[1])]})
            monkeypatch.setattr(main, 'select_verified_context', lambda *a: ('ctx', [1], [{'id': 'x', 'text': 'ctx'}]))
            monkeypatch.setattr(main, 'pre_generation_gate', lambda *a, **kw: {'passed': True, 'checks': []})

            closed = asyncio.Event()

            async def endless_stream(*a, **kw):
                try:
                    yield 'first '
                    await asyncio.sleep(5)
                    yield 'never'
                finally:
                    closed.set()

            monkeypatch.setattr(main, 'stream_answer', endless_stream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as client:
                async with client.stream('POST', '/api/chat', json={'artifact_id': 'CMA-101358', 'question': 'Explain this sculpture'}) as resp:
                    async for line in resp.aiter_lines():
                        if 'first ' in line:
                            break
            await asyncio.sleep(0.05)
            assert main.state['llm_gate']['active'] == 0
            assert main.state['chat_active'] == 0

    asyncio.run(run())


def test_bounded_llm_queue_fifo_and_busy_limit(monkeypatch):
    monkeypatch.setattr(main.config, 'MAX_CONCURRENT_LLM', 1)
    monkeypatch.setattr(main.config, 'MAX_LLM_QUEUE', 1)

    async def run():
        async with main.lifespan(main.app):
            main.limits.clear()
            main.state['cache'].clear()
            monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://provider.invalid/v1')
            monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
            monkeypatch.setattr(main.config, 'ENABLE_ANSWER_CACHE', False)
            monkeypatch.setattr(main.config, 'ENABLE_WEB_FALLBACK', False)
            monkeypatch.setattr(main, 'plan', lambda q, c, m, ident, trace=None: {'branch': 'CORRECT', 'score': 0.9, 'ranked': [(0.9, c[1])]})
            monkeypatch.setattr(main, 'select_verified_context', lambda *a: ('ctx', [1], [{'id': 'x', 'text': 'ctx'}]))
            monkeypatch.setattr(main, 'pre_generation_gate', lambda *a, **kw: {'passed': True, 'checks': []})
            monkeypatch.setattr(main, 'score_answer', lambda *a, **kw: {'status':'ready','method':'test','calibrated':True,'faithfulness':100,'estimated_accuracy':95,'sentence_support':[{'sentence':'Answered cleanly.','supported':True}],'supported_count':1,'unsupported_count':0,'scored_sentence_count':1,'hallucination_check':'Passed','unsupported_claims':[],'sources':{'museum':[1],'web':[],'structured':False}})

            release = asyncio.Event()
            entered = asyncio.Event()

            async def slow_stream(*a, **kw):
                stats = request_stats.get()
                stats['llm_calls'] += 1
                stats['generation_calls'] = 1
                stats['response_model'] = 'mock'
                stats['usage'] = {'prompt_tokens': 5, 'completion_tokens': 3}
                entered.set()
                await release.wait()
                yield 'Answered cleanly.'

            monkeypatch.setattr(main, 'stream_answer', slow_stream)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test', timeout=15) as client:
                t1 = asyncio.create_task(client.post('/api/chat', json={'artifact_id': 'CMA-101358', 'question': 'Explain style one'}))
                await entered.wait()
                t2 = asyncio.create_task(client.post('/api/chat', json={'artifact_id': 'CMA-101358', 'question': 'Explain style two'}))
                await asyncio.sleep(0.05)
                t3 = asyncio.create_task(client.post('/api/chat', json={'artifact_id': 'CMA-101358', 'question': 'Explain style three'}))
                r3 = await t3
                assert 'busy' in r3.text.lower()
                release.set()
                r1, r2 = await asyncio.gather(t1, t2)
                assert 'Answered cleanly.' in r1.text
                assert 'branch": "queued"' in r2.text or '"branch":"queued"' in r2.text.replace(' ', '')
                assert 'Answered cleanly.' in r2.text
                assert main.state['llm_gate']['active'] == 0

    asyncio.run(run())


def test_concurrent_6_sessions_no_cache_or_trace_races(monkeypatch, tmp_path):
    import shutil
    shutil.copy2(main.config.DATA / 'museum.db', tmp_path / 'museum.db')
    monkeypatch.setattr(main.config, 'DATA', tmp_path)
    # This test exercises request concurrency and trace/cache writes, not the
    # optional FAISS/transformer indexes. Keep its temporary DB self-contained.
    monkeypatch.setattr(main.config, 'ENABLE_LOCAL_MODELS', False)
    monkeypatch.setattr(main.config, 'MAX_CONCURRENT_LLM', 3)
    monkeypatch.setattr(main.config, 'MAX_LLM_QUEUE', 12)

    async def run():
        async with main.lifespan(main.app):
            main.limits.clear()
            main.state['cache'].clear()
            monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://provider.invalid/v1')
            monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
            monkeypatch.setattr(main.config, 'ENABLE_ANSWER_CACHE', True)
            monkeypatch.setattr(main.config, 'ENABLE_WEB_FALLBACK', False)
            monkeypatch.setattr(main, 'plan', lambda q, c, m, ident, trace=None: {'branch': 'CORRECT', 'score': 0.9, 'ranked': [(0.9, c[1])]})
            monkeypatch.setattr(main, 'select_verified_context', lambda ident, q, ranked, b, trace, spans: ('ctx', [1], [{'id': 'x', 'text': 'ctx'}]))
            monkeypatch.setattr(main, 'pre_generation_gate', lambda *a, **kw: {'passed': True, 'checks': []})

            async def fast_stream(*a, **kw):
                stats = request_stats.get()
                stats['llm_calls'] += 1
                stats['generation_calls'] = 1
                stats['response_model'] = 'mock'
                stats['usage'] = {'prompt_tokens': 5, 'completion_tokens': 4}
                await asyncio.sleep(0.01)
                yield 'Bronze sculpture from museum record.'

            monkeypatch.setattr(main, 'stream_answer', fast_stream)
            artifacts = ['CMA-101358', 'CMA-159840', 'CMA-128067', 'CMA-128073', 'CMA-128391', 'CMA-124128']
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test', timeout=20) as client:
                async def session_worker(idx, ident):
                    for turn in range(4):
                        q = 'What materials were used?' if turn == 0 else ('What is the weather?' if turn == 1 else f'Describe object {turn % 2}')
                        resp = await client.post('/api/chat', json={'artifact_id': ident, 'question': q, 'session_id': f'stress-{idx}'})
                        assert resp.status_code == 200 and 'event: done' in resp.text and 'event: scores' in resp.text
                await asyncio.gather(*(session_worker(i, ident) for i, ident in enumerate(artifacts)))
            traces = (tmp_path / 'traces.jsonl').read_text(encoding='utf8').splitlines()
            assert len(traces) == 24
            for ln in traces:
                assert json.loads(ln)['request_id']
            assert main.state['llm_gate']['active'] == 0

    asyncio.run(run())


def test_atomic_writes_survive_process_kill(tmp_path):
    target = tmp_path / 'quota.json'
    atomic_write_json(target, {'date': '2026-12-06', 'count': 1, 'cap': 80})
    code = (
        "import time, pathlib, sys; sys.path.insert(0, r'" + str(Path(__file__).resolve().parents[2]) + "');"
        "from backend.app.db.sqlite_util import atomic_write_json;"
        "p = pathlib.Path(sys.argv[1]);\n"
        "for i in range(2, 5000):\n"
        "    atomic_write_json(p, {'date': '2026-12-06', 'count': i, 'cap': 80})\n"
    )
    proc = subprocess.Popen([sys.executable, '-c', code, str(target)])
    time.sleep(0.15)
    proc.kill()
    proc.wait()
    data = json.loads(target.read_text(encoding='utf8'))
    assert data['cap'] == 80 and data['count'] >= 1
