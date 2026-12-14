import asyncio
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException, Request
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import OperationalError

from backend.app import access, config, dashboard, reports
from backend.app.db import mysql as mysql_db
from backend.app.qa_logging import QALogger, purge_buffer


def test_manager_stream_recovers_after_mysql_read_failure(monkeypatch):
    """A temporary SQL failure must not close the manager's event stream."""
    monkeypatch.setattr(access, 'require', lambda *_args: None)
    reads = 0

    class EmptyResult:
        def mappings(self):
            return self

        def all(self):
            return []

    class EmptyConnection:
        def execute(self, _statement):
            return EmptyResult()

    @contextmanager
    def intermittent_connection():
        nonlocal reads
        reads += 1
        if reads == 1:
            raise ConnectionError('temporary MySQL outage')
        yield EmptyConnection()

    monkeypatch.setattr(mysql_db, 'rw_connection', intermittent_connection)

    class ConnectedRequest:
        async def is_disconnected(self):
            return False

    async def read_stream():
        response = await dashboard.scan_stream(ConnectedRequest())
        stream = response.body_iterator
        try:
            assert (await anext(stream)).startswith('retry: 2000')
            assert '"connected":false' in await anext(stream)
            assert '"connected":true' in await anext(stream)
        finally:
            await stream.aclose()

    asyncio.run(read_stream())
    assert reads == 2


def _make_temp_engines(tmp_path: Path):
    """Build isolated temporary RW and physical read-only SQLAlchemy SQLite engines with all analytics views."""
    db_file = tmp_path / 'analytics_test.db'
    rw = create_engine(f'sqlite:///{db_file.as_posix()}', future=True)
    mysql_db.metadata.create_all(rw)
    view_sqls = [
        """CREATE VIEW v_dashboard_artifacts AS SELECT id, title, source, object_type FROM artifact_catalog""",
        """CREATE VIEW v_dashboard_visitors AS SELECT DATE(created_at) AS day, COUNT(DISTINCT session_hash) AS visitors FROM scan_events GROUP BY DATE(created_at)""",
        """CREATE VIEW v_dashboard_scans AS SELECT id, artifact_id, session_hash, created_at, source FROM scan_events""",
        """CREATE VIEW v_dashboard_questions AS
           SELECT q.id, q.created_at, q.artifact_id, q.question, q.answer_status, q.faithfulness,
                  q.crag_band, q.roamed, q.total_ms, q.cache_hit, q.input_mode,
                  LENGTH(q.answer) AS answer_chars,
                  COALESCE(fb.thumbs_up, 0) AS thumbs_up,
                  COALESCE(fb.thumbs_down, 0) AS thumbs_down
           FROM qa_log q
           LEFT JOIN (
             SELECT qa_id,
                    SUM(CASE WHEN rating = 1 THEN 1 ELSE 0 END) AS thumbs_up,
                    SUM(CASE WHEN rating = -1 THEN 1 ELSE 0 END) AS thumbs_down
             FROM feedback GROUP BY qa_id
           ) fb ON fb.qa_id = q.id""",
        """CREATE VIEW v_dashboard_failed AS
           SELECT q.id, q.created_at, q.artifact_id, q.question, q.answer_status,
                  q.faithfulness, q.crag_band, q.roamed,
                  COALESCE(fb.thumbs_down, 0) AS thumbs_down
           FROM qa_log q
           LEFT JOIN (
             SELECT qa_id, SUM(CASE WHEN rating = -1 THEN 1 ELSE 0 END) AS thumbs_down
             FROM feedback GROUP BY qa_id
           ) fb ON fb.qa_id = q.id
           WHERE q.answer_status <> 'answered' OR q.faithfulness < 72 OR COALESCE(fb.thumbs_down, 0) > 0""",
        """CREATE VIEW v_top_questions AS
           SELECT LOWER(TRIM(question)) AS normalized_question, MIN(question) AS question,
                  COUNT(*) AS asked_count, MAX(created_at) AS last_asked_at
           FROM qa_log GROUP BY LOWER(TRIM(question))""",
        """CREATE VIEW v_upload_outcomes AS
           SELECT status, COUNT(*) AS file_count, AVG(duration_ms) AS avg_duration_ms FROM upload_log GROUP BY status""",
        """CREATE VIEW v_daily_volume AS
           SELECT DATE(created_at) AS day, COUNT(*) AS total_questions,
                  SUM(CASE WHEN answer_status = 'answered' THEN 1 ELSE 0 END) AS answered,
                  SUM(CASE WHEN answer_status = 'refused' THEN 1 ELSE 0 END) AS refused,
                  SUM(CASE WHEN answer_status = 'error' THEN 1 ELSE 0 END) AS errors
           FROM qa_log GROUP BY DATE(created_at)""",
        """CREATE VIEW v_roaming_rate AS
           SELECT DATE(created_at) AS day, COUNT(*) AS total_questions,
                  SUM(CASE WHEN roamed THEN 1 ELSE 0 END) AS roamed_questions,
                  ROUND(100.0 * SUM(CASE WHEN roamed THEN 1 ELSE 0 END) / COUNT(*), 2) AS roamed_percent
           FROM qa_log GROUP BY DATE(created_at)""",
        """CREATE VIEW v_latency_p50_p95 AS
           SELECT DATE(created_at) AS sample_day, MIN(total_ms) AS p50_ms, MAX(total_ms) AS p95_ms, COUNT(*) AS sample_count
           FROM qa_log WHERE total_ms IS NOT NULL GROUP BY DATE(created_at)""",
        """CREATE VIEW v_dashboard_reports AS SELECT id, created_at, category, status, page_url FROM problem_reports""",
        """CREATE VIEW v_dashboard_uploads AS
           SELECT l.id, l.created_at, l.filename, l.artifact_id, l.status, l.reason, l.duration_ms,
                  u.username AS uploader_username, u.display_name AS uploader_name
           FROM upload_log l LEFT JOIN users u ON u.id = l.user_id""",
    ]
    with rw.begin() as conn:
        for ddl in view_sqls:
            conn.execute(text(ddl))
    # Use SQLite's URI API directly. Building this path through SQLAlchemy's URL
    # parser loses the Windows drive root and silently makes the RO engine point
    # at an unopenable relative path.
    ro = create_engine(
        'sqlite://',
        creator=lambda: sqlite3.connect(
            db_file.as_uri() + '?mode=ro', uri=True, check_same_thread=False,
        ),
        future=True,
    )
    return rw, ro


@pytest.mark.parametrize(('path', 'method', 'minimum'), [
    ('/api/health', 'GET', 'AUDIENCE'), ('/api/match', 'POST', 'AUDIENCE'),
    ('/api/chat', 'POST', 'AUDIENCE'), ('/api/artifacts/CMA-101358', 'GET', 'AUDIENCE'),
    ('/api/feedback', 'POST', 'AUDIENCE'), ('/api/reports', 'POST', 'AUDIENCE'),
    ('/api/upload', 'POST', 'CURATOR'), ('/api/upload-events', 'POST', 'CURATOR'),
    ('/api/upload-and-ask', 'POST', 'CURATOR'), ('/api/curator/uploads', 'GET', 'CURATOR'),
    ('/api/curator/uploads/UPL-000001/unpublish', 'POST', 'CURATOR'),
    ('/api/manager/dashboard', 'GET', 'MANAGER'), ('/api/manager/ask', 'POST', 'MANAGER'),
    ('/api/manager/ask/status', 'GET', 'MANAGER'),
    ('/api/manager/users', 'GET', 'MANAGER'), ('/api/manager/reports', 'GET', 'MANAGER'),
    ('/api/metrics', 'GET', 'MANAGER'),
])
def test_server_role_matrix(monkeypatch, path, method, minimum):
    monkeypatch.setattr(access, 'enabled', lambda: True)
    for role in access.ROLES:
        async def principal(_request, current=role):
            return {'id': 1, 'role': current, 'csrf_hash': access.digest('token')}
        monkeypatch.setattr(access, 'principal_for', principal)
        scope = {'type': 'http', 'method': method, 'path': path,
                 'headers': [(b'x-csrf-token', b'token')], 'query_string': b'', 'scheme': 'http'}
        request = Request(scope)
        if access.ROLES.index(role) < access.ROLES.index(minimum):
            with pytest.raises(HTTPException) as denied:
                asyncio.run(access.authorize(request))
            assert denied.value.status_code == 403
        else:
            asyncio.run(access.authorize(request))
    async def guest(_request):
        return {'role': 'AUDIENCE', 'id': None, 'guest': True}
    monkeypatch.setattr(access, 'principal_for', guest)
    request = Request({'type': 'http', 'method': method, 'path': path, 'headers': [],
                       'query_string': b'', 'scheme': 'http'})
    if minimum == 'AUDIENCE':
        asyncio.run(access.authorize(request))
    else:
        with pytest.raises(HTTPException) as denied:
            asyncio.run(access.authorize(request))
        assert denied.value.status_code == 401


