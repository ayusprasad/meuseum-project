"""Central SQLAlchemy Core metadata, engines and read/write helpers for MySQL analytics and access control."""
from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Table,
    Text,
    create_engine,
    insert,
    select,
    text,
)
from sqlalchemy.engine import Connection, Engine, URL
from sqlalchemy.pool import QueuePool

from .. import config

metadata = MetaData()

users = Table(
    'users', metadata,
    Column('id', BigInteger().with_variant(Integer, 'sqlite'), primary_key=True, autoincrement=True),
    Column('username', String(80), nullable=False, unique=True),
    Column('display_name', String(160), nullable=False),
    Column('email', String(255)),
    Column('password_hash', String(255), nullable=False),
    Column('role', String(16), nullable=False),
    Column('is_active', Boolean, nullable=False, default=True),
    Column('must_change_password', Boolean, nullable=False, default=False),
    Column('created_at', DateTime, nullable=False),
    Column('last_login_at', DateTime),
    Column('failed_logins', SmallInteger, nullable=False, default=0),
    Column('locked_until', DateTime),
)

user_sessions = Table(
    'user_sessions', metadata,
    Column('token_hash', String(64), primary_key=True),
    Column('user_id', BigInteger, nullable=False),
    Column('csrf_hash', String(64), nullable=False),
    Column('created_at', DateTime, nullable=False),
    Column('expires_at', DateTime, nullable=False),
    Column('last_seen_at', DateTime, nullable=False),
)

password_recovery_codes = Table(
    'password_recovery_codes', metadata,
    Column('token_hash', String(64), primary_key=True),
    Column('user_id', BigInteger, nullable=False),
    Column('created_at', DateTime, nullable=False),
    Column('expires_at', DateTime, nullable=False),
    Column('created_by', BigInteger),
)

audit_log = Table(
    'audit_log', metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime, nullable=False),
    Column('user_id', BigInteger),
    Column('role', String(16)),
    Column('action', String(80), nullable=False),
    Column('target', String(200)),
    Column('result', String(32), nullable=False),
    Column('details_json', Text),
)

dashboard_ask_log = Table(
    'dashboard_ask_log', metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime, nullable=False),
    Column('user_id', BigInteger),
    Column('role', String(16)),
    Column('request_id', String(32), nullable=False),
    Column('question_redacted', Text, nullable=False),
    Column('status', String(32), nullable=False),
    Column('intent', String(80)),
    Column('details_json', Text),
)

conversations = Table(
    'conversations', metadata,
    Column('id', BigInteger, primary_key=True, autoincrement=True),
    Column('session_id_hash', String(64), nullable=False, unique=True),
    Column('started_at', DateTime, nullable=False),
)

qa_log = Table(
    'qa_log', metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime, nullable=False),
    Column('conversation_id', BigInteger, nullable=False),
    Column('artifact_id', String(100), nullable=False),
    Column('artifact_source', String(30)),
    Column('question', Text, nullable=False),
    Column('answer', Text, nullable=False),
    Column('answer_status', String(16), nullable=False),
    Column('crag_band', String(24)),
    Column('top_rerank_score', Float),
    Column('retrieval_ms', Float),
    Column('ttft_ms', Float),
    Column('total_ms', Float),
    Column('cache_hit', Boolean, nullable=False, default=False),
    Column('model', String(160)),
    Column('faithfulness', Float),
    Column('est_accuracy', Float),
    Column('supported_sentences', SmallInteger, nullable=False, default=0),
    Column('unsupported_sentences', SmallInteger, nullable=False, default=0),
    Column('hallucination_flag', String(40)),
    Column('integrity_passed', Boolean),
    Column('language', String(16)),
    Column('input_mode', String(16), nullable=False, default='text'),
    Column('roamed', Boolean, nullable=False, default=False),
    Column('answer_status_detail', String(64)),
    Column('user_id', BigInteger),
    Column('role', String(16)),
    Column('reviewed_at', DateTime),
    Column('reviewed_by', BigInteger),
)

