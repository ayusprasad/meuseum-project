"""Phase 3 resilience tests: global errors, timeouts, index 503, media fallback, path traversal, config validation."""
import asyncio
import logging
import pytest
from fastapi.testclient import TestClient
import backend.app.main as main


@pytest.fixture
def client(monkeypatch):
    async def warm(*args, **kwargs):
        yield 'ready'
    monkeypatch.setattr(main, 'stream_answer', warm)
    with TestClient(main.app, raise_server_exceptions=False) as c:
        main.limits.clear()
        yield c


def test_global_exception_and_request_id_json(client, monkeypatch):
    monkeypatch.setitem(main.state, 'records', None)  # induce TypeError inside /api/artifacts
    r = client.get('/api/artifacts/CMA-101358')
    assert r.status_code == 500
    assert r.headers.get('x-request-id')
    body = r.json()
    assert body['code'] == 'internal_error' and body['request_id'] == r.headers['x-request-id']
    assert 'Traceback' not in r.text and '<html' not in r.text.lower()


def test_request_timeout_returns_504_json(client, monkeypatch):
    monkeypatch.setattr(main.config, 'REQUEST_TIMEOUT_S', 0.05)

    def slow_decode(_data):
        import time
        time.sleep(0.25)
        return 'ok'

    monkeypatch.setattr(main, 'decode_image', slow_decode)
    r = client.post('/api/decode-qr', files={'file': ('a.png', b'\x89PNG\r\n\x1a\n', 'image/png')})
    assert r.status_code == 504
    body = r.json()
    assert body['code'] == 'request_timeout' and body['request_id']


def test_corrupt_index_returns_safe_503(client, monkeypatch):
    monkeypatch.setattr(main.config, 'ENABLE_LOCAL_MODELS', True)
    monkeypatch.setitem(main.state, 'index_error', 'Local vector store failed to load. Run scripts/doctor.ps1.')
    r = client.post('/api/chat', json={'artifact_id': 'CMA-101358', 'question': 'What materials were used?'})
    assert r.status_code == 503
    assert r.json()['code'] == 'http_503' and 'doctor.ps1' in r.json()['message']
    h = client.get('/api/health').json()
    assert h['status'] == 'degraded' and 'index_error' in h


def test_missing_media_placeholder_webp_fallback_and_traversal(client, tmp_path, monkeypatch, caplog):
    img_dir = tmp_path / 'images'
    qrs_dir = tmp_path / 'qrs'
    img_dir.mkdir()
    qrs_dir.mkdir()
    (img_dir / 'CMA-FALLBACK.png').write_bytes(b'\x89PNG\r\n\x1a\nfakepng')
    monkeypatch.setattr(main.config, 'DATA', tmp_path)

    with caplog.at_level(logging.WARNING):
        miss = client.get('/media/images/CMA-MISSING.webp')
    assert miss.status_code == 200 and 'image/svg+xml' in miss.headers['content-type']
    assert 'Missing media file' in caplog.text

    fb = client.get('/media/images/CMA-FALLBACK.webp')
    assert fb.status_code == 200 and fb.content.startswith(b'\x89PNG')
    assert 'max-age=86400' in fb.headers.get('cache-control', '')

    for bad in ('/media/images/../../.env', '/media/images/..%5C..%5C.env', '/media/other/x.png', '/media/images/a%00b.webp'):
        resp = client.get(bad)
        assert resp.status_code in (400, 404)


def test_config_validation_rules(monkeypatch, caplog):
    import backend.app.config as cfg
    monkeypatch.setattr(cfg, 'T_LOW', 0.9)
    monkeypatch.setattr(cfg, 'T_HIGH', 0.5)
    with pytest.raises(ValueError, match='CRAG thresholds'):
        cfg.validate_config()
    monkeypatch.setattr(cfg, 'T_LOW', 0.25)
    monkeypatch.setattr(cfg, 'T_HIGH', 0.65)
    monkeypatch.setattr(cfg, 'STT_BACKEND', 'invalid')
    with pytest.raises(ValueError, match='STT_BACKEND'):
        cfg.validate_config()
    monkeypatch.setattr(cfg, 'STT_BACKEND', 'auto')
    monkeypatch.setattr(cfg, 'WEB_SEARCH_PROVIDER', 'tavily')
    monkeypatch.setattr(cfg, 'WEB_SEARCH_API_KEY', '')
    with caplog.at_level(logging.WARNING):
        cfg.validate_config()
    # A missing key now degrades through the keyless Wikipedia provider first,
    # with DDGS retained as its final fallback.
    assert cfg.WEB_SEARCH_PROVIDER == 'tavily'