def test_csrf_expiry_and_password_hash(monkeypatch):
    monkeypatch.setattr(access, 'enabled', lambda: True)
    async def principal(_request):
        return {'id': 1, 'role': 'CURATOR', 'csrf_hash': access.digest('correct')}
    monkeypatch.setattr(access, 'principal_for', principal)
    request = Request({'type': 'http', 'method': 'POST', 'path': '/api/upload', 'headers': [],
                       'query_string': b'', 'scheme': 'http'})
    with pytest.raises(HTTPException) as denied:
        asyncio.run(access.authorize(request))
    assert denied.value.status_code == 403
    hashed = access.passwords.hash('a strong temporary password')
    assert 'a strong temporary password' not in hashed and hashed.startswith('$argon2id$')
    assert access.passwords.verify(hashed, 'a strong temporary password')


def test_staff_cookie_degrades_to_guest_when_mysql_is_down(monkeypatch):
    monkeypatch.setattr(access, 'enabled', lambda: True)
    monkeypatch.setattr(access, '_session', lambda _token: (_ for _ in ()).throw(OSError('database down')))
    request = Request({'type': 'http', 'method': 'POST', 'path': '/api/chat',
                       'headers': [(b'cookie', b'museum_session=old-token')],
                       'query_string': b'', 'scheme': 'http'})
    who = asyncio.run(access.principal_for(request))
    assert who['guest'] and who['role'] == 'AUDIENCE'
    asyncio.run(access.authorize(request))
    assert request.state.principal['guest']


def test_first_manager_setup_rejects_proxied_lan_client(monkeypatch):
    monkeypatch.setattr(access, 'enabled', lambda: True)
    scope = {'type': 'http', 'method': 'POST', 'path': '/api/auth/bootstrap',
             'headers': [(b'x-real-ip', b'192.168.1.25')], 'query_string': b'',
             'scheme': 'https', 'client': ('127.0.0.1', 4000)}
    request = Request(scope)
    assert access._localhost_setup(request) is False
    with pytest.raises(HTTPException) as denied:
        asyncio.run(access.bootstrap(access.LoginInput(username='manager', password='temporary-password'), request))
    assert denied.value.status_code == 403
    scope['headers'] = [(b'x-real-ip', b'127.0.0.1')]
    assert access._localhost_setup(Request(scope)) is True


def test_lazy_readonly_env_reload_and_status(tmp_path, monkeypatch):
    env_file = tmp_path / '.env'
    env_file.write_text('MYSQL_READONLY_USER=museum_readonly\nMYSQL_READONLY_PASSWORD=\n', encoding='utf8')
    monkeypatch.setattr(config, '_STARTUP_READONLY_PASSWORD', '')
    monkeypatch.setattr(config, '_STARTUP_READONLY_USER', 'museum_readonly')
    monkeypatch.setattr(config, 'MYSQL_READONLY_PASSWORD', '')
    monkeypatch.setattr(config, 'MYSQL_READONLY_USER', 'museum_readonly')
    assert config.resolve_readonly_credentials(env_file) == ('museum_readonly', '')
    # Simulate mysql_readonly_setup.ps1 writing the password while process is still running:
    env_file.write_text('MYSQL_READONLY_USER=museum_readonly\nMYSQL_READONLY_PASSWORD=newly-provisioned-pw\n', encoding='utf8')
    assert config.resolve_readonly_credentials(env_file) == ('museum_readonly', 'newly-provisioned-pw')