qa_sources = Table(
    'qa_sources', metadata,
    Column('id', BigInteger, primary_key=True, autoincrement=True),
    Column('qa_id', String(32), nullable=False),
    Column('artifact_id', String(100), nullable=False),
    Column('chunk_id', String(160), nullable=False),
    Column('score', Float),
)

feedback = Table(
    'feedback', metadata,
    Column('id', String(32), primary_key=True),
    Column('qa_id', String(32), nullable=False),
    Column('rating', Integer, nullable=False),
    Column('comment', String(1000)),
    Column('created_at', DateTime, nullable=False),
)

upload_log = Table(
    'upload_log', metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime, nullable=False),
    Column('filename', String(255), nullable=False),
    Column('sha256', String(64)),
    Column('artifact_id', String(100)),
    Column('status', String(32), nullable=False),
    Column('reason', String(1000)),
    Column('similarity', Float),
    Column('duration_ms', Float),
    Column('user_id', BigInteger),
    Column('role', String(16)),
)

scan_events = Table(
    'scan_events', metadata,
    Column('id', String(32), primary_key=True),
    Column('artifact_id', String(100), nullable=False),
    Column('session_hash', String(64), nullable=False),
    Column('created_at', DateTime, nullable=False),
    Column('source', String(16), nullable=False),
    Column('user_id', BigInteger),
    Column('role', String(16)),
)

problem_reports = Table(
    'problem_reports', metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime, nullable=False),
    Column('user_id', BigInteger),
    Column('session_hash', String(64), nullable=False),
    Column('name', String(160)),
    Column('email', String(255)),
    Column('category', String(40), nullable=False),
    Column('message', Text, nullable=False),
    Column('page_url', String(500)),
    Column('screenshot_path', String(300)),
    Column('status', String(24), nullable=False, default='new'),
    Column('assigned_to', BigInteger),
    Column('resolution_note', Text),
)

curator_tasks = Table(
    'curator_tasks', metadata,
    Column('id', String(32), primary_key=True),
    Column('qa_id', String(32)),
    Column('artifact_id', String(100)),
    Column('note', String(1000), nullable=False),
    Column('created_at', DateTime, nullable=False),
    Column('created_by', BigInteger, nullable=False),
    Column('status', String(16), nullable=False, default='open'),
)

email_outbox = Table(
    'email_outbox', metadata,
    Column('id', String(32), primary_key=True),
    Column('report_id', String(32)),
    Column('recipient', String(255), nullable=False),
    Column('subject', String(200), nullable=False),
    Column('body', Text, nullable=False),
    Column('created_at', DateTime, nullable=False),
    Column('attempts', Integer, nullable=False, default=0),
    Column('next_attempt_at', DateTime, nullable=False),
    Column('delivered_at', DateTime),
)

artifact_catalog = Table(
    'artifact_catalog', metadata,
    Column('id', String(100), primary_key=True),
    Column('title', String(255), nullable=False),
    Column('source', String(30), nullable=False),
    Column('object_type', String(160)),
    Column('updated_at', DateTime, nullable=False),
)

schema_migrations = Table(
    'schema_migrations', metadata,
    Column('version', Integer, primary_key=True),
    Column('name', String(255), nullable=False),
    Column('applied_at', DateTime, nullable=False),
)

# Read-only analytics views (separate metadata so create_all never creates them as base tables)
view_metadata = MetaData()

v_dashboard_artifacts = Table(
    'v_dashboard_artifacts', view_metadata,
    Column('id', String(100), primary_key=True),
    Column('title', String(255)),
    Column('source', String(30)),
    Column('object_type', String(160)),
)

v_dashboard_visitors = Table(
    'v_dashboard_visitors', view_metadata,
    Column('day', DateTime),
    Column('visitors', Integer),
)

v_dashboard_scans = Table(
    'v_dashboard_scans', view_metadata,
    Column('id', String(32), primary_key=True),
    Column('artifact_id', String(100)),
    Column('session_hash', String(64)),
    Column('created_at', DateTime),
    Column('source', String(16)),
)

