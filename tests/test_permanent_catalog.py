import asyncio
import hashlib
import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import backend.app.main as main
from ingest.manage import manage_artifact
from ingest.runtime import ingest_new_document
from test_runtime_upload import FakeEmbed, counts, pdf_bytes, upload_env


def events(response):
    assert response.status_code == 200, response.text
    result = {}
    for block in response.text.split('\n\n'):
        lines = block.splitlines()
        if len(lines) >= 2 and lines[0].startswith('event: ') and lines[1].startswith('data: '):
            result.setdefault(lines[0][7:], []).append(json.loads(lines[1][6:]))
    return result


def enable_answer(monkeypatch, traced_plan):
    traced_plan()
    monkeypatch.setattr(main.config, 'LLM_BASE_URL', 'http://provider.invalid/v1')
    monkeypatch.setattr(main.config, 'LLM_MODEL', 'mock')
    monkeypatch.setattr(main.config, 'ENABLE_ANSWER_CACHE', False)


def test_upload_ask_then_other_visitor_after_restart(upload_env, monkeypatch, traced_plan, successful_generation):
    raw = pdf_bytes('Public Sapphire Lantern', 'seven sapphire petals')
    with TestClient(main.app) as visitor_a:
        main.limits.clear(); main.upload_limits.clear()
        enable_answer(monkeypatch, traced_plan)
        ev = events(visitor_a.post('/api/upload-and-ask', files={'file': ('lantern.pdf', raw, 'application/pdf')}, data={'question': 'Describe the seven sapphire petals'}))
        assert not ev.get('error')
        phases = [s.get('phase') for s in ev['status']]
        assert all(phase in phases for phase in ['validating','checking_duplicates','indexing','ready'])
        ident = next(s['artifact_id'] for s in ev['status'] if s.get('status') == 'added')
        assert ev['done'][0]['pipeline']['integrity']['passed'] is True
        assert ev['sources'][0] and ev['scores'][0]['status'] == 'ready'
        item = visitor_a.get('/api/artifacts/' + ident).json()
        assert item['source']=='uploaded' and item['uploaded_at']
        qr = main.state['records'][ident]['payload']
    with TestClient(main.app) as visitor_b:
        main.limits.clear()
        assert not visitor_b.cookies
        assert visitor_b.post('/api/match', json={'payload': qr}).json()['artifact_id'] == ident
        assert visitor_b.post('/api/match', json={'payload': ident}).json()['artifact_id'] == ident
        assert visitor_b.get('/api/artifacts/' + ident).json() == item
        assert visitor_b.get(item['pdf_url']).status_code == 200
        ev = events(visitor_b.post('/api/chat', json={'artifact_id': ident, 'question': 'Describe the seven sapphire petals', 'allow_web': False}))
        assert ev['done'][0]['pipeline']['integrity']['passed'] and ev['sources'][0]


def test_concurrent_duplicate_has_one_public_id(upload_env):
    incoming = upload_env/'uploads'/'incoming'
    incoming.mkdir(parents=True)
    raw = pdf_bytes('Shared Turquoise Astrolabe', 'turquoise rings')
    paths = [incoming/'a.pdf', incoming/'renamed.pdf']
    for path in paths: path.write_bytes(raw)
    before = counts(upload_env)[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(lambda p: ingest_new_document(p, data=upload_env, embed=FakeEmbed()), paths))
    assert sorted(r['status'] for r in result) == ['added','duplicate']
    assert len({r['artifact_id'] for r in result}) == 1
    assert counts(upload_env)[0] == before+1
    with sqlite3.connect(upload_env/'museum.db') as db:
        assert db.execute('SELECT count(*) FROM artifacts WHERE original_sha256=?',(hashlib.sha256(raw).hexdigest(),)).fetchone()[0] == 1
        assert any(row[1]=='artifacts_original_sha256' and row[2] for row in db.execute('PRAGMA index_list(artifacts)'))