def test_dashboard_validator_and_seeded_intents_exact_sql(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard.config, 'DATA', tmp_path)
    for sql in ('DROP TABLE users', 'UPDATE qa_log SET answer=1',
                'SELECT * FROM users LIMIT 10', 'SELECT * FROM v_dashboard_scans; DROP TABLE users',
                'SELECT question FROM v_dashboard_questions -- injected',
                'SELECT day FROM v_dashboard_visitors /* comment */ LIMIT 1',
                'SELECT day FROM v_dashboard_visitors LIMIT 5000'):
        with pytest.raises(ValueError):
            dashboard.validate_query(sql)

    rw, ro = _make_temp_engines(tmp_path)
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: rw)
    monkeypatch.setattr(mysql_db, 'get_ro_engine', lambda: ro)
    monkeypatch.setattr(dashboard.config, 'MYSQL_READONLY_PASSWORD', 'local-test-ro-value')
    monkeypatch.setattr(access, 'enabled', lambda: False)
    monkeypatch.setattr(access, 'audit', lambda *args, **kwargs: None)

    req = Request({'type': 'http', 'method': 'POST', 'path': '/api/manager/ask',
                   'headers': [], 'query_string': b'', 'scheme': 'http'})
    req.state.principal = {'id': 1, 'role': 'MANAGER'}

    # Empty DB before seeding: honest answers, zero fake counts
    with rw.begin() as conn:
        conn.execute(mysql_db.artifact_catalog.insert(), [
            {'id': 'CMA-1', 'title': 'Nataraja Bronze', 'source': 'original', 'object_type': 'sculpture', 'updated_at': datetime.now(timezone.utc).replace(tzinfo=None)},
            {'id': 'CMA-2', 'title': 'Emerald Bowl', 'source': 'original', 'object_type': 'vessel', 'updated_at': datetime.now(timezone.utc).replace(tzinfo=None)},
            {'id': 'CMA-3', 'title': 'Mughal Miniature', 'source': 'original', 'object_type': 'painting', 'updated_at': datetime.now(timezone.utc).replace(tzinfo=None)},
        ])

    empty_scans = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='How many scans today?'), req))
    assert '0' in empty_scans['answer'] or 'No scans' in empty_scans['answer']

    # Seed known fixture events across today and yesterday
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    yesterday = now - timedelta(days=1)
    with rw.begin() as conn:
        conn.execute(mysql_db.users.insert(), [
            {'id': 1, 'username': 'mgr', 'display_name': 'Manager', 'email': None, 'password_hash': 'x', 'role': 'MANAGER', 'is_active': True, 'must_change_password': False, 'created_at': now},
            {'id': 2, 'username': 'cur1', 'display_name': 'Curator One', 'email': None, 'password_hash': 'x', 'role': 'CURATOR', 'is_active': True, 'must_change_password': False, 'created_at': now},
        ])
        conn.execute(mysql_db.scan_events.insert(), [
            {'id': 's1' * 16, 'artifact_id': 'CMA-1', 'session_hash': 'h1' * 32, 'created_at': now, 'source': 'camera', 'user_id': None, 'role': 'AUDIENCE'},
            {'id': 's2' * 16, 'artifact_id': 'CMA-1', 'session_hash': 'h2' * 32, 'created_at': now, 'source': 'upload', 'user_id': None, 'role': 'AUDIENCE'},
            {'id': 's3' * 16, 'artifact_id': 'CMA-2', 'session_hash': 'h3' * 32, 'created_at': yesterday, 'source': 'link', 'user_id': None, 'role': 'AUDIENCE'},
        ])
        conn.execute(mysql_db.conversations.insert(), [
            {'id': 1, 'session_id_hash': 'c1' * 32, 'started_at': now},
        ])
        conn.execute(mysql_db.qa_log.insert(), [
            {'id': 'a' * 32, 'created_at': now, 'conversation_id': 1, 'artifact_id': 'CMA-1', 'artifact_source': 'original',
             'question': 'What material is Nataraja Bronze?', 'answer': 'Cast bronze.', 'answer_status': 'answered', 'crag_band': 'CORRECT',
             'faithfulness': 100.0, 'est_accuracy': 95.0, 'total_ms': 12.0, 'cache_hit': False, 'roamed': False, 'input_mode': 'text',
             'supported_sentences': 1, 'unsupported_sentences': 0, 'hallucination_flag': 'Passed'},
            {'id': 'b' * 32, 'created_at': now, 'conversation_id': 1, 'artifact_id': 'CMA-1', 'artifact_source': 'original',
             'question': 'What material is Nataraja Bronze?', 'answer': 'Cast bronze.', 'answer_status': 'answered', 'crag_band': 'CORRECT',
             'faithfulness': 90.0, 'est_accuracy': 88.0, 'total_ms': 18.0, 'cache_hit': True, 'roamed': True, 'input_mode': 'voice',
             'supported_sentences': 1, 'unsupported_sentences': 0, 'hallucination_flag': 'Passed'},
            {'id': 'c' * 32, 'created_at': now, 'conversation_id': 1, 'artifact_id': 'CMA-2', 'artifact_source': 'original',
             'question': '"; DROP TABLE users; -- Who won cricket?', 'answer': 'Cannot answer.', 'answer_status': 'refused', 'crag_band': 'INCORRECT',
             'faithfulness': None, 'est_accuracy': None, 'total_ms': 30.0, 'cache_hit': False, 'roamed': False, 'input_mode': 'text',
             'supported_sentences': 0, 'unsupported_sentences': 0, 'hallucination_flag': None},
        ])
        conn.execute(mysql_db.feedback.insert(), [
            {'id': 'f1' * 16, 'qa_id': 'b' * 32, 'rating': -1, 'comment': None, 'created_at': now},
            {'id': 'f2' * 16, 'qa_id': 'a' * 32, 'rating': 1, 'comment': None, 'created_at': now},
        ])
        conn.execute(mysql_db.upload_log.insert(), [
            {'id': 'u1' * 16, 'created_at': now, 'filename': 'nataraja.pdf', 'artifact_id': 'UPL-000001', 'status': 'UNIQUE', 'duration_ms': 120.0, 'user_id': 2, 'role': 'CURATOR'},
            {'id': 'u2' * 16, 'created_at': now, 'filename': 'dup.pdf', 'artifact_id': 'UPL-000001', 'status': 'EXACT_DUPLICATE', 'reason': 'Duplicate', 'duration_ms': 20.0, 'user_id': 2, 'role': 'CURATOR'},
        ])
        conn.execute(mysql_db.problem_reports.insert(), [
            {'id': 'r1' * 16, 'created_at': now, 'session_hash': 's' * 64, 'category': 'broken_qr', 'message': 'Label faded', 'status': 'new'},
            {'id': 'r2' * 16, 'created_at': now, 'session_hash': 's' * 64, 'category': 'other', 'message': 'Fixed sign', 'status': 'resolved'},
        ])

    # Dashboard summary must match direct SQL
    start = datetime.combine(yesterday.date(), datetime.min.time())
    end = datetime.combine(now.date() + timedelta(days=1), datetime.min.time())
    summary = dashboard._summary(start, end)
    assert summary['scan_count'] == 3
    assert summary['today_counters'] == {'visitors': 2, 'scans': 2, 'questions': 3}
    assert summary['chatbot']['answered'] == 2 and summary['chatbot']['refused'] == 1
    assert summary['chatbot']['thumbs_up'] == 1 and summary['chatbot']['thumbs_down'] == 1
    assert len(summary['recent_questions']) == 3
    assert {q['id'] for q in summary['failed_questions']} == {'b' * 32, 'c' * 32}
    assert summary['unattended_artifacts'][0]['id'] == 'CMA-3'

    # Read-only engine physically rejects writes
    with pytest.raises(OperationalError):
        with ro.begin() as conn:
            conn.execute(text("INSERT INTO problem_reports(id, created_at, session_hash, category, message, status) VALUES ('x','2026-12-09','s','other','bad','new')"))

    # Every intent produces exact SQL results matching seeded data
    q_vis = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='How many visitors today?'), req))
    assert q_vis['answer'].startswith('2 unique visitor')

    q_scans = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='How many scans today?'), req))
    assert q_scans['rows'][0]['scans'] == 2

    # The real catalog can add accession and page numbers to a SQL answer.
    # Those copied source numbers must pass the evidence check.
    with monkeypatch.context() as catalog_patch:
        catalog_patch.setattr(dashboard, 'load_artifact_facts', lambda _: ([{
            'artifact_id': 'CMA-3', 'artifact_no': 'CMA-3',
            'name': 'Mughal Miniature', 'accession_no': '71.261',
            'dimensions': {}, 'weight': {}, 'summary': None,
            'period': None, 'origin': None, 'material': None,
            'source_pdf': 'CMA-3.pdf', 'source_page': 4,
            'image_url': None, 'page_url': '/artifact/CMA-3',
        }], {'sql': None, 'params': [], 'data_as_of': None}))
        q_least = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='What is the least visited artifact?'), req))
    assert q_least['rows'][0]['id'] == 'CMA-3' and q_least['rows'][0]['scans'] == 0
    assert q_least['status'] == 'answered' and 'accession 71.261' in q_least['answer']
    assert 'CMA-3.pdf, page 4' in q_least['answer']

    q_most = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='What is the most popular exhibit?'), req))
    assert q_most['rows'][0]['id'] == 'CMA-1' and q_most['rows'][0]['scans'] == 2

    q_top = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='What were the most asked questions?'), req))
    assert q_top['rows'][0]['question'] == 'What material is Nataraja Bronze?' and q_top['rows'][0]['asked_count'] == 2

    q_about = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='What did people ask about Emerald Bowl?'), req))
    assert 'DROP TABLE users' in q_about['rows'][0]['question']

    q_count = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='How many questions were asked from Emerald Bowl?'), req))
    assert q_count['answer_source'] == 'sql' and q_count['rows'][0]['question_count'] >= 1
    assert 'Emerald Bowl' in q_count['answer']

    q_fail = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='How many failed questions or thumbs-down today?'), req))
    assert len(q_fail['rows']) == 2

    q_rate = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='What is the answered vs refused rate, faithfulness, latency, cache hit rate, and thumbs ratio?'), req))
    assert q_rate['rows'][0]['answered'] == 2 and q_rate['rows'][0]['refused'] == 1
    assert q_rate['rows'][0]['cache_hits'] == 1 and q_rate['rows'][0]['thumbs_up'] == 1 and q_rate['rows'][0]['thumbs_down'] == 1

    q_upl = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='Who uploaded documents and what were the outcomes?'), req))
    assert len(q_upl['rows']) == 2 and q_upl['rows'][0]['uploader'] == 'Curator One'

    q_rep = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='How many problem reports by status?'), req))
    assert {r['status']: r['report_count'] for r in q_rep['rows']} == {'new': 1, 'resolved': 1}

    # Synonym & date-range phrasing coverage
    for phrasing in (
        'How many people visited yesterday?',
        'Total visitors in the last 7 days',
        'How many visitors this month?',
        'How many visitors last Tuesday?',
        'How many times was Nataraja Bronze opened or viewed?',
        'Which exhibit had the fewest scans or zero views?',
        'Which artifact is never scanned or unattended?',
        'Most frequent exhibit opened in the last 7 days',
    ):
        res = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question=phrasing), req))
        assert res['query'] and res['answer_source'] == 'sql', (phrasing, res)

    # Museum-record content question routes to offline RAG without inventing SQL stats
    import backend.app.main as main_mod
    monkeypatch.setitem(main_mod.state, 'records', {
        'CMA-1': {'id': 'CMA-1', 'title': 'Nataraja Bronze', 'details': json.dumps({'Title': 'Nataraja Bronze', 'Materials and technique': 'Cast copper alloy'}), 'source': 'original'}
    })
    monkeypatch.setitem(main_mod.state, 'chunks', {'CMA-1': []})
    monkeypatch.setitem(main_mod.state, 'spans', {})
    q_content = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='What material is Nataraja Bronze made of?'), req))
    assert q_content['answer_source'] == 'museum_record' and 'copper' in q_content['answer'].lower()
    assert q_content['query'] is None

    q_inj = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='How many scans today?; DROP TABLE users;'), req))
    assert q_inj['query'] is None and "can't answer" in q_inj['answer'].casefold()

    q_unk = asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='What is the outside weather today?'), req))
    assert q_unk['query'] is None and q_unk['examples']

    # Lazy status distinguishes not_configured vs ready
    monkeypatch.setattr(dashboard.config, 'MYSQL_READONLY_PASSWORD', '')
    assert mysql_db.readonly_status()['status'] == 'not_configured'
    with pytest.raises(HTTPException) as unavailable:
        asyncio.run(dashboard.ask_dashboard(dashboard.DashboardQuestion(question='How many visitors today?'), req))
    assert unavailable.value.status_code == 503


