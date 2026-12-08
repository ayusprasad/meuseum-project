import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import qa_logging
from backend.app import main
from backend.app import config


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.lastrowid = 41
        self.rowcount = 1
        self.rows = []
        self.description = []

    def execute(self, sql, params=None):
        self.db.statements.append((sql, params))
        if 'SELECT id FROM conversations' in sql:
            self.rows = [{'id': 41}]
        else:
            self.rows = []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class FakeConnection:
    def __init__(self):
        self.statements = []
        self.commits = 0
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def sample_row():
    body = SimpleNamespace(artifact_id='CMA-101358', question='Email me at visitor@example.org or +1 (555) 123-4567',
                           session_id='session-do-not-store', language='en-IN', input_mode='voice')
    trace = {'request_id': 'r' * 32, 'path': 'corrective_rag_local', 'crag_label': 'CORRECT',
             'vector_db': {'hits': [{'chunk_id': 'chunk-a'}]},
             'generation': {'chunk_ids': ['span-a']},
             'reranker_scores': [{'chunk_id': 'span-a', 'score': 0.91}],
             'llm': {'model': 'museum-guide:1.5b'}, 'integrity': {'passed': True}}
    scores = {'status': 'ready', 'faithfulness': 100, 'estimated_accuracy': 91, 'supported_count': 2,
              'unsupported_count': 0, 'hallucination_check': 'Passed', 'refusal': {'refused': False}}
    return qa_logging.build_qa_record(body=body, trace=trace, answer='A grounded answer.', scores=scores,
                                      artifact_source='original', retrieval_ms=8.2, ttft_ms=123.4,
                                      total_ms=512.8, error=False, session_salt='s' * 64)


def test_build_row_redacts_pii_hashes_session_and_tracks_prompt_sources():
    row, sources = sample_row()
    assert '[redacted-email]' in row['question'] and '[redacted-phone]' in row['question']
    assert row['session_id_hash'] == qa_logging.session_hash('session-do-not-store', 's' * 64)
    assert 'session-do-not-store' not in json.dumps(row)
    assert row['answer_status'] == 'answered' and row['crag_band'] == 'CORRECT'
    assert row['faithfulness'] == 100 and row['integrity_passed'] is True
    assert row['input_mode'] == 'voice' and row['language'] == 'en-IN'
    assert sources == [{'artifact_id': 'CMA-101358', 'chunk_id': 'span-a', 'score': 0.91}]


def test_cached_answers_and_refusals_are_logged_with_path_status():
    body = SimpleNamespace(artifact_id='CMA-101358', question='What is known?', session_id='s', language='en-US', input_mode='text')
    cached = {'request_id': 'c' * 32, 'path': 'cache_hit',
              'original_provenance': {'generation': {'chunk_ids': ['span-c']}},
              'vector_db': {'hits': []}, 'integrity': {'passed': True}}
    row, sources = qa_logging.build_qa_record(body=body, trace=cached, answer='A cached answer.', scores={'status':'ready'},
                                              artifact_source='uploaded', retrieval_ms=1, ttft_ms=2, total_ms=3,
                                              error=False, session_salt='x' * 64)
    assert row['cache_hit'] is True and row['answer_status'] == 'answered'
    assert sources == [{'artifact_id':'CMA-101358','chunk_id':'span-c','score':None}]
    refused = {**cached, 'path':'refusal_no_llm'}
    refused_row, _ = qa_logging.build_qa_record(body=body, trace=refused, answer='I cannot answer that.',
                                                scores={'status':'ready','refusal':{'refused':True}}, artifact_source='uploaded',
                                                retrieval_ms=1, ttft_ms=2, total_ms=3, error=False, session_salt='x' * 64)
    assert refused_row['cache_hit'] is False and refused_row['answer_status'] == 'refused'


