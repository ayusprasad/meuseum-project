"""Phase 3 resilience tests: web circuit breaker, persistent quota, hostile pages, and 1000-case fuzzing per endpoint."""
import asyncio
import json
import random
import httpx
import pytest
from fastapi.testclient import TestClient
import backend.app.main as main
import backend.app.rag.web_fallback as web


def test_web_circuit_breaker_and_persistent_quota(monkeypatch, tmp_path):
    monkeypatch.setattr(main.config, 'DATA', tmp_path)
    monkeypatch.setattr(main.config, 'WEB_SEARCH_PROVIDER', 'tavily')
    monkeypatch.setattr(main.config, 'WEB_SEARCH_API_KEY', 'test-key')
    monkeypatch.setattr(main.config, 'WEB_DAILY_QUOTA', 3)
    web._CB_STATE.update(failures=0, opened_at=0.0)

    # Persistent quota survives re-reads
    assert web.quota_remaining() == 3
    assert web.increment_quota() is True
    assert web.increment_quota() is True
    assert web.quota_remaining() == 1
    assert web.increment_quota() is True
    assert web.increment_quota() is False
    assert json.loads((tmp_path / 'web_quota.json').read_text(encoding='utf8'))['count'] == 3

    # Circuit breaker falls back to ddgs after 3 primary failures
    class FailingPrimary:
        name = 'tavily'
        async def search(self, query):
            raise web.SearchFailure('503')

    ddgs_calls = []
    async def fake_ddgs(self, query):
        ddgs_calls.append(query)
        return ['https://museum.example/fallback']

    monkeypatch.setattr(web.DDGSProvider, 'search', fake_ddgs)
    fb = web.FallbackProvider(FailingPrimary())
    for _ in range(3):
        assert asyncio.run(fb.search('q')) == ['https://museum.example/fallback']
    assert web.circuit_open() is True
    assert asyncio.run(fb.search('q4')) == ['https://museum.example/fallback']
    assert len(ddgs_calls) == 4


def test_hostile_web_pages_bounded_and_dropped(monkeypatch):
    orig = httpx.AsyncClient
    # Public.example is deliberately used as a mock endpoint in this test.
    monkeypatch.setattr(main.config, 'WEB_ALLOW_DOMAINS', ('public.example',))

    # 1. Gzip-compressed response blocked
    async def gzip_handler(req):
        return httpx.Response(200, headers={'content-type': 'text/html', 'content-encoding': 'gzip'}, content=b'\x1f\x8b\x08\x00bomb')

    monkeypatch.setattr(web.httpx, 'AsyncClient', lambda **kw: orig(transport=httpx.MockTransport(gzip_handler), follow_redirects=False))
    with pytest.raises(web.UnsafeURL, match='compressed'):
        asyncio.run(web.fetch('https://public.example/bomb'))

    # 2. Redirect loop stopped at 3 hops
    async def loop_handler(req):
        return httpx.Response(302, headers={'location': 'https://public.example/loop'})

    monkeypatch.setattr(web.httpx, 'AsyncClient', lambda **kw: orig(transport=httpx.MockTransport(loop_handler), follow_redirects=False))
    with pytest.raises(web.UnsafeURL, match='redirect'):
        asyncio.run(web.fetch('https://public.example/loop'))

    # 3. Infinite / oversized stream stopped at WEB_MAX_BYTES
    monkeypatch.setattr(main.config, 'WEB_MAX_BYTES', 256)
    async def huge_handler(req):
        return httpx.Response(200, headers={'content-type': 'text/html'}, content=b'<html>' + b'A' * 1024 + b'</html>')

    monkeypatch.setattr(web.httpx, 'AsyncClient', lambda **kw: orig(transport=httpx.MockTransport(huge_handler), follow_redirects=False))
    with pytest.raises(web.UnsafeURL, match='too large'):
        asyncio.run(web.fetch('https://public.example/huge'))


def test_seeded_fuzzer_1000_cases_per_endpoint(monkeypatch):
    async def warm(*args, **kwargs):
        yield 'ready'
    monkeypatch.setattr(main, 'stream_answer', warm)
    monkeypatch.setattr(main.config, 'LLM_BASE_URL', '')
    monkeypatch.setattr(main.config, 'LLM_MODEL', '')
    monkeypatch.setattr(main.config, 'STT_BACKEND', 'server')
    monkeypatch.setattr(main.stt, 'available', lambda: True)

    rng = random.Random(20261206)
    samples = [
        '', '   ', '\x00', 'abc\x00def', '🎨🖼️✨', 'مرحبا بالعالم',
        'A' * 2500, 'A' * 5000, {'nested': [1, 2, {'deep': 'x'}]}, [1, 2, 3], 12345, None, True,
        '{"unclosed":', '<script>alert(1)</script>', '../../etc/passwd',
    ]

    def rand_str():
        choice = rng.choice(samples)
        if isinstance(choice, str) and rng.random() < 0.4:
            return choice + ''.join(chr(rng.randint(32, 126)) for _ in range(rng.randint(0, 40)))
        return choice

    with TestClient(main.app, raise_server_exceptions=False) as client:
        # 1. /api/match (1000 cases)
        for i in range(1000):
            main.limits.clear()
            if i % 5 == 0:
                r = client.post('/api/match', content=b'\xff\xfe\x00badjson', headers={'Content-Type': 'application/json'})
            else:
                r = client.post('/api/match', json={'payload': rand_str()} if i % 3 else {'wrong': rand_str()})
            assert r.status_code < 500
            if r.status_code >= 400:
                assert 'code' in r.json() and 'request_id' in r.json()

        # 2. /api/decode-qr (1000 cases)
        for i in range(1000):
            main.limits.clear()
            mime = rng.choice(['image/png', 'image/jpeg', 'image/gif', 'image/svg+xml', 'application/pdf', 'text/plain'])
            payload = rng.choice([b'', b'\x00' * 16, b'GIF89a\x01\x00\x01\x00\x00\x00\x00!', b'\x89PNG\r\n\x1a\ncorrupt', bytes(rng.getrandbits(8) for _ in range(rng.randint(1, 128)))])
            r = client.post('/api/decode-qr', files={'file': ('fuzz.bin', payload, mime)})
            assert r.status_code < 500 and 'code' in r.json() and 'request_id' in r.json()

        # 3. /api/chat (1000 cases)
        for i in range(1000):
            main.limits.clear()
            if i % 6 == 0:
                r = client.post('/api/chat', content=b'{bad json', headers={'Content-Type': 'application/json'})
            else:
                aid = rng.choice(['CMA-101358', 'UNKNOWN-999', '', 'a\x00b', 'X' * 200, 42])
                q = rand_str()
                r = client.post('/api/chat', json={'artifact_id': aid, 'question': q, 'history': rng.choice([[], [{'role': 'user', 'text': 'hi'}], 'bad'])})
            assert r.status_code < 500
            if r.status_code >= 400:
                assert 'code' in r.json() and 'request_id' in r.json()

        # 4. /api/stt (1000 cases exercising decode_audio on corrupt/empty/wrong-type inputs)
        for i in range(1000):
            main.limits.clear()
            main.stt_limits.clear()
            mime = rng.choice(['audio/wav', 'audio/webm', 'text/plain', 'application/octet-stream'])
            body = rng.choice([b'', b'\x00' * 10, b'RIFF\x00\x00\x00\x00WAVE', bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 64)))])
            r = client.post('/api/stt', content=body, headers={'Content-Type': mime})
            assert r.status_code < 500 and 'code' in r.json() and 'request_id' in r.json()