def test_ask_dashboard_http_question_without_metric_is_unsupported(tmp_path, monkeypatch):
    """The public manager endpoint must never turn an artifact question into scan totals."""
    from fastapi.testclient import TestClient
    from backend.app import main

    rw, ro = _make_temp_engines(tmp_path)
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: rw)
    monkeypatch.setattr(mysql_db, 'get_ro_engine', lambda: ro)
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(access, 'enabled', lambda: False)
    monkeypatch.setattr(access, 'audit', lambda *args, **kwargs: None)
    monkeypatch.setattr(dashboard, '_record_dashboard_ask', lambda *args, **kwargs: None)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with rw.begin() as conn:
        conn.execute(mysql_db.artifact_catalog.insert().values(
            id='CMA-1', title='Example Vessel', source='original', object_type='vessel', updated_at=now,
        ))
        conn.execute(mysql_db.scan_events.insert(), [
            {'id': f'{i:032x}', 'artifact_id': 'CMA-1', 'session_hash': f'{i % 25:064x}',
             'created_at': now, 'source': 'camera', 'user_id': None, 'role': 'AUDIENCE'}
            for i in range(39)
        ])

    client = TestClient(main.app)
    try:
        response = client.post('/api/manager/ask', json={'question': 'which artifact is too long'})
    finally:
        client.close()

    assert response.status_code == 200
    payload = response.json()
    assert payload['status'] == 'unsupported'
    assert payload['request_id']
    assert payload['answer_source'] == 'unanswerable'
    assert 'scan(s)' not in payload['answer']
    assert '25 unique visitor' not in payload['answer']


def test_ask_dashboard_http_returns_the_collection_dimension_fact(tmp_path, monkeypatch):
    """The motivating question uses catalog dimensions, names its artifact, and carries provenance."""
    from fastapi.testclient import TestClient
    from backend.app import main

    rw, ro = _make_temp_engines(tmp_path)
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: rw)
    monkeypatch.setattr(mysql_db, 'get_ro_engine', lambda: ro)
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(access, 'enabled', lambda: False)
    monkeypatch.setattr(access, 'audit', lambda *args, **kwargs: None)
    monkeypatch.setattr(dashboard, '_artifact_usage', lambda _ids: {})
    db_path = tmp_path / 'museum.db'
    conn = sqlite3.connect(db_path)
    conn.executescript('''
        CREATE TABLE artifacts (
          id TEXT PRIMARY KEY, pdf TEXT, title TEXT, details TEXT, summary TEXT,
          source TEXT, publication TEXT, deleted_at TEXT
        );
        CREATE TABLE chunks (artifact_id TEXT, page INTEGER, text TEXT);
    ''')
    records = [
        ('CMA-1', 'CMA-1.pdf', 'Small Cup', {'Accession number': '1910.2', 'Dimensions': 'Overall: 100 cm x 40 cm', 'Date': '1900'}, 'A small vessel.'),
        ('CMA-2', 'CMA-2.pdf', 'Tall Vessel', {'Accession number': '1920.7', 'Dimensions': 'Overall: 1.6 m x 700 mm', 'Maker': 'A. Artist'}, 'A tall vessel.'),
        ('CMA-3', 'CMA-3.pdf', 'Bronze Figure', {'Dimensions': 'Overall: 2 ft x 18 in.'}, 'A bronze figure.'),
    ]
    for ident, pdf, title, details, summary in records:
        raw = details['Dimensions']
        conn.execute('INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?, ?, NULL)',
                     (ident, pdf, title, json.dumps(details), summary, 'original', 'published'))
        conn.execute('INSERT INTO chunks VALUES (?, 2, ?)', (ident, f'Catalog record. Dimensions: {raw}'))
    conn.commit()
    conn.close()

    client = TestClient(main.app)
    try:
        response = client.post('/api/manager/ask', json={'question': 'which artifact is too long'})
    finally:
        client.close()

    assert response.status_code == 200
    payload = response.json()
    assert payload['status'] == 'answered'
    assert payload['interpretation']['intent'] == 'physical_dimension_rank'
    assert 'CMA-2 — Tall Vessel' in payload['answer']
    assert '160 cm' in payload['answer']
    assert 'CMA-1 — Small Cup' not in payload['answer']
    assert payload['table'][0]['value'] == 160.0
    assert payload['table'][0]['source_pdf'] == 'CMA-2.pdf'
    assert payload['table'][0]['source_page'] == 2
    assert payload['coverage'] == {
        'available': 3, 'total': 3,
        'note': 'Max Dimension Cm is available for 3 of 3 published artifacts; the ranking includes records with parseable values.',
    }
    assert len(payload['alternatives']) == 4
    assert payload['artifacts'][0]['accession_no'] == '1920.7'
    assert payload['artifacts'][0]['facts']['material'] is None
    assert payload['artifacts'][0]['page_url'] == '/artifact/CMA-2'
    assert payload['evidence']['row_count'] == 1


def test_sqlite_artifact_facts_are_read_only_and_dimensions_normalize_units(tmp_path):
    from backend.app.dashboard_semantics import parse_dimensions, parse_weight

    db_file = tmp_path / 'read_only.db'
    rw = create_engine(f'sqlite:///{db_file.as_posix()}')
    with rw.begin() as conn:
        conn.execute(text('CREATE TABLE evidence (id INTEGER PRIMARY KEY, value TEXT)'))
    ro = create_engine('sqlite://', creator=lambda: sqlite3.connect(db_file.as_uri() + '?mode=ro', uri=True))
    with pytest.raises(OperationalError):
        with ro.begin() as conn:
            conn.execute(text("INSERT INTO evidence (value) VALUES ('blocked')"))

    dims = parse_dimensions('Overall: 1.5 m x 600 mm')
    assert dims['dimensions_cm'] == [150.0, 60.0]
    assert dims['max_dimension_cm'] == 150.0
    assert dims['height_cm'] is None  # axis order is not guessed
    inches = parse_dimensions('H. 16 3/4 x W. 22 5/16 in.')
    assert inches['height_cm'] == pytest.approx(42.545)
    assert inches['width_cm'] == pytest.approx(56.6737)
    assert parse_dimensions('12 cm x 8 cm')['dimensions_cm'] == [12.0, 8.0]
    assert parse_weight('18 oz')['weight_kg'] == pytest.approx(0.5103)


def test_dashboard_ask_rate_limit_and_redacted_question_log(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import main

    rw, ro = _make_temp_engines(tmp_path)
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: rw)
    monkeypatch.setattr(mysql_db, 'get_ro_engine', lambda: ro)
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(config, 'DASHBOARD_ASK_PER_MINUTE', 1)
    monkeypatch.setattr(access, 'enabled', lambda: False)
    monkeypatch.setattr(access, 'audit', lambda *args, **kwargs: None)
    dashboard._ASK_TIMES.clear()

    client = TestClient(main.app)
    try:
        first = client.post('/api/manager/ask', json={'question': 'What is the weather? Contact me@example.org'})
        limited = client.post('/api/manager/ask', json={'question': 'How many scans today?'})
    finally:
        client.close()

    assert first.status_code == 200 and first.json()['status'] == 'unsupported'
    assert limited.status_code == 429
    with rw.connect() as conn:
        rows = conn.execute(select(mysql_db.dashboard_ask_log.c.status,
                                   mysql_db.dashboard_ask_log.c.question_redacted)).mappings().all()
    assert len(rows) == 2
    assert rows[0]['status'] == 'unsupported'
    assert '[redacted-email]' in rows[0]['question_redacted']
    assert 'me@example.org' not in rows[0]['question_redacted']
    assert rows[1]['status'] == 'rate_limited'