def test_event_writer_inserts_one_qa_row_and_its_sources():
    row, sources = sample_row()
    connection = FakeConnection()
    logger = qa_logging.QALogger(data_dir=Path('.'))
    logger._apply_event(connection, {'kind': 'qa', 'qa_id': 'a' * 32, 'record': row, 'sources': sources})
    qa_inserts = [(sql, params) for sql, params in connection.statements if 'INSERT IGNORE INTO qa_log' in sql]
    source_inserts = [(sql, params) for sql, params in connection.statements if 'INSERT IGNORE INTO qa_sources' in sql]
    assert len(qa_inserts) == 1 and qa_inserts[0][1][0] == 'a' * 32
    assert len(source_inserts) == 1 and source_inserts[0][1] == ('a' * 32, 'CMA-101358', 'span-a', 0.91)
    assert connection.commits == 1


def test_roamed_source_keeps_its_artifact_and_upload_event_is_written(tmp_path):
    body = SimpleNamespace(artifact_id='CMA-101358', question='What is elsewhere?', session_id='test',
                           language='en-IN', input_mode='text')
    trace = {'path': 'corrective_rag_local', 'request_id': 'a' * 32,
             'generation': {'chunk_ids': ['foreign-span'], 'evidence': [
                 {'id': 'foreign-span', 'artifact_id': 'CMA-102578', 'parent_id': 'foreign-parent'}]},
             'roaming': {'queried': True, 'used': True}, 'integrity': {'passed': True}}
    row, sources = qa_logging.build_qa_record(body=body, trace=trace, answer='Documented elsewhere.',
        scores={'status': 'ready'}, artifact_source='original', retrieval_ms=1, ttft_ms=2,
        total_ms=3, error=False, session_salt='s' * 64)
    assert row['roamed'] is True and row['answer_status_detail'] == 'answered_roamed'
    assert sources[0]['artifact_id'] == 'CMA-102578'
    logger = qa_logging.QALogger(data_dir=tmp_path)
    assert logger.enqueue_upload({'filename': 'visitor@example.org.pdf', 'status': 'added',
                                  'outcome': 'UNIQUE', 'sha256': 'a' * 64, 'duration_ms': 17.5})
    event = logger.queue.get_nowait()
    assert '[redacted-email]' in event['record']['filename']
    connection = FakeConnection()
    logger._apply_event(connection, event)
    assert any('INSERT IGNORE INTO upload_log' in sql for sql, _ in connection.statements)


