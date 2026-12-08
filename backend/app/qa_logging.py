"""Bounded asynchronous MySQL persistence for anonymous chat analytics."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import queue
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger('museum.qa_logging')
ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / 'db' / 'mysql'
EMAIL_RE = re.compile(r'(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])')
PHONE_RE = re.compile(r'(?<!\w)(?:\+?\d[\d(). -]{7,}\d)(?!\w)')
SECRET_RE = re.compile(r'(?i)\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{8,}|bearer\s+\S+|(?:password|passwd|api[_ -]?key|access[_ -]?token)\s*[:=]\s*[^\s,;]+)')


def utc_now_sql() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S.%f')


def redact_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value)
    text = EMAIL_RE.sub('[redacted-email]', text)
    text = PHONE_RE.sub('[redacted-phone]', text)
    return SECRET_RE.sub('[redacted-secret]', text)


def session_hash(session_id: str, salt: str) -> str:
    return hmac.new(salt.encode('utf-8'), (session_id or '').encode('utf-8'), hashlib.sha256).hexdigest()


def build_qa_record(*, body, trace, answer: str, scores: dict | None, artifact_source: str,
                    retrieval_ms: float | None, ttft_ms: float | None, total_ms: float,
                    error: bool, session_salt: str, user_id=None, role=None) -> tuple[dict, list[dict]]:
    """Build the minimal redacted database row and its actual retrieval sources."""
    data = trace.data if hasattr(trace, 'data') else trace
    path = data.get('path') or ''
    score = scores if isinstance(scores, dict) else {}
    refusal = (score.get('refusal') or {}).get('refused') is True
    status = 'error' if error else 'refused' if refusal or path.startswith('refusal_') else 'answered'
    created_at = utc_now_sql()
    rerank = [item.get('score') for item in data.get('reranker_scores', [])
              if isinstance(item, dict) and isinstance(item.get('score'), (int, float))]
    rerank += [item.get('score') for item in data.get('tier2_reranker_scores', [])
               if isinstance(item, dict) and isinstance(item.get('score'), (int, float))]
    original = data.get('original_provenance') or {}
    generation = (original.get('generation') if path == 'cache_hit' else data.get('generation')) or {}
    vector = (original.get('vector_db') if path == 'cache_hit' else data.get('vector_db')) or {}
    chunk_ids = list(generation.get('chunk_ids') or [])
    if not chunk_ids and path == 'structured_fast_path':
        chunk_ids = [f'structured:{body.artifact_id}']
    if not chunk_ids:
        chunk_ids = [item.get('chunk_id') for item in vector.get('hits', []) if item.get('chunk_id')]
    score_map = {item['chunk_id']: item.get('score') for item in data.get('reranker_scores', [])
                 if isinstance(item, dict) and item.get('chunk_id')}
    score_map.update({item['chunk_id']: item.get('score') for item in original.get('reranker_scores', [])
                      if isinstance(item, dict) and item.get('chunk_id')})
    selected_chunks = (data.get('refinement') or {}).get('selected_chunks') or []
    parent_by_span = {item.get('id'): item.get('parent_id') for item in selected_chunks
                      if isinstance(item, dict) and item.get('id')}
    evidence = generation.get('evidence') or selected_chunks
    artifact_by_span = {item.get('id'): item.get('artifact_id') for item in evidence
                        if isinstance(item, dict) and item.get('id') and item.get('artifact_id')}
    roamed = bool((data.get('roaming') or {}).get('queried'))
    sources = []
    seen = set()
    for chunk_id in chunk_ids:
        if not isinstance(chunk_id, str) or not chunk_id or chunk_id in seen:
            continue
        seen.add(chunk_id)
        sources.append({'artifact_id': artifact_by_span.get(chunk_id, body.artifact_id), 'chunk_id': chunk_id,
                        'score': score_map.get(chunk_id, score_map.get(parent_by_span.get(chunk_id)))})
    supported = score.get('supported_count')
    unsupported = score.get('unsupported_count')
    record = {
        'created_at': created_at,
        'session_id_hash': session_hash(body.session_id or data.get('request_id', uuid.uuid4().hex), session_salt),
        'artifact_id': body.artifact_id,
        'artifact_source': artifact_source or 'original',
        'question': redact_text(body.question) or '',
        'answer': redact_text(answer) or '',
        'answer_status': status,
        'answer_status_detail': ('answered_roamed' if (data.get('roaming') or {}).get('used') else 'answered_local') if status == 'answered'
                                else ('roaming_no_evidence' if roamed and status == 'refused' else data.get('refusal_reason') or status),
        'roamed': roamed,
        'crag_band': data.get('final_crag_label') or data.get('crag_label') or data.get('initial_crag_label'),
        'top_rerank_score': max(rerank) if rerank else None,
        'retrieval_ms': retrieval_ms,
        'ttft_ms': ttft_ms,
        'total_ms': total_ms,
        'cache_hit': path == 'cache_hit',
        'model': (data.get('llm') or {}).get('model'),
        'faithfulness': score.get('faithfulness'),
        'est_accuracy': score.get('estimated_accuracy'),
        'supported_sentences': int(supported or 0),
        'unsupported_sentences': int(unsupported or 0),
        'hallucination_flag': score.get('hallucination_check'),
        'integrity_passed': (data.get('integrity') or {}).get('passed'),
        'language': getattr(body, 'language', 'en-IN'),
        'input_mode': getattr(body, 'input_mode', 'text'),
        'user_id': user_id,
        'role': role,
    }
    return record, sources


def migration_files(directory: Path = MIGRATIONS):
    files = []
    for path in sorted(directory.glob('[0-9][0-9][0-9]_*.sql')):
        try:
            version = int(path.name.split('_', 1)[0])
        except ValueError:
            continue
        files.append((version, path))
    return files


def apply_migrations(connection, directory: Path = MIGRATIONS) -> int:
    """Apply numbered SQL files once; DDL contains no secret-bearing values."""
    with connection.cursor() as cur:
        cur.execute('''CREATE TABLE IF NOT EXISTS schema_migrations (
            version INT NOT NULL PRIMARY KEY,
            name VARCHAR(255) NOT NULL,
            applied_at DATETIME(6) NOT NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci''')
        connection.commit()
        cur.execute('SELECT version FROM schema_migrations')
        applied = {int(row['version'] if isinstance(row, dict) else row[0]) for row in cur.fetchall()}
        for version, path in migration_files(directory):
            if version in applied:
                continue
            sql = path.read_text(encoding='utf-8')
            for statement in (part.strip() for part in sql.split(';')):
                if statement:
                    cur.execute(statement)
            cur.execute('INSERT INTO schema_migrations(version, name, applied_at) VALUES (%s, %s, %s)',
                        (version, path.name, utc_now_sql()))
            connection.commit()
            applied.add(version)
    return max(applied, default=0)


def mysql_connection(*, host: str, port: int, database: str, user: str, password: str, timeout: int = 2):
    import pymysql

    return pymysql.connect(host=host, port=port, database=database, user=user, password=password,
                           charset='utf8mb4', autocommit=False, connect_timeout=timeout,
                           read_timeout=max(3, timeout), write_timeout=max(3, timeout))


def configured_connection():
    from . import config
    if config.MYSQL_HOST not in ('127.0.0.1', 'localhost'):
        raise ValueError('MySQL Q&A logging is restricted to localhost')
    return mysql_connection(host=config.MYSQL_HOST, port=config.MYSQL_PORT, database=config.MYSQL_DB,
                            user=config.MYSQL_USER, password=config.MYSQL_PASSWORD)


def inspect_mysql():
    """Return safe diagnostics without exposing connection details or credentials."""
    from . import config
    if not config.MYSQL_ENABLED:
        return {'enabled': False, 'connected': False, 'schema_version': None, 'last_write_at': None}
    connection = None
    try:
        connection = configured_connection()
        with connection.cursor() as cur:
            cur.execute('SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations')
            version_row = cur.fetchone()
            version = version_row['version'] if isinstance(version_row, dict) else version_row[0]
            cur.execute('SELECT MAX(created_at) AS written_at FROM qa_log')
            write_row = cur.fetchone()
            written = write_row['written_at'] if isinstance(write_row, dict) else write_row[0]
        return {'enabled': True, 'connected': True, 'schema_version': int(version or 0),
                'last_write_at': written.isoformat(sep=' ') if hasattr(written, 'isoformat') else written}
    except Exception:
        return {'enabled': True, 'connected': False, 'schema_version': None, 'last_write_at': None}
    finally:
        if connection is not None:
            connection.close()


class QALogger:
    """A bounded chat-path enqueue feeding one retrying database writer thread."""
    def __init__(self, *, data_dir: Path, connection_factory=None, queue_size: int = 512, retry_seconds: float = 2.0):
        self.data_dir = Path(data_dir)
        self.buffer_path = self.data_dir / 'logs' / 'qa_buffer.jsonl'
        self.replay_path = self.data_dir / 'logs' / 'qa_buffer.replay.jsonl'
        self.queue: queue.Queue = queue.Queue(maxsize=queue_size)
        self.connection_factory = connection_factory or configured_connection
        self.retry_seconds = max(0.2, retry_seconds)
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.buffer_lock = threading.Lock()
        self.status_lock = threading.Lock()
        self.status = {'connected': False, 'schema_version': 0, 'last_write_at': None, 'buffered': 0}
        self.thread: threading.Thread | None = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, name='qa-mysql-writer', daemon=True)
        self.thread.start()

    def stop(self, timeout: float = 0.5):
        self.stop_event.set()
        self.wake_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=max(0.0, timeout))

    def enqueue_qa(self, record: dict, sources: list[dict]) -> str | None:
        qa_id = uuid.uuid4().hex
        event = {'kind': 'qa', 'qa_id': qa_id, 'record': record, 'sources': sources}
        return qa_id if self._enqueue(event) else None

    def enqueue_feedback(self, qa_id: str, rating: int, comment: str | None = None) -> bool:
        return self._enqueue({'kind': 'feedback', 'id': uuid.uuid4().hex, 'qa_id': qa_id,
                              'rating': int(rating), 'comment': redact_text(comment), 'created_at': utc_now_sql()})

    def enqueue_upload(self, result: dict) -> bool:
        return self._enqueue({'kind': 'upload', 'id': uuid.uuid4().hex, 'record': {
            'created_at': utc_now_sql(), 'filename': redact_text(result.get('filename') or 'document.pdf')[:255],
            'sha256': result.get('sha256'), 'artifact_id': result.get('artifact_id'),
            'status': result.get('outcome') or result.get('status') or 'REJECTED',
            'reason': (redact_text(result.get('reason')) or '')[:1000] or None,
            'similarity': result.get('similarity'), 'duration_ms': result.get('duration_ms'),
            'user_id': result.get('user_id'), 'role': result.get('role'),
        }})

    def enqueue_scan(self, artifact_id: str, visitor_session: str, source: str,
                     *, user_id=None, role=None, session_salt: str) -> bool:
        if source not in ('camera', 'upload', 'paste', 'link'):
            source = 'link'
        return self._enqueue({'kind': 'scan', 'id': uuid.uuid4().hex, 'record': {
            'artifact_id': artifact_id, 'session_hash': session_hash(visitor_session, session_salt),
            'source': source, 'created_at': utc_now_sql(), 'user_id': user_id, 'role': role,
        }})

    def enqueue_report(self, record: dict) -> bool:
        clean = {**record, 'name': (redact_text(record.get('name')) or '')[:160] or None,
                 'message': (redact_text(record.get('message')) or '')[:4000],
                 'page_url': (redact_text(record.get('page_url')) or '')[:500] or None}
        return self._enqueue({'kind': 'report', 'id': clean['id'], 'record': clean})

    def _enqueue(self, event: dict) -> bool:
        try:
            self.queue.put_nowait(event)
        except queue.Full:
            try:
                self._append_buffer(event)
            except OSError:
                log.warning('Q&A analytics queue and disk buffer are unavailable; visitor response remains unaffected')
                return False
        self.wake_event.set()
        return True

    def _append_buffer(self, event: dict):
        encoded = json.dumps(event, ensure_ascii=False, separators=(',', ':')) + '\n'
        self.buffer_path.parent.mkdir(parents=True, exist_ok=True)
        with self.buffer_lock:
            with self.buffer_path.open('a', encoding='utf-8', newline='\n') as handle:
                handle.write(encoded)
                handle.flush()
        self._set_status(buffered=True)

    def _set_status(self, **values):
        with self.status_lock:
            self.status.update(values)

    def snapshot(self):
        with self.status_lock:
            result = dict(self.status)
        result['queued'] = self.queue.qsize()
        return result

    def _connect_and_migrate(self):
        connection = self.connection_factory()
        try:
            version = apply_migrations(connection)
            self._set_status(connected=True, schema_version=version)
            return connection
        except Exception:
            connection.close()
            raise

    def _run(self):
        connection = None
        retry_at = 0.0
        while not self.stop_event.is_set() or not self.queue.empty():
            item = None
            try:
                item = self.queue.get(timeout=0.3)
            except queue.Empty:
                self.wake_event.clear()
            now = time.monotonic()
            if connection is None and now >= retry_at:
                try:
                    connection = self._connect_and_migrate()
                    self._replay_buffer(connection)
                except Exception:
                    if connection is not None:
                        try:
                            connection.close()
                        except Exception:
                            pass
                    connection = None
                    retry_at = time.monotonic() + self.retry_seconds
                    self._set_status(connected=False)
                    if item is not None:
                        try:
                            self._append_buffer(item)
                        except OSError:
                            log.warning('Q&A analytics could not reach MySQL or the local buffer; visitor response remains unaffected')
                        self.queue.task_done()
                    continue
            elif connection is None and item is not None:
                try:
                    self._append_buffer(item)
                except OSError:
                    log.warning('Q&A analytics local buffer write failed; visitor response remains unaffected')
                self.queue.task_done()
                continue

            if connection is None:
                continue
            try:
                if item is not None:
                    self._apply_event(connection, item)
                    self._set_status(connected=True, last_write_at=utc_now_sql())
                    self.queue.task_done()
                elif self.replay_path.exists() or self.buffer_path.exists():
                    self._replay_buffer(connection)
            except Exception:
                try:
                    connection.close()
                except Exception:
                    pass
                connection = None
                retry_at = time.monotonic() + self.retry_seconds
                self._set_status(connected=False)
                if item is not None:
                    try:
                        self._append_buffer(item)
                    except OSError:
                        log.warning('Q&A analytics local buffer write failed; visitor response remains unaffected')
                    self.queue.task_done()
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass

    def _replay_buffer(self, connection):
        for path in (self.replay_path, self.buffer_path):
            if not path.exists():
                continue
            if path == self.buffer_path:
                with self.buffer_lock:
                    if not path.exists():
                        continue
                    try:
                        os.replace(path, self.replay_path)
                    except OSError:
                        continue
            try:
                lines = self.replay_path.read_text(encoding='utf-8').splitlines()
            except OSError:
                raise
            for line in lines:
                event = json.loads(line)
                self._apply_event(connection, event)
            self.replay_path.unlink(missing_ok=True)
        self._set_status(buffered=False)

    def _apply_event(self, connection, event: dict):
        with connection.cursor() as cur:
            if event.get('kind') == 'qa':
                record = event['record']
                cur.execute('''INSERT INTO conversations(session_id_hash, started_at) VALUES (%s, %s)
                    ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)''',
                    (record['session_id_hash'], record['created_at']))
                conversation_id = cur.lastrowid
                if not conversation_id:
                    cur.execute('SELECT id FROM conversations WHERE session_id_hash=%s', (record['session_id_hash'],))
                    row = cur.fetchone()
                    conversation_id = row['id'] if isinstance(row, dict) else row[0]
                fields = ('created_at','artifact_id','artifact_source','question','answer','answer_status','answer_status_detail','roamed','crag_band',
                          'top_rerank_score','retrieval_ms','ttft_ms','total_ms','cache_hit','model','faithfulness',
                          'est_accuracy','supported_sentences','unsupported_sentences','hallucination_flag',
                          'integrity_passed','language','input_mode','user_id','role')
                values = [event['qa_id'], record['created_at'], conversation_id] + [record.get(k) for k in fields[1:]]
                placeholders = ','.join(['%s'] * len(values))
                columns = ','.join(('id','created_at','conversation_id') + fields[1:])
                cur.execute(f'INSERT IGNORE INTO qa_log({columns}) VALUES ({placeholders})', values)
                for source in event.get('sources', []):
                    cur.execute('''INSERT IGNORE INTO qa_sources(qa_id, artifact_id, chunk_id, score)
                        VALUES (%s, %s, %s, %s)''',
                        (event['qa_id'], source['artifact_id'], source['chunk_id'], source.get('score')))
            elif event.get('kind') == 'feedback':
                cur.execute('SELECT id FROM qa_log WHERE id=%s', (event['qa_id'],))
                if cur.fetchone():
                    cur.execute('''INSERT IGNORE INTO feedback(id, qa_id, rating, comment, created_at)
                        VALUES (%s, %s, %s, %s, %s)''',
                        (event['id'], event['qa_id'], event['rating'], event.get('comment'), event['created_at']))
                else:
                    connection.rollback()
                    return
            elif event.get('kind') == 'upload':
                record = event['record']
                fields = ('created_at','filename','sha256','artifact_id','status','reason','similarity','duration_ms','user_id','role')
                cur.execute('INSERT IGNORE INTO upload_log(id,' + ','.join(fields) + ') VALUES (' + ','.join(['%s'] * (len(fields) + 1)) + ')',
                            [event['id']] + [record.get(field) for field in fields])
            elif event.get('kind') == 'scan':
                record = event['record']
                cur.execute('INSERT IGNORE INTO scan_events(id,artifact_id,session_hash,created_at,source,user_id,role) '
                            'VALUES (%s,%s,%s,%s,%s,%s,%s)',
                            (event['id'], record['artifact_id'], record['session_hash'], record['created_at'],
                             record['source'], record.get('user_id'), record.get('role')))
            elif event.get('kind') == 'report':
                record = event['record']
                fields = ('created_at','user_id','session_hash','name','email','category','message','page_url','screenshot_path')
                cur.execute('INSERT IGNORE INTO problem_reports(id,' + ','.join(fields) + ') VALUES (' + ','.join(['%s'] * (len(fields) + 1)) + ')',
                            [event['id']] + [record.get(field) for field in fields])
                from . import config
                if config.SMTP_ENABLED and all((config.SMTP_HOST, config.SMTP_USER, config.SMTP_PASSWORD,
                                                config.SMTP_FROM, config.MANAGER_NOTIFY_EMAIL)):
                    cur.execute('INSERT IGNORE INTO email_outbox(id,report_id,recipient,subject,body,created_at,next_attempt_at) '
                                'VALUES (%s,%s,%s,%s,%s,%s,%s)',
                                (uuid.uuid5(uuid.NAMESPACE_URL, event['id'] + ':notify').hex, event['id'],
                                 config.MANAGER_NOTIFY_EMAIL, 'New museum guide problem report',
                                 'A new report is waiting in the manager inbox.', record['created_at'], record['created_at']))
            else:
                raise ValueError('Unknown Q&A log event')
        connection.commit()


def retention_cutoff(days: int, now: datetime | None = None) -> datetime:
    if days < 1:
        raise ValueError('Retention days must be at least 1')
    current = now or datetime.now(timezone.utc)
    return current - timedelta(days=days)


def purge_buffer(buffer_path: Path, days: int, now: datetime | None = None) -> int:
    cutoff = retention_cutoff(days, now).replace(tzinfo=None)
    path = Path(buffer_path)
    if not path.exists():
        return 0
    removed = 0
    kept = []
    with path.open(encoding='utf-8') as handle:
        for line in handle:
            try:
                event = json.loads(line)
                raw = event.get('record', {}).get('created_at') or event.get('created_at')
                created = datetime.strptime(raw, '%Y-%m-%d %H:%M:%S.%f')
                if created < cutoff:
                    removed += 1
                else:
                    kept.append(line if line.endswith('\n') else line + '\n')
            except (ValueError, TypeError, AttributeError):
                kept.append(line if line.endswith('\n') else line + '\n')
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(''.join(kept), encoding='utf-8')
    os.replace(temp, path)
    return removed


def purge_expired(connection, days: int, now: datetime | None = None) -> dict:
    cutoff = retention_cutoff(days, now).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S.%f')
    with connection.cursor() as cur:
        cur.execute('DELETE FROM upload_log WHERE created_at < %s', (cutoff,))
        uploads = cur.rowcount
        cur.execute('DELETE s FROM qa_sources s JOIN qa_log q ON q.id=s.qa_id WHERE q.created_at < %s', (cutoff,))
        sources = cur.rowcount
        cur.execute('DELETE f FROM feedback f JOIN qa_log q ON q.id=f.qa_id WHERE q.created_at < %s', (cutoff,))
        feedback = cur.rowcount
        cur.execute('DELETE FROM qa_log WHERE created_at < %s', (cutoff,))
        qa = cur.rowcount
        cur.execute('DELETE c FROM conversations c LEFT JOIN qa_log q ON q.conversation_id=c.id WHERE q.id IS NULL')
        conversations = cur.rowcount
    connection.commit()
    return {'qa': qa, 'sources': sources, 'feedback': feedback, 'conversations': conversations, 'uploads': uploads}