def test_dashboard_rejects_injection_and_private_visitor_fields_through_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import main

    rw, ro = _make_temp_engines(tmp_path)
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: rw)
    monkeypatch.setattr(mysql_db, 'get_ro_engine', lambda: ro)
    monkeypatch.setattr(config, 'DATA', tmp_path)
    monkeypatch.setattr(access, 'enabled', lambda: False)
    monkeypatch.setattr(access, 'audit', lambda *args, **kwargs: None)
    monkeypatch.setattr(dashboard, '_record_dashboard_ask', lambda *args, **kwargs: None)

    client = TestClient(main.app)
    try:
        injection = client.post('/api/manager/ask', json={'question': "How many scans today?; DROP TABLE users; --"})
        private = client.post('/api/manager/ask', json={'question': "Show every visitor's email address"})
    finally:
        client.close()

    assert injection.status_code == 200 and injection.json()['status'] == 'unsupported'
    assert injection.json().get('query') is None
    assert private.status_code == 200 and private.json()['status'] == 'unsupported'
    assert private.json().get('query') is None


def test_dimension_parser_handles_real_catalog_samples_without_axis_guessing():
    from backend.app.dashboard_semantics import load_artifact_facts

    db_path = config.DATA / 'museum.db'
    if not db_path.is_file():
        pytest.skip('Local museum SQLite catalog is not present in this checkout')
    facts, _meta = load_artifact_facts(config.DATA)
    parsed = [item['dimensions'] for item in facts if item['dimensions']['dimensions_cm']]
    assert len(facts) >= 100
    assert parsed
    for dimension in parsed[:20]:
        assert dimension['max_dimension_cm'] == round(max(dimension['dimensions_cm']), 2)
        assert all(value > 0 for value in dimension['dimensions_cm'])
    assert all(dimension['height_cm'] is None or dimension['height_cm'] > 0 for dimension in parsed)


def test_dashboard_migrations_include_answer_length_and_redacted_ask_log():
    root = Path(__file__).resolve().parents[1]
    answer_view = (root / 'db/mysql/008_dashboard_answer_length.sql').read_text(encoding='utf8')
    ask_log = (root / 'db/mysql/009_dashboard_ask_log.sql').read_text(encoding='utf8')
    assert 'CHAR_LENGTH(q.answer) AS answer_chars' in answer_view
    assert 'question_redacted' in ask_log and 'idx_dashboard_ask_status' in ask_log


def test_scan_and_report_events_are_anonymous_and_bufferable(tmp_path):
    logger = QALogger(data_dir=tmp_path, queue_size=1)
    assert logger.enqueue_scan('CMA-101358', 'temporary-session', 'camera', session_salt='s' * 32)
    event = logger.queue.get_nowait()
    assert event['record']['session_hash'] != 'temporary-session'
    assert 'temporary-session' not in str(event)
    assert logger.enqueue_report({
        'id': 'a' * 32, 'created_at': '2026-12-08 12:00:00',
        'session_hash': 'x' * 64, 'category': 'other', 'message': 'Contact me@example.org about this issue',
        'email': 'reply@example.org',
    })
    report = logger.queue.get_nowait()
    assert '[redacted-email]' in report['record']['message']
    assert report['record']['email'] == 'reply@example.org'


def test_smtp_off_and_failure_retries_without_raising(tmp_path, monkeypatch):
    rw, _ = _make_temp_engines(tmp_path)
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: rw)
    monkeypatch.setattr(access, 'audit', lambda *a, **kw: None)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with rw.begin() as conn:
        conn.execute(mysql_db.problem_reports.insert().values(
            id='a' * 32, created_at=now, session_hash='s' * 64,
            category='other', email='visitor@example.org', message='Help', status='new',
        ))
    mgr_req = Request({'type': 'http', 'method': 'PATCH', 'path': '/api/manager/reports/' + 'a' * 32,
                       'headers': [], 'query_string': b'', 'scheme': 'http'})
    mgr_req.state.principal = {'id': 1, 'role': 'MANAGER'}

    monkeypatch.setattr(reports.config, 'SMTP_ENABLED', False)
    rep = asyncio.run(reports.change_report('a' * 32, reports.ReportChange(status='resolved', resolution_note='Fixed', reply=True), mgr_req))
    assert rep == {'ok': True, 'email_queued': False}

    class BrokenSMTP:
        def __init__(self, *_args, **_kwargs):
            raise OSError('simulated SMTP outage')

    monkeypatch.setattr(reports, '_mail_configured', lambda: True)
    monkeypatch.setattr(reports.smtplib, 'SMTP', BrokenSMTP)
    monkeypatch.setattr(reports.config, 'SMTP_PORT', 587)
    monkeypatch.setattr(reports.config, 'SMTP_FROM', 'museum@example.org')
    rep2 = asyncio.run(reports.change_report('a' * 32, reports.ReportChange(status='resolved', resolution_note='Fixed', reply=True), mgr_req))
    assert rep2 == {'ok': True, 'email_queued': True}
    reports._deliver_once()
    with rw.connect() as conn:
        attempts = conn.execute(text("SELECT attempts FROM email_outbox WHERE report_id=:id"), {'id': 'a' * 32}).scalar()
    assert attempts == 1


def test_scan_and_report_buffer_retention(tmp_path):
    path = tmp_path / 'qa_buffer.jsonl'
    old = {'kind': 'scan', 'record': {'created_at': '2020-01-01 00:00:00.000000'}}
    recent = {'kind': 'report', 'record': {'created_at': '2030-01-01 00:00:00.000000'}}
    path.write_text(json.dumps(old) + '\n' + json.dumps(recent) + '\n', encoding='utf8')
    assert purge_buffer(path, 365, now=datetime(2026, 12, 8)) == 1
    assert json.loads(path.read_text())['kind'] == 'report'