def test_enqueue_is_nonblocking_while_database_connection_is_slow(tmp_path, monkeypatch):
    monkeypatch.setattr(qa_logging, 'apply_migrations', lambda connection: 2)
    def slow_connect():
        time.sleep(0.25)
        return FakeConnection()
    logger = qa_logging.QALogger(data_dir=tmp_path, connection_factory=slow_connect)
    logger.start()
    prep_ms = []
    combined_ms = []
    enqueue_ms = []
    qa_id = None
    for _ in range(100):
        started = time.perf_counter()
        row, sources = sample_row()
        built = time.perf_counter()
        qa_id = logger.enqueue_qa(row, sources)
        finished = time.perf_counter()
        prep_ms.append((built - started) * 1000)
        enqueue_ms.append((finished - built) * 1000)
        combined_ms.append((finished - started) * 1000)
    p95_added_ms = sorted(enqueue_ms)[int(len(enqueue_ms) * 0.95) - 1]
    p50 = lambda values: sorted(values)[len(values) // 2]
    print(f'Q&A log foreground ms: prep p50/p95={p50(prep_ms):.3f}/{sorted(prep_ms)[94]:.3f}; '
          f'prep+enqueue p50/p95={p50(combined_ms):.3f}/{sorted(combined_ms)[94]:.3f}; '
          f'enqueue added p50/p95={p50(enqueue_ms):.3f}/{p95_added_ms:.3f}')
    logger.stop(timeout=0.4)
    assert qa_id and p95_added_ms < 20


def test_mysql_down_buffers_and_replays_when_connection_returns(tmp_path, monkeypatch):
    monkeypatch.setattr(qa_logging, 'apply_migrations', lambda connection: 2)
    available = {'value': False}
    database = FakeConnection()
    def connect():
        if not available['value']:
            raise OSError('database unavailable')
        return database
    logger = qa_logging.QALogger(data_dir=tmp_path, connection_factory=connect, retry_seconds=0.2)
    logger.start()
    row, sources = sample_row()
    qa_id = logger.enqueue_qa(row, sources)
    assert logger.enqueue_upload({'filename': 'offline.pdf', 'outcome': 'UNIQUE', 'status': 'added',
                                  'sha256': 'b' * 64, 'duration_ms': 5.0})
    deadline = time.monotonic() + 2
    while not logger.buffer_path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert logger.buffer_path.exists()
    available['value'] = True
    deadline = time.monotonic() + 3
    while logger.buffer_path.exists() or logger.replay_path.exists():
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    logger.stop(timeout=0.5)
    assert qa_id and not logger.buffer_path.exists() and not logger.replay_path.exists()
    assert any('INSERT IGNORE INTO qa_log' in sql for sql, _ in database.statements)
    assert any('INSERT IGNORE INTO upload_log' in sql for sql, _ in database.statements)


def test_retention_purges_old_buffer_rows_only(tmp_path):
    path = tmp_path / 'qa_buffer.jsonl'
    path.write_text('\n'.join([
        json.dumps({'kind': 'qa', 'record': {'created_at': '2025-01-01 00:00:00.000000'}}),
        json.dumps({'kind': 'qa', 'record': {'created_at': '2026-12-01 00:00:00.000000'}}),
    ]) + '\n', encoding='utf-8')
    removed = qa_logging.purge_buffer(path, 30, now=qa_logging.datetime(2026, 12, 8, tzinfo=qa_logging.timezone.utc))
    rows = path.read_text(encoding='utf-8').splitlines()
    assert removed == 1 and len(rows) == 1 and '2026-12-01' in rows[0]


def test_versioned_migrations_include_all_required_views():
    files = qa_logging.migration_files()
    sql = '\n'.join(path.read_text(encoding='utf-8') for _, path in files)
    required = {'v_top_questions', 'v_unanswered', 'v_artifact_popularity', 'v_daily_volume',
                'v_band_distribution', 'v_latency_p50_p95', 'v_hallucination_rate',
                'v_upload_outcomes', 'v_roaming_rate', 'v_questions_per_uploaded_artifact',
                'v_unanswered_after_roaming'}
    assert [version for version, _ in files] == sorted(version for version, _ in files)
    assert all(f'VIEW {view}' in sql for view in required)


def test_live_chat_queues_answer_scores_sources_and_survives_mysql_down(tmp_path, monkeypatch, traced_plan, successful_generation):
    traced_plan('CORRECT')

    class CaptureLogger:
        def __init__(self):
            self.rows = []
            self.feedback = []
        def enqueue_qa(self, record, sources):
            self.rows.append((record, sources))
            return 'b' * 32
        def enqueue_feedback(self, qa_id, rating, comment=None):
            self.feedback.append((qa_id, rating, comment))
            return True

    capture = CaptureLogger()
    with TestClient(main.app) as client:
        monkeypatch.setitem(main.state, 'qa_logger', capture)
        response = client.post('/api/chat', json={
            'artifact_id': 'CMA-101358', 'question': 'What materials were used?',
            'session_id': 'session-for-logging-test', 'allow_web': False,
            'language': 'en-IN', 'input_mode': 'voice',
        })
        blocks = [block for block in response.text.split('\n\n') if block.strip()]
        kinds = [block.split('\n', 1)[0].removeprefix('event: ') for block in blocks]
        score_block = next(block for block in blocks if block.startswith('event: scores'))
        scores = json.loads(score_block.split('data: ', 1)[1])
        assert response.status_code == 200 and kinds.index('done') < kinds.index('scores')
        assert scores['qa_id'] == 'b' * 32 and len(capture.rows) == 1
        row, sources = capture.rows[0]
        assert row['answer_status'] == 'answered' and row['faithfulness'] is not None
        assert row['session_id_hash'] != 'session-for-logging-test' and sources
        assert row['input_mode'] == 'voice' and row['language'] == 'en-IN'
        feedback = client.post('/api/feedback', json={'qa_id': 'b' * 32, 'rating': 1})
        assert feedback.status_code == 202 and capture.feedback == [('b' * 32, 1, None)]

        monkeypatch.setattr(qa_logging, 'apply_migrations', lambda connection: 2)
        unavailable = qa_logging.QALogger(data_dir=tmp_path, connection_factory=lambda: (_ for _ in ()).throw(OSError('offline')), retry_seconds=0.2)
        unavailable.start()
        monkeypatch.setitem(main.state, 'qa_logger', unavailable)
        offline_response = client.post('/api/chat', json={
            'artifact_id': 'CMA-101358', 'question': 'Describe the painted surface.',
            'session_id': 'offline-session', 'allow_web': False,
        })
        deadline = time.monotonic() + 2
        while not unavailable.buffer_path.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        unavailable.stop(timeout=0.5)
        assert offline_response.status_code == 200 and 'event: done' in offline_response.text
        assert unavailable.buffer_path.exists()


@pytest.mark.skipif(not config.MYSQL_ENABLED, reason='Set MYSQL_ENABLED=true for local MySQL integration verification')
def test_live_chat_persists_answer_scores_sources_and_feedback_to_mysql(monkeypatch, traced_plan, successful_generation):
    traced_plan('CORRECT')
    question = 'Describe the documented painted pattern for the database smoke check.'
    session_id = 'mysql-smoke-' + qa_logging.uuid.uuid4().hex
    qa_id = None
    connection = None
    try:
        with TestClient(main.app) as client:
            response = client.post('/api/chat', json={
                'artifact_id': 'CMA-101358', 'question': question, 'session_id': session_id,
                'allow_web': False, 'language': 'en-IN', 'input_mode': 'voice',
            })
            assert response.status_code == 200
            events = {}
            for block in response.text.replace('\r\n', '\n').split('\n\n'):
                if not block.startswith('event: '):
                    continue
                kind, data = block.split('\n', 1)
                events[kind.removeprefix('event: ')] = json.loads(data.removeprefix('data: '))
            scores = events['scores']
            qa_id = scores['qa_id']
            assert events['done']['pipeline']['integrity']['passed'] is True
            assert scores['status'] == 'ready'
            assert client.post('/api/feedback', json={'qa_id': qa_id, 'rating': 1}).status_code == 202

            row = None
            feedback_count = 0
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                connection = qa_logging.configured_connection()
                try:
                    with connection.cursor() as cur:
                        cur.execute('''SELECT q.question, q.answer_status, q.faithfulness, q.est_accuracy,
                                              q.input_mode, q.language, s.chunk_id
                                       FROM qa_log q LEFT JOIN qa_sources s ON s.qa_id=q.id WHERE q.id=%s''', (qa_id,))
                        row = cur.fetchone()
                        cur.execute('SELECT COUNT(*) FROM feedback WHERE qa_id=%s', (qa_id,))
                        feedback_count = cur.fetchone()[0]
                finally:
                    connection.close()
                    connection = None
                if row and feedback_count:
                    break
                time.sleep(0.05)
            assert row and row[0] == question and row[1] == 'answered'
            assert row[2] is not None and row[4] == 'voice' and row[5] == 'en-IN'
            assert row[6] and feedback_count == 1
    finally:
        if connection is None:
            try:
                connection = qa_logging.configured_connection()
            except Exception:
                connection = None
        if connection is not None and qa_id:
            try:
                with connection.cursor() as cur:
                    cur.execute('SELECT conversation_id FROM qa_log WHERE id=%s', (qa_id,))
                    found = cur.fetchone()
                    conversation_id = found[0] if found else None
                    cur.execute('DELETE FROM feedback WHERE qa_id=%s', (qa_id,))
                    cur.execute('DELETE FROM qa_sources WHERE qa_id=%s', (qa_id,))
                    cur.execute('DELETE FROM qa_log WHERE id=%s', (qa_id,))
                    if conversation_id:
                        cur.execute('DELETE FROM conversations WHERE id=%s AND NOT EXISTS (SELECT 1 FROM qa_log WHERE conversation_id=%s)',
                                    (conversation_id, conversation_id))
                connection.commit()
            finally:
                connection.close()