v_dashboard_questions = Table(
    'v_dashboard_questions', view_metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime),
    Column('artifact_id', String(100)),
    Column('question', Text),
    Column('answer_status', String(16)),
    Column('faithfulness', Float),
    Column('crag_band', String(24)),
    Column('roamed', Boolean),
    Column('total_ms', Float),
    Column('cache_hit', Boolean),
    Column('input_mode', String(16)),
    Column('answer_chars', Integer),
    Column('thumbs_up', Integer),
    Column('thumbs_down', Integer),
)

v_dashboard_failed = Table(
    'v_dashboard_failed', view_metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime),
    Column('artifact_id', String(100)),
    Column('question', Text),
    Column('answer_status', String(16)),
    Column('faithfulness', Float),
    Column('crag_band', String(24)),
    Column('roamed', Boolean),
    Column('thumbs_down', Integer),
)

v_top_questions = Table(
    'v_top_questions', view_metadata,
    Column('normalized_question', Text),
    Column('question', Text),
    Column('asked_count', Integer),
    Column('last_asked_at', DateTime),
)

v_upload_outcomes = Table(
    'v_upload_outcomes', view_metadata,
    Column('status', String(32)),
    Column('file_count', Integer),
    Column('avg_duration_ms', Float),
)

v_daily_volume = Table(
    'v_daily_volume', view_metadata,
    Column('day', DateTime),
    Column('total_questions', Integer),
    Column('answered', Integer),
    Column('refused', Integer),
    Column('errors', Integer),
)

v_roaming_rate = Table(
    'v_roaming_rate', view_metadata,
    Column('day', DateTime),
    Column('total_questions', Integer),
    Column('roamed_questions', Integer),
    Column('roamed_percent', Float),
)

v_latency_p50_p95 = Table(
    'v_latency_p50_p95', view_metadata,
    Column('sample_day', DateTime),
    Column('p50_ms', Float),
    Column('p95_ms', Float),
    Column('sample_count', Integer),
)

v_dashboard_reports = Table(
    'v_dashboard_reports', view_metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime),
    Column('category', String(40)),
    Column('status', String(24)),
    Column('page_url', String(500)),
)

v_dashboard_uploads = Table(
    'v_dashboard_uploads', view_metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', DateTime),
    Column('filename', String(255)),
    Column('artifact_id', String(100)),
    Column('status', String(32)),
    Column('reason', String(1000)),
    Column('duration_ms', Float),
    Column('uploader_username', String(80)),
    Column('uploader_name', String(160)),
)

ANALYTICS_VIEWS: dict[str, Table] = {
    tbl.name: tbl for tbl in (
        v_dashboard_artifacts,
        v_dashboard_visitors,
        v_dashboard_scans,
        v_dashboard_questions,
        v_dashboard_failed,
        v_top_questions,
        v_upload_outcomes,
        v_daily_volume,
        v_roaming_rate,
        v_latency_p50_p95,
        v_dashboard_reports,
        v_dashboard_uploads,
    )
}

_lock = threading.Lock()
_rw_state: dict[str, Any] = {'key': None, 'engine': None}
_ro_state: dict[str, Any] = {'key': None, 'engine': None}


def _validate_local_host() -> str:
    if config.MYSQL_HOST not in ('127.0.0.1', 'localhost') and not (os.getenv('DOCKER_CONTAINER') == 'true' and config.MYSQL_HOST == 'db'):
        raise ValueError('MySQL Q&A logging is restricted to localhost')
    return config.MYSQL_HOST


def _make_engine(*, user: str, password: str, read_timeout: int = 5, write_timeout: int = 5) -> Engine:
    host = _validate_local_host()
    url = URL.create(
        'mysql+pymysql',
        username=user,
        password=password,
        host=host,
        port=int(config.MYSQL_PORT),
        database=config.MYSQL_DB,
        query={'charset': 'utf8mb4'},
    )
    return create_engine(
        url,
        poolclass=QueuePool,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=5,
        max_overflow=10,
        future=True,
        connect_args={
            'connect_timeout': 2,
            'read_timeout': read_timeout,
            'write_timeout': write_timeout,
            'charset': 'utf8mb4',
        },
    )


