from fastapi.testclient import TestClient
import backend.app.main as main

def test_limits_cors_and_upload_validation(monkeypatch):
    async def warm(*args,**kwargs):yield 'ready'
    monkeypatch.setattr(main,'stream_answer',warm)
    with TestClient(main.app) as client:
        main.limits.clear()
        allowed_origin=main.config.CORS_ORIGINS[0] if main.config.CORS_ORIGINS else 'http://localhost:5173'
        good=client.options('/api/match',headers={'Origin':allowed_origin,'Access-Control-Request-Method':'POST'})
        bad=client.options('/api/match',headers={'Origin':'https://untrusted.example','Access-Control-Request-Method':'POST'})
        assert good.headers.get('access-control-allow-origin')==allowed_origin
        assert 'access-control-allow-origin' not in bad.headers
        oversized=client.post('/api/decode-qr',files={'file':('large.png',b'x'*(8*1024*1024+1),'image/png')})
        assert oversized.status_code==413
        assert client.post('/api/decode-qr',files={'file':('x.txt',b'a','text/plain')}).status_code==415
        main.limits.clear()
        for _ in range(120):assert client.get('/api/health').status_code==200
        assert client.get('/api/health').status_code==429

def test_match_uses_index_without_fetch(monkeypatch):
    async def warm(*args,**kwargs):yield 'ready'
    monkeypatch.setattr(main,'stream_answer',warm)
    with TestClient(main.app) as client:
        main.limits.clear()
        async def fail(*args,**kwargs):raise AssertionError('A QR payload was fetched')
        monkeypatch.setattr(main.state['client'],'get',fail)
        payload=main.state['records']['CMA-101358']['payload']
        assert client.post('/api/match',json={'payload':payload}).json()['artifact_id']=='CMA-101358'