def test_duplicate_upload_and_ask_uses_existing_artifact(upload_env, monkeypatch, traced_plan, successful_generation):
    raw = pdf_bytes('Public Amber Clock', 'amber clock face')
    with TestClient(main.app) as client:
        main.limits.clear(); main.upload_limits.clear()
        original = client.post('/api/upload', files={'files':('clock.pdf',raw,'application/pdf')}).json()['results'][0]
        enable_answer(monkeypatch,traced_plan)
        result = events(client.post('/api/upload-and-ask', files={'file':('another-name.pdf',raw,'application/pdf')}, data={'question':'Describe the amber clock face'}))
        duplicate = next(s for s in result['status'] if s.get('status')=='duplicate')
        assert duplicate['artifact_id']==original['artifact_id'] and duplicate['artifact_url']
        assert result['done'][0]['pipeline']['integrity']['passed']


def test_unpublish_delete_restore_and_approval(upload_env, monkeypatch, traced_plan, successful_generation):
    monkeypatch.setattr(main.config,'UPLOAD_REQUIRE_ADMIN_APPROVAL',True)
    with TestClient(main.app) as client:
        main.limits.clear(); main.upload_limits.clear()
        result = client.post('/api/upload', files={'files':('pending.pdf',pdf_bytes('Pending Jade Globe','jade meridians'),'application/pdf')}).json()['results'][0]
        ident = result['artifact_id']
        assert result['publication']=='pending'
        assert client.get('/api/artifacts/'+ident).status_code==409
        ev = events(client.post('/api/chat',json={'artifact_id':ident,'question':'Describe the meridians'}))
        assert ev['status'][0]['branch']=='preparing' and not successful_generation
        manage_artifact(ident,'approve',upload_env)
        assert client.get('/api/artifacts/'+ident).status_code==200
        for action in ['unpublish','delete']:
            manage_artifact(ident,action,upload_env)
            assert client.get('/api/artifacts/'+ident).status_code==404
            assert client.post('/api/match',json={'payload':ident}).status_code==404
            assert client.post('/api/chat',json={'artifact_id':ident,'question':'Describe it'}).status_code==404
            assert client.get(result['pdf_url']).status_code==404
            assert not client.get('/api/artifacts?search='+ident).json()['items']
            manage_artifact(ident,'restore',upload_env)
            assert client.post('/api/match',json={'payload':ident}).json()['artifact_id']==ident
        with pytest.raises(ValueError): manage_artifact('CMA-101358','delete',upload_env)
        enable_answer(monkeypatch,traced_plan)
        assert events(client.post('/api/chat',json={'artifact_id':ident,'question':'Describe the jade meridians','allow_web':False}))['done'][0]['pipeline']['integrity']['passed']