def get_rw_engine() -> Engine:
    """Return the cached SQLAlchemy engine for museum_app (read/write)."""
    key = (config.MYSQL_HOST, int(config.MYSQL_PORT), config.MYSQL_DB, config.MYSQL_USER, config.MYSQL_PASSWORD)
    with _lock:
        if _rw_state['engine'] is None or _rw_state['key'] != key:
            old = _rw_state['engine']
            _rw_state['engine'] = _make_engine(user=config.MYSQL_USER, password=config.MYSQL_PASSWORD)
            _rw_state['key'] = key
            if old is not None:
                old.dispose()
        return _rw_state['engine']


def get_ro_engine() -> Engine:
    """Return the cached SQLAlchemy engine for museum_readonly (view SELECT only), lazily reading .env."""
    user, password = config.resolve_readonly_credentials()
    if not password or password.startswith('replace-'):
        raise ValueError('readonly_not_configured')
    key = (config.MYSQL_HOST, int(config.MYSQL_PORT), config.MYSQL_DB, user, password)
    with _lock:
        if _ro_state['engine'] is None or _ro_state['key'] != key:
            old = _ro_state['engine']
            _ro_state['engine'] = _make_engine(user=user, password=password, read_timeout=3, write_timeout=2)
            _ro_state['key'] = key
            if old is not None:
                old.dispose()
        return _ro_state['engine']


def dispose_engines() -> None:
    """Dispose cached SQLAlchemy pools (used on shutdown or tests)."""
    with _lock:
        for state in (_rw_state, _ro_state):
            if state['engine'] is not None:
                state['engine'].dispose()
                state['engine'] = None
                state['key'] = None


@contextmanager
def rw_connection():
    """Open an autocommitting SQLAlchemy RW transaction."""
    with get_rw_engine().begin() as conn:
        yield conn


@contextmanager
def ro_connection():
    """Open a read-only SQLAlchemy connection with statement timeout."""
    with get_ro_engine().connect() as conn:
        if conn.dialect.name == 'mysql':
            conn.execute(text('SET SESSION MAX_EXECUTION_TIME=1500'))
        yield conn


def raw_dbapi_connection():
    """Borrow a pooled PyMySQL DBAPI connection from the RW SQLAlchemy engine."""
    return get_rw_engine().raw_connection()


def insert_ignore(conn: Connection, table: Table):
    """Dialect-neutral INSERT IGNORE / OR IGNORE builder for SQLAlchemy Core."""
    stmt = insert(table)
    if conn.dialect.name == 'sqlite':
        return stmt.prefix_with('OR IGNORE')
    return stmt.prefix_with('IGNORE')


def sanitize_db_error(exc: Exception) -> str:
    """Produce a safe, secret-free diagnostic message for database connection failures."""
    text_msg = str(exc)
    if '1045' in text_msg or 'Access denied' in text_msg:
        return 'Authentication rejected for museum_readonly@localhost'
    if '2003' in text_msg or "Can't connect" in text_msg or 'refused' in text_msg.casefold():
        return 'Could not reach MySQL on localhost:3306'
    if '1142' in text_msg or 'command denied' in text_msg.casefold():
        return 'Permission denied on requested database view'
    if 'Timeout' in type(exc).__name__ or 'timed out' in text_msg.casefold():
        return 'Read-only query timed out'
    return type(exc).__name__


def readonly_status() -> dict[str, Any]:
    """Perform a live lazy availability check for museum_readonly."""
    user, password = config.resolve_readonly_credentials()
    if not password or password.startswith('replace-'):
        return {
            'status': 'not_configured',
            'ready': False,
            'message': 'Ask the dashboard needs one-time setup on this PC: run powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\mysql_readonly_setup.ps1',
        }
    try:
        with ro_connection() as conn:
            conn.execute(select(v_dashboard_artifacts.c.id).limit(1)).fetchall()
        return {
            'status': 'ready',
            'ready': True,
            'message': f'Connected as {user} (read-only analytics views).',
        }
    except Exception as exc:
        return {
            'status': 'connection_failed',
            'ready': False,
            'message': f'Read-only dashboard account ({user}) could not connect: {sanitize_db_error(exc)}. Run powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\mysql_readonly_setup.ps1 to repair.',
        }