def test_full_route_authorization_matrix_global_error_json(monkeypatch):
    """Every /api/ route x (anonymous, AUDIENCE, CURATOR, MANAGER) enforces allow/deny with global error JSON."""
    from fastapi.testclient import TestClient
    import backend.app.main as main

    def walk(routes):
        for route in routes:
            if hasattr(route, 'original_router'):
                yield from walk(route.original_router.routes)
            elif getattr(route, 'path', None) and route.path.startswith('/api/'):
                for method in sorted((getattr(route, 'methods', None) or set()) - {'HEAD', 'OPTIONS'}):
                    yield (method, route.path)

    discovered = set(walk(main.app.routes))
    expected_min = {
        ('GET', '/api/health'): 'AUDIENCE',
        ('GET', '/api/health/deep'): 'MANAGER',
        ('GET', '/api/voice/config'): 'AUDIENCE',
        ('POST', '/api/stt'): 'AUDIENCE',
        ('POST', '/api/feedback'): 'AUDIENCE',
        ('POST', '/api/match'): 'AUDIENCE',
        ('GET', '/api/artifacts'): 'AUDIENCE',
        ('GET', '/api/artifacts/{ident}'): 'AUDIENCE',
        ('POST', '/api/artifacts/{ident}/warm'): 'AUDIENCE',
        ('POST', '/api/decode-qr'): 'AUDIENCE',
        ('POST', '/api/chat'): 'AUDIENCE',
        ('POST', '/api/reports'): 'AUDIENCE',
        ('GET', '/api/auth/me'): 'AUDIENCE',
        ('GET', '/api/auth/setup'): 'AUDIENCE',
        ('POST', '/api/auth/login'): 'AUDIENCE',
        ('POST', '/api/auth/logout'): 'AUDIENCE',
        ('POST', '/api/auth/bootstrap'): 'AUDIENCE',
        ('POST', '/api/auth/password'): 'AUDIENCE',
        ('POST', '/api/auth/recover'): 'AUDIENCE',
        ('POST', '/api/upload'): 'CURATOR',
        ('POST', '/api/upload-events'): 'CURATOR',
        ('POST', '/api/upload-and-ask'): 'CURATOR',
        ('GET', '/api/curator/uploads'): 'CURATOR',
        ('POST', '/api/curator/uploads/{ident}/{action}'): 'CURATOR',
        ('GET', '/api/curator/uploads/{ident}/pdf'): 'CURATOR',
        ('GET', '/api/metrics'): 'MANAGER',
        ('GET', '/api/trace/{request_id}'): 'MANAGER',
        ('GET', '/api/manager/users'): 'MANAGER',
        ('POST', '/api/manager/users'): 'MANAGER',
        ('PATCH', '/api/manager/users/{ident}'): 'MANAGER',
        ('POST', '/api/manager/users/{ident}/recovery-code'): 'MANAGER',
        ('GET', '/api/manager/dashboard'): 'MANAGER',
        ('GET', '/api/manager/scans/stream'): 'MANAGER',
        ('GET', '/api/manager/export'): 'MANAGER',
        ('POST', '/api/manager/failed/{qa_id}/review'): 'MANAGER',
        ('POST', '/api/manager/tasks'): 'MANAGER',
        ('GET', '/api/manager/tasks'): 'MANAGER',
        ('GET', '/api/manager/ask/status'): 'MANAGER',
        ('POST', '/api/manager/ask'): 'MANAGER',
        ('GET', '/api/manager/reports'): 'MANAGER',
        ('PATCH', '/api/manager/reports/{ident}'): 'MANAGER',
        ('GET', '/api/manager/reports/{ident}/screenshot'): 'MANAGER',
    }
    assert discovered == set(expected_min), f'Route matrix mismatch: {discovered ^ set(expected_min)}'

    def concrete_path(path):
        return (path.replace('{ident}', 'UPL-000001')
                    .replace('{action}', 'unpublish')
                    .replace('{qa_id}', 'a' * 32)
                    .replace('{request_id}', 'b' * 32))

    monkeypatch.setattr(access, 'enabled', lambda: True)
    monkeypatch.setattr(main.config, 'AUDIENCE_LOGIN_REQUIRED', False)
    with TestClient(main.app) as client:
        for (method, template), minimum in sorted(expected_min.items()):
            path = concrete_path(template)
            async def guest(_req):
                return {'role': 'AUDIENCE', 'id': None, 'username': None, 'guest': True}
            monkeypatch.setattr(access, 'principal_for', guest)
            if minimum != 'AUDIENCE':
                res = client.request(method, path, headers={'X-CSRF-Token': 'tok'})
                if template == '/api/health/deep':
                    assert res.status_code == 200  # Explicit localhost exception; remote clients are tested separately.
                else:
                    assert res.status_code == 401, (method, path, res.status_code)
                    body = res.json()
                    assert set(body) >= {'code', 'message', 'detail', 'request_id'}
                    assert body['code'] == 'http_401' and res.headers.get('x-request-id') == body['request_id']
            else:
                req = Request({'type': 'http', 'method': method, 'path': path, 'headers': [], 'query_string': b'', 'scheme': 'http'})
                asyncio.run(access.authorize(req))

            for role in access.ROLES:
                async def staff(_req, r=role):
                    return {'id': 7, 'role': r, 'username': r.lower(), 'csrf_hash': access.digest('tok')}
                monkeypatch.setattr(access, 'principal_for', staff)
                if access.ROLES.index(role) < access.ROLES.index(minimum):
                    res = client.request(method, path, headers={'X-CSRF-Token': 'tok'})
                    if template == '/api/health/deep':
                        assert res.status_code == 200  # Localhost is intentionally allowed regardless of role.
                    else:
                        assert res.status_code == 403, (role, method, path, res.status_code)
                    body = res.json()
                    if template != '/api/health/deep':
                        assert set(body) >= {'code', 'message', 'detail', 'request_id'}
                        assert body['code'] == 'http_403' and res.headers.get('x-request-id') == body['request_id']
                else:
                    req = Request({'type': 'http', 'method': method, 'path': path,
                                   'headers': [(b'x-csrf-token', b'tok')], 'query_string': b'', 'scheme': 'http'})
                    asyncio.run(access.authorize(req))


def test_privacy_no_ips_plaintext_passwords_or_secrets_in_logs_and_git(tmp_path):
    import subprocess

    root = Path(__file__).resolve().parents[1]
    tracked = subprocess.check_output(['git', 'ls-files', '.env', 'openai.local.env'], cwd=root, text=True).strip()
    assert tracked == ''

    logger = QALogger(data_dir=tmp_path, queue_size=10)
    logger.enqueue_scan('CMA-101358', 'raw-visitor-cookie-123', 'camera', session_salt='salt' * 16)
    logger.enqueue_report({
        'id': 'c' * 32, 'created_at': '2026-12-08 12:00:00',
        'session_hash': 'h' * 64, 'category': 'other',
        'message': 'password=supersecret123 email me at guest@example.com from 203.0.113.5',
        'page_url': 'http://localhost:5174/artifact/CMA-101358',
    })
    events = [logger.queue.get_nowait(), logger.queue.get_nowait()]
    serialized = json.dumps(events)
    assert 'raw-visitor-cookie-123' not in serialized
    assert 'supersecret123' not in serialized
    assert 'guest@example.com' not in serialized
    assert 'ip_address' not in serialized and 'client_ip' not in serialized

    hashed = access.passwords.hash('CorrectHorseBatteryStaple!')
    assert 'CorrectHorseBatteryStaple!' not in hashed and hashed.startswith('$argon2id$')

    secret_values = [v for v in (config.MYSQL_PASSWORD, config.MYSQL_READONLY_PASSWORD,
                                 config.MYSQL_SESSION_SALT, config.SMTP_PASSWORD)
                     if v and not v.startswith('replace-')]
    logs_dir = root / 'logs'
    if logs_dir.is_dir():
        for log_file in logs_dir.glob('*.log'):
            text_val = log_file.read_text(encoding='utf8', errors='ignore')
            for secret in secret_values:
                assert secret not in text_val, f'Secret leaked in {log_file.name}'


def test_mysql_readonly_setup_idempotent_grants_and_no_secret_leak(tmp_path, capsys):
    from scripts import mysql_readonly_setup as ro_setup

    env_path = tmp_path / '.env'
    env_path.write_text('MYSQL_HOST=127.0.0.1\nMYSQL_PORT=3306\nMYSQL_DB=museum_logs\n'
                        'MYSQL_READONLY_USER=museum_readonly\nMYSQL_READONLY_PASSWORD=\n', encoding='utf8')
    executed = []

    class FakeCursor:
        def __init__(self, user):
            self.user = user
            self.rows = []
        def execute(self, sql, params=()):
            executed.append((self.user, sql, params))
            if self.user == 'root' and sql.startswith('SHOW GRANTS'):
                self.rows = [('GRANT USAGE ON *.* TO `museum_readonly`@`localhost`',)] + [
                    (f'GRANT SELECT ON `museum_logs`.`{view}` TO `museum_readonly`@`localhost`',)
                    for view in ro_setup.READONLY_VIEWS
                ]
            elif self.user == 'museum_readonly':
                if any(tbl in sql for tbl in ('FROM users', 'FROM qa_log', 'FROM user_sessions',
                                              'INSERT ', 'UPDATE ', 'DELETE ', 'CREATE ')):
                    raise PermissionError('SELECT/WRITE command denied')
                self.rows = [(1,)]
        def fetchall(self): return self.rows
        def __enter__(self): return self
        def __exit__(self, *_): return False

    class FakeConn:
        def __init__(self, user): self.user = user
        def cursor(self): return FakeCursor(self.user)
        def commit(self): pass
        def close(self): pass

    def fake_connect(**kw):
        return FakeConn(kw['user'])

    assert ro_setup.setup_readonly(root_password='hidden-root-password', env_path=env_path,
                                   connect_fn=fake_connect, check_gitignore=False) == 0
    written = ro_setup.env_values(ro_setup.read_env(env_path))
    first_pw = written['MYSQL_READONLY_PASSWORD']
    assert len(first_pw) >= 32 and written['MYSQL_READONLY_USER'] == 'museum_readonly'
    assert ro_setup.setup_readonly(root_password='hidden-root-password', env_path=env_path,
                                   connect_fn=fake_connect, check_gitignore=False) == 0
    written2 = ro_setup.env_values(ro_setup.read_env(env_path))
    assert written2['MYSQL_READONLY_PASSWORD'] == first_pw
    captured = capsys.readouterr()
    assert first_pw not in captured.out + captured.err
    assert 'hidden-root-password' not in captured.out + captured.err
    with pytest.raises(RuntimeError):
        ro_setup.verify_readonly_grants(['GRANT ALL PRIVILEGES ON *.* TO `museum_readonly`@`localhost`'])
    with pytest.raises(RuntimeError):
        ro_setup.verify_readonly_grants(['GRANT SELECT ON `museum_logs`.`users` TO `museum_readonly`@`localhost`'])