def test_offline_ingest_preserves_upload_rows_and_files(upload_env, monkeypatch):
    incoming=upload_env/'uploads'/'incoming'; incoming.mkdir(parents=True)
    (incoming/'vessel.pdf').write_bytes(pdf_bytes('Permanent Sapphire Vessel','sapphire panels'))
    result=ingest_new_document(incoming/'vessel.pdf',data=upload_env,embed=FakeEmbed())
    ident=result['artifact_id']
    with sqlite3.connect(upload_env/'museum.db') as db:
        before=db.execute('SELECT * FROM artifacts WHERE id=?',(ident,)).fetchone()
    paths=[upload_env/'documents'/result['pdf_url'].split('/')[-1], upload_env/'vectors'/f'{ident}.faiss', upload_env/'vectors'/f'{ident}.bm25.json']
    hashes=[hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
    dataset=upload_env/'base-input'; dataset.mkdir()
    shutil.copy2(paths[0],dataset/paths[0].name)
    import ingest.__main__ as offline
    monkeypatch.setattr(offline,'DATA',upload_env)
    monkeypatch.setenv('DATASET_DIR',str(dataset))
    monkeypatch.setenv('ENABLE_LOCAL_MODELS','false')
    monkeypatch.setenv('ENRICH_WITH_LLM','false')
    offline.main()
    with sqlite3.connect(upload_env/'museum.db') as db:
        assert db.execute('SELECT * FROM artifacts WHERE id=?',(ident,)).fetchone()==before
    assert [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]==hashes


def test_restore_into_fresh_store_is_answerable(upload_env, monkeypatch, traced_plan, successful_generation):
    from scripts.backup_data import stage_backup
    with TestClient(main.app) as client:
        main.limits.clear(); main.upload_limits.clear()
        result=client.post('/api/upload',files={'files':('restored.pdf',pdf_bytes('Restorable Ruby Compass','ruby needle'),'application/pdf')}).json()['results'][0]
    backup=upload_env/'archive'; stage_backup(backup)
    restored=upload_env/'fresh-store'; shutil.copytree(backup,restored)
    monkeypatch.setattr(main.config,'DATA',restored)
    monkeypatch.setattr(main.config,'UPLOAD_DIR',restored/'uploads')
    enable_answer(monkeypatch,traced_plan)
    with TestClient(main.app) as visitor:
        main.limits.clear()
        ident=result['artifact_id']
        assert visitor.get('/api/artifacts/'+ident).status_code==200
        ev=events(visitor.post('/api/chat',json={'artifact_id':ident,'question':'Describe the ruby needle','allow_web':False}))
        assert ev['done'][0]['pipeline']['integrity']['passed'] and ev['sources'][0]


def test_upload_hourly_limit_is_configured(upload_env, monkeypatch):
    monkeypatch.setattr(main.config,'UPLOAD_RATE_LIMIT_PER_HOUR',1)
    with TestClient(main.app) as client:
        main.limits.clear(); main.upload_limits.clear()
        raw=pdf_bytes('Rate Limited Globe','bronze horizon')
        assert client.post('/api/upload',files={'files':('one.pdf',raw,'application/pdf')}).status_code==200
        assert client.post('/api/upload',files={'files':('two.pdf',raw,'application/pdf')}).status_code==429


def test_concurrent_http_uploads_and_failed_ingest_are_not_partial(upload_env, monkeypatch):
    with TestClient(main.app) as client:
        main.limits.clear(); main.upload_limits.clear()
        raw=pdf_bytes('Shared Silver Planetarium','silver constellation')
        before=counts(upload_env)[0]
        def upload(name):
            return client.post('/api/upload',files={'files':(name,raw,'application/pdf')}).json()['results'][0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(upload,['visitor-a.pdf','visitor-b.pdf']))
        assert {r['status'] for r in results}=={'added','duplicate'}
        assert len({r['artifact_id'] for r in results})==1 and counts(upload_env)[0]==before+1
        import faiss
        monkeypatch.setattr(faiss,'write_index',lambda *_: (_ for _ in ()).throw(RuntimeError('simulated crash')))
        bad=client.post('/api/upload',files={'files':('failure.pdf',pdf_bytes('Hidden Failure Specimen','violet specimens'),'application/pdf')}).json()['results'][0]
        assert bad['status']=='rejected' and counts(upload_env)[0]==before+1
        assert client.get('/api/artifacts?search=Hidden%20Failure').json()['items']==[]
        assert not main.state['preparing']


def test_live_approve_qr_payload_variants_cache_invalidation_and_unpublish(upload_env, monkeypatch, traced_plan, successful_generation):
    from backend.app import access
    monkeypatch.setattr(main.config, 'UPLOAD_REQUIRE_ADMIN_APPROVAL', True)
    monkeypatch.setattr(access, 'enabled', lambda: False)
    with TestClient(main.app) as staff, TestClient(main.app) as visitor_b:
        main.limits.clear(); main.upload_limits.clear()
        raw = pdf_bytes('Emerald Astrolabe Profile', 'engraved brass retes and silver pointers')
        up = staff.post('/api/upload', files={'files': ('astrolabe.pdf', raw, 'application/pdf')}).json()['results'][0]
        ident = up['artifact_id']
        assert up['publication'] == 'pending'

        # Simulating indexing-in-flight state yields friendly 409 "still being prepared" on match, artifact, and chat
        main.state['preparing'].add(ident)
        try:
            r_prep = visitor_b.post('/api/match', json={'payload': ident})
            assert r_prep.status_code == 409
            assert 'still being prepared' in r_prep.json()['message'].lower()
            assert visitor_b.get('/api/artifacts/' + ident).status_code == 409
            ev_prep = events(visitor_b.post('/api/chat', json={'artifact_id': ident, 'question': 'Describe it'}))
            assert ev_prep['status'][0]['branch'] == 'preparing'
        finally:
            main.state['preparing'].discard(ident)

        # Pre-seed a stale cache entry for this artifact ID before approval
        main.state['cache'][(ident, 'describe the engraved brass retes')] = {
            'answer': 'STALE_ANSWER_MUST_NOT_BE_SERVED',
            'pages': [1],
            'request_id': 'stale',
            'context': '',
            'chunks': [],
            'scores': {'status': 'ready', 'faithfulness': 100},
            'provenance': {'vector_db': {}, 'generation': {}, 'integrity': {'passed': True, 'checks': []}},
        }

        # Approve through the real management endpoint (without restart, even with MYSQL_ENABLED=false)
        app_resp = staff.post(f'/api/curator/uploads/{ident}/approve')
        assert app_resp.status_code == 200, app_resp.text
        assert app_resp.json()['publication'] == 'published'
        assert (ident, 'describe the engraved brass retes') not in main.state['cache']

        # Every QR payload shape ever produced resolves immediately from a fresh-cookie visitor
        for payload in (
            main.state['records'][ident]['payload'],
            f'https://10.240.23.179:5173/artifact/{ident}',
            f'http://10.240.23.179:8765/e/{ident}',
            f'http://old-lan.local:5174/artifact/{ident}/?utm_source=qr#section',
            f'/artifact/{ident}',
            f'/e/{ident}',
            ident,
            f'  {ident.lower()} \n',
        ):
            m = visitor_b.post('/api/match', json={'payload': payload, 'source': 'upload'})
            assert m.status_code == 200 and m.json()['artifact_id'] == ident, (payload, m.text)

        assert visitor_b.get('/api/artifacts/' + ident).status_code == 200
        assert any(item['id'] == ident for item in visitor_b.get('/api/artifacts?search=' + ident).json()['items'])

        enable_answer(monkeypatch, traced_plan)
        ev = events(visitor_b.post('/api/chat', json={'artifact_id': ident, 'question': 'Describe the engraved brass retes', 'allow_web': False}))
        assert 'STALE_ANSWER_MUST_NOT_BE_SERVED' not in ''.join(ev.get('token', []))
        assert ev['done'][0]['pipeline']['integrity']['passed'] and ev['sources'][0]

        # Unpublish immediately revokes scan, artifact fetch, collection visibility, and chat gracefully
        unpub = staff.post(f'/api/curator/uploads/{ident}/unpublish')
        assert unpub.status_code == 200
        m_unpub = visitor_b.post('/api/match', json={'payload': ident})
        assert m_unpub.status_code == 404
        assert 'not currently available' in m_unpub.json()['message'].lower()
        assert visitor_b.get('/api/artifacts/' + ident).status_code == 404
        assert visitor_b.post('/api/chat', json={'artifact_id': ident, 'question': 'Describe it'}).status_code == 404
        assert not any(item['id'] == ident for item in visitor_b.get('/api/artifacts?search=' + ident).json()['items'])

        # Restore immediately makes everything live again
        assert staff.post(f'/api/curator/uploads/{ident}/restore').status_code == 200
        assert visitor_b.post('/api/match', json={'payload': f'http://legacy-host:8765/e/{ident}'}).json()['artifact_id'] == ident
        assert visitor_b.get('/api/artifacts/' + ident).status_code == 200
        ev2 = events(visitor_b.post('/api/chat', json={'artifact_id': ident, 'question': 'Describe the engraved brass retes', 'allow_web': False}))
        assert ev2['done'][0]['pipeline']['integrity']['passed'] and ev2['sources'][0]
