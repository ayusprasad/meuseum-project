import threading

from fastapi.testclient import TestClient

from backend.app import main


class LoadedModels:
    embed = object()


def test_health_and_chat_report_background_warmup(monkeypatch):
    from backend.app import config

    started = threading.Event()
    release = threading.Event()

    def slow_load(records):
        started.set()
        release.wait(5)
        return LoadedModels(), None, None

    monkeypatch.setattr(config, 'ENABLE_LOCAL_MODELS', True)
    monkeypatch.setattr(config, 'BACKGROUND_MODEL_STARTUP', True)
    monkeypatch.setattr(config, 'UPLOAD_ENABLED', False)
    monkeypatch.setattr(config, 'LLM_BASE_URL', '')
    monkeypatch.setattr(config, 'LLM_MODEL', '')
    monkeypatch.setattr(main, '_load_local_resources', slow_load)
    try:
        with TestClient(main.app) as client:
            assert started.wait(2)
            health = client.get('/api/health').json()
            assert health['readiness']['database'] == 'ready'
            assert health['readiness']['models'] == 'warming'

            response = client.post('/api/chat', json={
                'artifact_id': 'CMA-101358',
                'question': 'Describe the figure on the horse',
                'allow_web': False,
            })
            assert response.status_code == 200
            assert 'event: status' in response.text and '"branch": "warming"' in response.text
            assert 'event: error' in response.text and 'warming up' in response.text
    finally:
        release.set()


def test_deep_health_reports_safe_local_probe_results(monkeypatch):
    from backend.app import access, config

    monkeypatch.setattr(config, 'ENABLE_LOCAL_MODELS', False)
    monkeypatch.setattr(config, 'LLM_BASE_URL', '')
    monkeypatch.setattr(config, 'LLM_MODEL', '')
    assert access._policy('/api/health/deep', 'GET') == 'MANAGER'
    with TestClient(main.app) as client:
        result = client.get('/api/health/deep')
        assert result.status_code == 200
        payload = result.json()
        assert payload['sqlite']['ok'] is True
        assert payload['mysql']['enabled'] is False
        assert payload['ollama']['configured'] is False
        assert 'sqlite_ms' in payload['timings_ms'] and 'mysql_ms' in payload['timings_ms']
    with TestClient(main.app, client=('198.51.100.20', 54123)) as remote:
        assert remote.get('/api/health/deep').status_code == 403