def test_users_and_curator_scoping_on_temp_db(tmp_path, monkeypatch):
    from backend.app import management

    rw, _ = _make_temp_engines(tmp_path)
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: rw)
    monkeypatch.setattr(access, 'audit', lambda *a, **kw: None)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with rw.begin() as conn:
        conn.execute(mysql_db.users.insert(), [
            {'id': 1, 'username': 'mgr1', 'display_name': 'Manager One', 'email': None, 'password_hash': 'h', 'role': 'MANAGER', 'is_active': True, 'must_change_password': False, 'created_at': now},
            {'id': 2, 'username': 'cur1', 'display_name': 'Curator One', 'email': None, 'password_hash': 'h', 'role': 'CURATOR', 'is_active': True, 'must_change_password': False, 'created_at': now},
            {'id': 3, 'username': 'cur2', 'display_name': 'Curator Two', 'email': None, 'password_hash': 'h', 'role': 'CURATOR', 'is_active': True, 'must_change_password': False, 'created_at': now},
        ])
        conn.execute(mysql_db.upload_log.insert(), [
            {'id': 'u1' * 16, 'created_at': now, 'filename': 'mine.pdf', 'artifact_id': 'UPL-000001', 'status': 'UNIQUE', 'duration_ms': 12.0, 'user_id': 2, 'role': 'CURATOR'},
            {'id': 'u2' * 16, 'created_at': now, 'filename': 'theirs.pdf', 'artifact_id': 'UPL-000002', 'status': 'UNIQUE', 'duration_ms': 15.0, 'user_id': 3, 'role': 'CURATOR'},
        ])

    mgr_req = Request({'type': 'http', 'method': 'GET', 'path': '/api/manager/users', 'headers': [], 'query_string': b'', 'scheme': 'http'})
    mgr_req.state.principal = {'id': 1, 'role': 'MANAGER'}
    users_payload = asyncio.run(management.list_users(mgr_req))
    assert len(users_payload['items']) == 3

    cur_req = Request({'type': 'http', 'method': 'GET', 'path': '/api/curator/uploads', 'headers': [], 'query_string': b'', 'scheme': 'http'})
    cur_req.state.principal = {'id': 2, 'role': 'CURATOR'}
    uploads_payload = asyncio.run(management.curator_uploads(cur_req))
    assert [row['filename'] for row in uploads_payload['items']] == ['mine.pdf']
    with pytest.raises(HTTPException) as forbidden_approve:
        asyncio.run(management.manage_upload('UPL-000001', 'approve', cur_req))
    assert forbidden_approve.value.status_code == 403
    with pytest.raises(HTTPException) as other_curator_file:
        asyncio.run(management.manage_upload('UPL-000002', 'unpublish', cur_req))
    assert other_curator_file.value.status_code == 404


def test_retention_purge_covers_access_tables_and_screenshots(tmp_path, monkeypatch):
    from analytics import purge

    rw, _ = _make_temp_engines(tmp_path)
    shots = tmp_path / 'report_screenshots'
    shots.mkdir()
    shot_name = 'b' * 32 + '.jpg'
    (shots / shot_name).write_bytes(b'jpg')
    monkeypatch.setattr(purge.config, 'DATA', tmp_path)

    old_ts = datetime(2020, 1, 1)
    with rw.begin() as conn:
        conn.execute(mysql_db.schema_migrations.insert().values(version=7, name='007.sql', applied_at=old_ts))
        conn.execute(mysql_db.scan_events.insert().values(id='s' * 32, artifact_id='CMA-1', session_hash='h' * 64, created_at=old_ts, source='camera'))
        conn.execute(mysql_db.audit_log.insert().values(id='a' * 32, created_at=old_ts, action='login', result='ok'))
        conn.execute(mysql_db.problem_reports.insert().values(id='p' * 32, created_at=old_ts, session_hash='h' * 64, category='other', message='Old report', screenshot_path=shot_name, status='new'))
        conn.execute(mysql_db.email_outbox.insert().values(id='e' * 32, recipient='x@example.org', subject='S', body='B', created_at=old_ts, attempts=0, next_attempt_at=old_ts))
        conn.execute(mysql_db.curator_tasks.insert().values(id='t' * 32, note='Done task', created_at=old_ts, created_by=1, status='done'))
        conn.execute(mysql_db.user_sessions.insert().values(token_hash='x' * 64, user_id=1, csrf_hash='y' * 64, created_at=old_ts, expires_at=old_ts, last_seen_at=old_ts))

        counts = purge._purge_access(conn, 90, now=datetime(2026, 12, 9))
    assert counts['scan_events'] == 1 and counts['audit_log'] == 1 and counts['problem_reports'] == 1
    assert counts['email_outbox'] == 1 and counts['curator_tasks'] == 1 and counts['expired_sessions'] == 1
    assert not (shots / shot_name).exists()


def test_unrestricted_passwords_and_persistence_and_session_invalidation(tmp_path, monkeypatch, caplog):
    from argon2 import PasswordHasher
    from fastapi.testclient import TestClient
    from backend.app import main

    caplog.set_level('DEBUG')
    rw_initial, _ = _make_temp_engines(tmp_path)
    db_file = tmp_path / 'analytics_test.db'
    current_engine = {'rw': rw_initial}
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: current_engine['rw'])
    monkeypatch.setattr(access, 'enabled', lambda: True)
    monkeypatch.setattr(config, 'PASSWORD_FORCE_CHANGE', False)
    access._attempts.clear()

    def _login(c: TestClient, username: str, password: str):
        r = c.post('/api/auth/login', json={'username': username, 'password': password})
        if r.status_code == 200:
            c.headers.update({'X-CSRF-Token': r.json()['csrf_token']})
        return r

    # 1. Bootstrap manager with single-char password "a", and check validation bounds
    with TestClient(main.app) as mgr_client:
        r_empty = mgr_client.post('/api/auth/bootstrap', json={'username': 'mgr1', 'password': ''})
        assert r_empty.status_code == 422
        r_huge = mgr_client.post('/api/auth/bootstrap', json={'username': 'mgr1', 'password': 'x' * 5000})
        assert r_huge.status_code == 422
        assert '1024' in r_huge.json()['message']

        r_boot = mgr_client.post('/api/auth/bootstrap', json={'username': 'mgr1', 'password': 'a'})
        assert r_boot.status_code == 200
        assert _login(mgr_client, 'mgr1', 'a ').status_code == 401
        r_mgr = _login(mgr_client, 'mgr1', 'a')
        assert r_mgr.status_code == 200
        assert r_mgr.json()['must_change_password'] is False

        # Reject empty & 5000-char passwords on create & reset
        assert mgr_client.post('/api/manager/users', json={'username': 'bad1', 'display_name': 'B1', 'password': '', 'role': 'CURATOR'}).status_code == 422
        r_too_long = mgr_client.post('/api/manager/users', json={'username': 'bad2', 'display_name': 'B2', 'password': 'p' * 5000, 'role': 'CURATOR'})
        assert r_too_long.status_code == 422
        assert '1024' in r_too_long.json()['message']

        long_unicode = '🔑 museum नाट्य ' * 25
        cases = [
            ('cur_one', '1'),
            ('cur_spaces', '    '),
            ('cur_same', 'cur_same'),
            ('cur_unicode', long_unicode),
            ('cur_marker', 'PwNoRules_987! '),
            ('cur_x', '1234'),
        ]
        user_ids = {}
        for uname, pw in cases:
            cr = mgr_client.post('/api/manager/users', json={'username': uname, 'display_name': uname, 'password': pw, 'role': 'CURATOR'})
            assert cr.status_code == 200, cr.text
            assert cr.json()['must_change_password'] is False
            user_ids[uname] = cr.json()['id']

        assert mgr_client.patch(f"/api/manager/users/{user_ids['cur_one']}", json={'password': ''}).status_code == 422
        assert mgr_client.patch(f"/api/manager/users/{user_ids['cur_one']}", json={'password': 'z' * 5000}).status_code == 422

    # 2. Each unrestricted password logs in cleanly without forced change and preserves exact whitespace
    for uname, pw in cases:
        with TestClient(main.app) as c:
            res = _login(c, uname, pw)
            assert res.status_code == 200, (uname, res.text)
            assert res.json()['must_change_password'] is False
    with TestClient(main.app) as c:
        assert _login(c, 'cur_spaces', '   ').status_code == 401
        assert _login(c, 'cur_spaces', '     ').status_code == 401

    # 3. Change password to same-as-temp ("1" -> "1"), to "x", reject empty / 5000-char, and invalidate OTHER sessions
    with TestClient(main.app) as c_one:
        assert _login(c_one, 'cur_one', '1').status_code == 200
        assert c_one.post('/api/auth/password', json={'current_password': '1', 'new_password': ''}).status_code == 422
        assert c_one.post('/api/auth/password', json={'current_password': '1', 'new_password': 'q' * 5000}).status_code == 422
        r_same = c_one.post('/api/auth/password', json={'current_password': '1', 'new_password': '1'})
        assert r_same.status_code == 200 and r_same.json()['message'] == 'Password saved.'

    with TestClient(main.app) as c_other, TestClient(main.app) as c_primary:
        assert _login(c_other, 'cur_x', '1234').status_code == 200
        assert _login(c_primary, 'cur_x', '1234').status_code == 200
        r_chg = c_primary.post('/api/auth/password', json={'current_password': '1234', 'new_password': 'x'})
        assert r_chg.status_code == 200
        # Current session stays signed in; other session is invalidated
        assert c_primary.get('/api/auth/me').json()['username'] == 'cur_x'
        assert c_other.get('/api/auth/me').json()['guest'] is True

    # 4. Simulate backend restart: dispose engines and point to a brand-new SQLAlchemy engine
    mysql_db.dispose_engines()
    current_engine['rw'].dispose()


    current_engine['rw'] = create_engine(f'sqlite:///{db_file.as_posix()}', future=True)
    access._attempts.clear()

    with TestClient(main.app) as c_post:
        assert _login(c_post, 'cur_x', '1234').status_code == 401
        assert _login(c_post, 'cur_x', 'x').status_code == 200
        assert _login(c_post, 'cur_unicode', long_unicode).status_code == 200
        assert _login(c_post, 'cur_spaces', '    ').status_code == 200
        assert _login(c_post, 'cur_one', '1').status_code == 200

    # 5. Argon2 rehash-on-login preserves exact spaces-only password without normalizing
    old_hasher = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1)
    old_hash = old_hasher.hash('    ')
    assert access.passwords.check_needs_rehash(old_hash) is True
    with current_engine['rw'].begin() as conn:
        conn.execute(mysql_db.users.update().where(mysql_db.users.c.username == 'cur_spaces').values(password_hash=old_hash))
    with TestClient(main.app) as c_rehash:
        assert _login(c_rehash, 'cur_spaces', '    ').status_code == 200
        with current_engine['rw'].connect() as conn:
            upgraded_hash = conn.execute(mysql_db.users.select().where(mysql_db.users.c.username == 'cur_spaces')).mappings().first()['password_hash']
        assert upgraded_hash != old_hash
        assert _login(c_rehash, 'cur_spaces', '    ').status_code == 200
        assert _login(c_rehash, 'cur_spaces', '   ').status_code == 401

    # 6. PASSWORD_FORCE_CHANGE=True still enforces must_change_password and clears it atomically
    monkeypatch.setattr(config, 'PASSWORD_FORCE_CHANGE', True)
    with TestClient(main.app) as mgr_client:
        assert _login(mgr_client, 'mgr1', 'a').status_code == 200
        r_fc = mgr_client.post('/api/manager/users', json={'username': 'cur_force', 'display_name': 'Force', 'password': 'pw', 'role': 'CURATOR'})
        assert r_fc.status_code == 200 and r_fc.json()['must_change_password'] is True
    with TestClient(main.app) as c_fc:
        r_login_fc = _login(c_fc, 'cur_force', 'pw')
        assert r_login_fc.status_code == 200 and r_login_fc.json()['must_change_password'] is True
        assert c_fc.get('/api/curator/uploads').status_code == 403
        assert c_fc.post('/api/auth/password', json={'current_password': 'pw', 'new_password': 'pw2'}).status_code == 200
        assert c_fc.get('/api/auth/me').json()['must_change_password'] is False
        assert c_fc.get('/api/curator/uploads').status_code == 200

    # 7. Plaintext passwords must never appear in audit_log or Python logs
    with current_engine['rw'].connect() as conn:
        audit_rows = [str(dict(r)) for r in conn.execute(mysql_db.audit_log.select()).mappings().all()]
    combined = '\n'.join(audit_rows) + '\n' + caplog.text
    for pw_marker in ('PwNoRules_987! ', long_unicode):
        assert pw_marker not in combined
    current_engine['rw'].dispose()


def test_staff_password_reset_and_one_time_recovery_over_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import main

    rw, _ = _make_temp_engines(tmp_path)
    monkeypatch.setattr(mysql_db, 'get_rw_engine', lambda: rw)
    monkeypatch.setattr(access, 'enabled', lambda: True)
    monkeypatch.setattr(config, 'PASSWORD_FORCE_CHANGE', False)
    access._attempts.clear()
    access._recovery_attempts.clear()

    manager, curator, guest = TestClient(main.app), TestClient(main.app), TestClient(main.app)
    try:
        assert manager.post('/api/auth/bootstrap', json={'username': 'manager', 'password': 'first-secret'}).status_code == 200
        login = manager.post('/api/auth/login', json={'username': 'manager', 'password': 'first-secret'})
        assert login.status_code == 200
        manager.headers.update({'X-CSRF-Token': login.json()['csrf_token']})
        created = manager.post('/api/manager/users', json={
            'username': 'curator', 'display_name': 'Curator', 'password': 'old-secret', 'role': 'CURATOR',
        })
        assert created.status_code == 200
        curator_id = created.json()['id']
        assert curator.post('/api/auth/login', json={'username': 'CURATOR', 'password': 'old-secret'}).status_code == 200

        reset = manager.patch(f'/api/manager/users/{curator_id}', json={'password': 'manager-set-secret'})
        assert reset.status_code == 200
        assert curator.get('/api/auth/me').json()['guest'] is True
        assert guest.post('/api/auth/login', json={'username': 'curator', 'password': 'old-secret'}).status_code == 401
        assert guest.post('/api/auth/login', json={'username': 'CURATOR', 'password': 'manager-set-secret'}).status_code == 200

        issued = manager.post(f'/api/manager/users/{curator_id}/recovery-code')
        assert issued.status_code == 200
        code = issued.json()['code']
        assert issued.json()['expires_in_minutes'] == 15
        with rw.connect() as conn:
            saved = conn.execute(select(mysql_db.password_recovery_codes.c.token_hash)).scalar_one()
            assert code != saved and len(saved) == 64
        assert curator.post('/api/auth/recover', json={
            'username': 'curator', 'code': 'wrong-code', 'new_password': 'bad',
        }).status_code == 400
        assert curator.post('/api/auth/recover', json={
            'username': 'curator', 'code': code, 'new_password': 'recovered-secret',
        }).status_code == 200
        assert guest.get('/api/auth/me').json()['guest'] is True
        assert curator.post('/api/auth/recover', json={
            'username': 'curator', 'code': code, 'new_password': 'replay',
        }).status_code == 400
        assert curator.post('/api/auth/login', json={'username': 'curator', 'password': 'manager-set-secret'}).status_code == 401
        assert curator.post('/api/auth/login', json={'username': 'curator', 'password': 'recovered-secret'}).status_code == 200

        manager_code = manager.post(f"/api/manager/users/{login.json()['id']}/recovery-code")
        assert manager_code.status_code == 200
        assert guest.post('/api/auth/recover', json={
            'username': 'manager', 'code': manager_code.json()['code'], 'new_password': 'new-manager-secret',
        }).status_code == 200
        assert manager.get('/api/auth/me').json()['guest'] is True
        assert manager.post('/api/auth/login', json={'username': 'manager', 'password': 'new-manager-secret'}).status_code == 200

    finally:
        manager.close()
        curator.close()
        guest.close()
    rw.dispose()
