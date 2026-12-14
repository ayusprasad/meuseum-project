"""Manager-only analytics and constrained SQLAlchemy Core dashboard questions."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import threading
import time
import uuid
from collections import Counter, defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, delete, desc, func, insert, literal_column, or_, select, text, update
from sqlalchemy.dialects import mysql as mysql_dialect

from . import access, config
from .db import mysql as mysql_db
from .dashboard_semantics import (
    SEMANTIC_CATALOG, build_vocabularies, classify_artifact_question,
    extract_year, load_artifact_facts,
)
from .qa_logging import redact_text

router = APIRouter(prefix='/api/manager')
_ASK_LOCK = threading.Lock()
_ASK_TIMES: dict[int, deque[float]] = defaultdict(deque)
_ASK_LOG_LOCK = threading.Lock()
_PRIVATE_MANAGER_REQUEST = re.compile(
    r'\b(?:emails?|phone\s+numbers?|mobile\s+numbers?|ip\s+addresses?|personal\s+contact|visitor\s+identit(?:y|ies)|'
    r'visitor\s+names?|device\s+identifiers?)\b', re.I,
)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _record_dashboard_ask(actor: dict, request_id: str, question: str, status: str,
                          intent: str | None, details: dict | None = None) -> None:
    """Persist a redacted manager question; use a rotated local fallback during MySQL outages."""
    event = {
        'id': uuid.uuid4().hex,
        'created_at': _now(),
        'user_id': actor.get('id'),
        'role': actor.get('role'),
        'request_id': request_id,
        'question_redacted': redact_text(question)[:1000],
        'status': status[:32],
        'intent': (intent or '')[:80] or None,
        'details_json': json.dumps(details or {}, separators=(',', ':'))[:4000],
    }
    try:
        with mysql_db.rw_connection() as conn:
            conn.execute(mysql_db.dashboard_ask_log.insert().values(**event))
        return
    except Exception:
        pass
    fallback = config.ROOT / 'logs' / 'dashboard_ask_log.jsonl'
    fallback.parent.mkdir(parents=True, exist_ok=True)
    event['created_at'] = event['created_at'].isoformat()
    encoded = json.dumps(event, ensure_ascii=False, separators=(',', ':')) + '\n'
    with _ASK_LOG_LOCK:
        if fallback.exists() and fallback.stat().st_size + len(encoded.encode('utf-8')) > 1_000_000:
            rotated = fallback.with_suffix('.jsonl.1')
            try:
                rotated.unlink(missing_ok=True)
                fallback.replace(rotated)
            except OSError:
                pass
        with fallback.open('a', encoding='utf-8') as handle:
            handle.write(encoded)


def _safe_dashboard_audit(action: str, target: str | None, status: str,
                          actor: dict, details: dict) -> None:
    try:
        access.audit(action, target, status, actor, details)
    except Exception:
        # The dashboard's dedicated redacted log has its own local fallback.
        return


def _dashboard_rate_limited(actor: dict) -> bool:
    try:
        key = int(actor.get('id') or 0)
    except (TypeError, ValueError):
        key = 0
    now = time.monotonic()
    cutoff = now - 60.0
    with _ASK_LOCK:
        events = _ASK_TIMES[key]
        while events and events[0] <= cutoff:
            events.popleft()
        if len(events) >= config.DASHBOARD_ASK_PER_MINUTE:
            return True
        events.append(now)
        return False


def sync_catalog(records, prune_uploaded: bool = False):
    if not config.MYSQL_ENABLED:
        return
    tbl = mysql_db.artifact_catalog
    now = _now()
    with mysql_db.rw_connection() as conn:
        for record in records.values():
            details = json.loads(record['details'])
            obj_type = str(details.get('Object type') or '')[:160] or None
            existing = conn.execute(select(tbl.c.id).where(tbl.c.id == record['id'])).first()
            if existing:
                conn.execute(
                    update(tbl)
                    .where(tbl.c.id == record['id'])
                    .values(
                        title=record['title'][:255],
                        source=record.get('source', 'original'),
                        object_type=obj_type,
                        updated_at=now,
                    )
                )
            else:
                conn.execute(
                    insert(tbl).values(
                        id=record['id'],
                        title=record['title'][:255],
                        source=record.get('source', 'original'),
                        object_type=obj_type,
                        updated_at=now,
                    )
                )
        if prune_uploaded:
            visible_upl = {ident for ident in records if str(ident).startswith('UPL-')}
            existing_upl = [
                r[0] for r in conn.execute(select(tbl.c.id).where(tbl.c.id.like('UPL-%'))).all()
            ]
            stale = [ident for ident in existing_upl if ident not in visible_upl]
            if stale:
                conn.execute(delete(tbl).where(tbl.c.id.in_(stale)))


def remove_catalog(ident: str):
    if not config.MYSQL_ENABLED:
        return
    tbl = mysql_db.artifact_catalog
    with mysql_db.rw_connection() as conn:
        conn.execute(delete(tbl).where(tbl.c.id == ident))


def date_window(period='7d', from_date=None, to_date=None):
    today = datetime.now(timezone.utc).date()
    if period == 'today':
        start, end = today, today + timedelta(days=1)
    elif period == '7d':
        start, end = today - timedelta(days=6), today + timedelta(days=1)
    elif period == '30d':
        start, end = today - timedelta(days=29), today + timedelta(days=1)
    elif period == 'custom':
        try:
            start, end = date.fromisoformat(from_date or ''), date.fromisoformat(to_date or '') + timedelta(days=1)
        except ValueError:
            raise HTTPException(422, 'Choose valid start and end dates')
        if end <= start or (end - start).days > 366:
            raise HTTPException(422, 'Choose a range of 1 to 365 days')
    else:
        raise HTTPException(422, 'Choose today, 7 days, 30 days or a custom range')
    return datetime.combine(start, datetime.min.time()), datetime.combine(end, datetime.min.time())


def _norm(question):
    return ' '.join(re.findall(r'\w+', question.casefold(), re.UNICODE))


def _group_questions(records):
    groups = []
    for row in records:
        key = _norm(row['question'])
        if not key:
            continue
        group = next((g for g in groups if g['artifact_id'] == row['artifact_id'] and
                      (g['normalized'] == key or SequenceMatcher(None, g['normalized'], key).ratio() >= .9)), None)
        if group:
            group['count'] += 1
        else:
            groups.append({'question': row['question'], 'normalized': key,
                           'artifact_id': row['artifact_id'], 'count': 1})
    return sorted(groups, key=lambda g: (-g['count'], g['question']))[:30]


def _percentile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    return round(values[max(0, int(len(values) * fraction + .999999) - 1)], 2)


def _publication_states():
    from .db.sqlite_util import connect_db
    db_path = config.DATA / 'museum.db'
    if not db_path.is_file():
        return {}
    with connect_db(db_path, readonly=True) as db:
        rows_list = db.execute("SELECT id, publication, deleted_at FROM artifacts WHERE source='uploaded'").fetchall()
    return {ident: ('deleted' if deleted_at else publication) for ident, publication, deleted_at in rows_list}


def _today_counters(conn) -> dict[str, int]:
    today = datetime.now(timezone.utc).date()
    start = datetime.combine(today, datetime.min.time())
    end = datetime.combine(today + timedelta(days=1), datetime.min.time())
    se = mysql_db.scan_events
    q = mysql_db.qa_log
    scan_row = conn.execute(
        select(
            func.count(func.distinct(se.c.session_hash)).label('visitors'),
            func.count(se.c.id).label('scans'),
        ).where(se.c.created_at >= start, se.c.created_at < end)
    ).mappings().first()
    qa_count = conn.execute(
        select(func.count(q.c.id)).where(q.c.created_at >= start, q.c.created_at < end)
    ).scalar() or 0
    return {
        'visitors': int(scan_row['visitors'] or 0) if scan_row else 0,
        'scans': int(scan_row['scans'] or 0) if scan_row else 0,
        'questions': int(qa_count),
    }


def _summary(start, end):
    se = mysql_db.scan_events
    ac = mysql_db.artifact_catalog
    q = mysql_db.qa_log
    fb = mysql_db.feedback
    ul = mysql_db.upload_log
    u = mysql_db.users
    pr = mysql_db.problem_reports

    with mysql_db.rw_connection() as conn:
        visitors = [
            dict(r) for r in conn.execute(
                select(
                    func.date(se.c.created_at).label('day'),
                    func.count(func.distinct(se.c.session_hash)).label('visitors'),
                    func.count(se.c.id).label('scans'),
                )
                .where(se.c.created_at >= start, se.c.created_at < end)
                .group_by(func.date(se.c.created_at))
                .order_by(func.date(se.c.created_at))
            ).mappings().all()
        ]
        scan_feed = [
            dict(r) for r in conn.execute(
                select(
                    se.c.id, se.c.artifact_id, ac.c.title.label('artifact_name'),
                    se.c.created_at, se.c.source,
                )
                .select_from(se.outerjoin(ac, ac.c.id == se.c.artifact_id))
                .where(se.c.created_at >= start, se.c.created_at < end)
                .order_by(desc(se.c.created_at), desc(se.c.id))
                .limit(30)
            ).mappings().all()
        ]
        scan_counts = {
            r['artifact_id']: dict(r)
            for r in conn.execute(
                select(
                    se.c.artifact_id,
                    func.count(se.c.id).label('scans'),
                    func.max(se.c.created_at).label('last_scanned'),
                )
                .where(se.c.created_at >= start, se.c.created_at < end)
                .group_by(se.c.artifact_id)
            ).mappings().all()
        }
        artifacts = [
            dict(r) for r in conn.execute(
                select(ac.c.id, ac.c.title, ac.c.source, ac.c.object_type).order_by(ac.c.id)
            ).mappings().all()
        ]
        questions = [
            dict(r) for r in conn.execute(
                select(
                    q.c.id, q.c.created_at, q.c.artifact_id,
                    ac.c.title.label('artifact_name'),
                    q.c.question, q.c.answer, q.c.answer_status, q.c.crag_band, q.c.roamed,
                    q.c.faithfulness, q.c.est_accuracy, q.c.hallucination_flag,
                    q.c.total_ms, q.c.cache_hit, q.c.input_mode, q.c.reviewed_at,
                    func.coalesce(func.sum(case((fb.c.rating == -1, 1), else_=0)), 0).label('thumbs_down'),
                    func.coalesce(func.sum(case((fb.c.rating == 1, 1), else_=0)), 0).label('thumbs_up'),
                )
                .select_from(q.outerjoin(fb, fb.c.qa_id == q.c.id).outerjoin(ac, ac.c.id == q.c.artifact_id))
                .where(q.c.created_at >= start, q.c.created_at < end)
                .group_by(q.c.id, ac.c.title)
                .order_by(desc(q.c.created_at), desc(q.c.id))
                .limit(5000)
            ).mappings().all()
        ]
        uploads = [
            dict(r) for r in conn.execute(
                select(
                    ul.c.id, ul.c.created_at, ul.c.filename, ul.c.artifact_id, ul.c.status,
                    ul.c.reason, ul.c.user_id, u.c.display_name.label('uploader'),
                )
                .select_from(ul.outerjoin(u, u.c.id == ul.c.user_id))
                .where(ul.c.created_at >= start, ul.c.created_at < end)
                .order_by(desc(ul.c.created_at))
                .limit(200)
            ).mappings().all()
        ]
        upload_outcomes = [
            dict(r) for r in conn.execute(
                select(
                    ul.c.status,
                    func.coalesce(ul.c.reason, '').label('reason'),
                    func.count(ul.c.id).label('count'),
                )
                .where(ul.c.created_at >= start, ul.c.created_at < end)
                .group_by(ul.c.status, func.coalesce(ul.c.reason, ''))
            ).mappings().all()
        ]
        report_count = int(conn.execute(
            select(func.count(pr.c.id)).where(pr.c.created_at >= start, pr.c.created_at < end)
        ).scalar() or 0)
        today_counters = _today_counters(conn)

    pub_states = _publication_states()
    for item in uploads:
        ident = item.get('artifact_id')
        item['publication_state'] = pub_states.get(ident) if ident and ident.startswith('UPL-') else None

    failures = [
        item for item in questions
        if item['answer_status'] != 'answered'
        or (item['faithfulness'] is not None and item['faithfulness'] < 72)
        or item['thumbs_down']
    ]
    bands, per_artifact = defaultdict(int), defaultdict(int)
    for item in questions:
        bands[item['crag_band'] or 'unknown'] += 1
        per_artifact[item['artifact_id']] += 1
    n = len(questions)
    roamed_count = sum(bool(item['roamed']) for item in questions)
    cache_hits_count = sum(bool(item['cache_hit']) for item in questions)
    thumbs_up_count = sum(int(item.get('thumbs_up') or 0) for item in questions)
    thumbs_down_count = sum(int(item.get('thumbs_down') or 0) for item in questions)
    thumbs_total = thumbs_up_count + thumbs_down_count
    values = lambda key: [float(item[key]) for item in questions if item[key] is not None]
    unattended = []
    for a in artifacts:
        scan = scan_counts.get(a['id'], {})
        count = scan.get('scans', 0)
        if count < 2 and per_artifact.get(a['id'], 0) < 2:
            unattended.append({**a, 'scans': count, 'questions': per_artifact.get(a['id'], 0),
                               'last_scanned': scan.get('last_scanned'), 'needs_attention': True})
    unattended.sort(key=lambda a: (a['scans'] + a['questions'], a['last_scanned'] or datetime.min, a['id']))
    recent_questions = [
        {
            'id': item['id'],
            'created_at': item['created_at'],
            'artifact_id': item['artifact_id'],
            'artifact_name': item.get('artifact_name') or item['artifact_id'],
            'question': item['question'],
            'answer': item['answer'],
            'answer_status': item['answer_status'],
            'crag_band': item['crag_band'],
            'roamed': bool(item['roamed']),
        }
        for item in questions[:30]
    ]
    return {
        'public_base_url': config.UPLOAD_QR_BASE_URL,
        'date_range': {'from': start.date().isoformat(), 'to': (end - timedelta(days=1)).date().isoformat()},
        'today_counters': today_counters,
        'visitors_per_day': visitors,
        'scan_count': sum(v['scans'] for v in visitors),
        'scan_feed': scan_feed,
        'recent_questions': recent_questions,
        'top_questions': _group_questions(questions),
        'questions_per_artifact': sorted(
            ({'artifact_id': k, 'count': v} for k, v in per_artifact.items()),
            key=lambda x: -x['count'],
        )[:30],
        'failed_questions': failures[:100],
        'unattended_artifacts': unattended[:50],
        'new_documents': uploads,
        'upload_outcomes': upload_outcomes,
        'problem_reports': report_count,
        'chatbot': {
            'total': n,
            'answered': sum(item['answer_status'] == 'answered' for item in questions),
            'refused': sum(item['answer_status'] == 'refused' for item in questions),
            'errors': sum(item['answer_status'] == 'error' for item in questions),
            'roamed': roamed_count,
            'roamed_rate': round(100 * roamed_count / n, 1) if n else None,
            'bands': dict(bands),
            'avg_faithfulness': round(sum(values('faithfulness')) / len(values('faithfulness')), 1) if values('faithfulness') else None,
            'avg_est_accuracy': round(sum(values('est_accuracy')) / len(values('est_accuracy')), 1) if values('est_accuracy') else None,
            'hallucination_flags': sum((item['hallucination_flag'] or '').casefold() not in ('passed', 'not flagged', 'n/a', '') for item in questions),
            'latency_p50_ms': _percentile(values('total_ms'), .5),
            'latency_p95_ms': _percentile(values('total_ms'), .95),
            'cache_hits': cache_hits_count,
            'cache_hit_rate': round(100 * cache_hits_count / n, 1) if n else None,
            'voice': sum(item['input_mode'] == 'voice' for item in questions),
            'text': sum(item['input_mode'] == 'text' for item in questions),
            'thumbs_up': thumbs_up_count,
            'thumbs_down': thumbs_down_count,
            'thumbs_ratio': round(100 * thumbs_up_count / thumbs_total, 1) if thumbs_total else None,
        },
    }


@router.get('/dashboard')
async def dashboard(request: Request, period: str = '7d', from_date: str | None = Query(None, alias='from'),
                    to_date: str | None = Query(None, alias='to')):
    access.require(request, 'MANAGER')
    start, end = date_window(period, from_date, to_date)
    return await asyncio.to_thread(_summary, start, end)


@router.get('/scans/stream')
async def scan_stream(request: Request):
    access.require(request, 'MANAGER')
    se, ac, q = mysql_db.scan_events, mysql_db.artifact_catalog, mysql_db.qa_log

    async def events():
        # Flush response headers immediately so the browser can mark the feed live
        # even when no scan or question has arrived yet.
        yield 'retry: 2000\n\n: connected\n\n'
        since = _now() - timedelta(seconds=2)
        last_scan_ts, last_scan_id = since, ''
        last_qa_ts, last_qa_id = since, ''
        last_doc_ts, last_doc_id = since, ''
        al = mysql_db.audit_log
        heartbeat_at = asyncio.get_running_loop().time()
        failed_polls = 0
        while not await request.is_disconnected():
            def read_updates():
                with mysql_db.rw_connection() as conn:
                    scans = [
                        dict(r) for r in conn.execute(
                            select(se.c.id, se.c.artifact_id, ac.c.title.label('artifact_name'), se.c.created_at, se.c.source)
                            .select_from(se.outerjoin(ac, ac.c.id == se.c.artifact_id))
                            .where(or_(se.c.created_at > last_scan_ts, and_(se.c.created_at == last_scan_ts, se.c.id > last_scan_id)))
                            .order_by(se.c.created_at, se.c.id)
                            .limit(30)
                        ).mappings().all()
                    ]
                    qas = [
                        dict(r) for r in conn.execute(
                            select(
                                q.c.id, q.c.artifact_id, ac.c.title.label('artifact_name'),
                                q.c.created_at, q.c.question, q.c.answer, q.c.answer_status, q.c.crag_band, q.c.roamed,
                            )
                            .select_from(q.outerjoin(ac, ac.c.id == q.c.artifact_id))
                            .where(or_(q.c.created_at > last_qa_ts, and_(q.c.created_at == last_qa_ts, q.c.id > last_qa_id)))
                            .order_by(q.c.created_at, q.c.id)
                            .limit(30)
                        ).mappings().all()
                    ]
                    docs = [
                        dict(r) for r in conn.execute(
                            select(al.c.id, al.c.created_at, al.c.action, al.c.target)
                            .where(
                                al.c.action.in_(('upload', 'upload_approve', 'upload_unpublish', 'upload_delete', 'upload_restore')),
                                or_(al.c.created_at > last_doc_ts, and_(al.c.created_at == last_doc_ts, al.c.id > last_doc_id)),
                            )
                            .order_by(al.c.created_at, al.c.id)
                            .limit(20)
                        ).mappings().all()
                    ]
                    counters = _today_counters(conn) if (scans or qas) else None
                    return scans, qas, docs, counters

            try:
                scans, qas, docs, counters = await asyncio.to_thread(read_updates)
                if failed_polls:
                    failed_polls = 0
                    yield 'event: status\ndata: {"connected":true}\n\n'
                for item in scans:
                    last_scan_ts, last_scan_id = item['created_at'], item['id']
                    item['today_counters'] = counters
                    yield 'event: scan\ndata: ' + json.dumps(item, default=str) + '\n\n'
                for item in qas:
                    last_qa_ts, last_qa_id = item['created_at'], item['id']
                    item['today_counters'] = counters
                    yield 'event: qa\ndata: ' + json.dumps(item, default=str) + '\n\n'
                for item in docs:
                    last_doc_ts, last_doc_id = item['created_at'], item['id']
                    yield 'event: documents\ndata: ' + json.dumps(item, default=str) + '\n\n'
                now_loop = asyncio.get_running_loop().time()
                if now_loop - heartbeat_at >= 15:
                    heartbeat_at = now_loop
                    yield ': keepalive\n\n'
            except Exception:
                failed_polls += 1
                if failed_polls == 1:
                    yield 'event: status\ndata: {"connected":false}\n\n'
            # A dashboard tab keeps one connection open. Poll at a measured cadence
            # and back off while MySQL is unavailable instead of hammering the pool.
            await asyncio.sleep(min(8, 2 * (2 ** min(failed_polls - 1, 2))) if failed_polls else 2)

    return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@router.get('/export')
async def export_csv(request: Request, section: str = 'visitors_per_day', period: str = '7d',
                     from_date: str | None = Query(None, alias='from'), to_date: str | None = Query(None, alias='to')):
    actor = access.require(request, 'MANAGER')
    if section not in ('visitors_per_day', 'scan_feed', 'recent_questions', 'top_questions', 'failed_questions', 'unattended_artifacts', 'new_documents', 'upload_outcomes'):
        raise HTTPException(422, 'Choose an available table')
    data = await dashboard(request, period, from_date, to_date)
    content = io.StringIO()
    items = data[section]
    if items:
        writer = csv.DictWriter(content, fieldnames=list(items[0]))
        writer.writeheader()
        writer.writerows({k: ('\'' + str(v) if isinstance(v, str) and v[:1] in '=+-@' else v)
                          for k, v in item.items()} for item in items)
    access.audit('dashboard_export', section, principal=actor)
    return Response(content.getvalue(), media_type='text/csv', headers={'Content-Disposition': f'attachment; filename="museum-{section}.csv"'})


@router.post('/failed/{qa_id}/review')
async def review_failed(qa_id: str, request: Request):
    actor = access.require(request, 'MANAGER')
    if not re.fullmatch(r'[0-9a-f]{32}', qa_id):
        raise HTTPException(422, 'Invalid question')
    q = mysql_db.qa_log
    with mysql_db.rw_connection() as conn:
        res = conn.execute(update(q).where(q.c.id == qa_id).values(reviewed_at=_now(), reviewed_by=actor['id']))
        if not res.rowcount:
            raise HTTPException(404, 'Question not found')
    access.audit('question_review', qa_id, principal=actor)
    return {'ok': True}


class TaskInput(BaseModel):
    qa_id: str | None = None
    artifact_id: str | None = None
    note: str = Field(min_length=1, max_length=1000)


@router.post('/tasks')
async def create_task(body: TaskInput, request: Request):
    actor = access.require(request, 'MANAGER')
    ident = uuid.uuid4().hex
    with mysql_db.rw_connection() as conn:
        conn.execute(
            insert(mysql_db.curator_tasks).values(
                id=ident,
                qa_id=body.qa_id,
                artifact_id=body.artifact_id,
                note=redact_text(body.note),
                created_at=_now(),
                created_by=actor['id'],
                status='open',
            )
        )
    access.audit('curator_task_create', ident, principal=actor)
    return {'id': ident}


@router.get('/tasks')
async def list_tasks(request: Request):
    access.require(request, 'MANAGER')
    ct = mysql_db.curator_tasks
    with mysql_db.rw_connection() as conn:
        items = [
            dict(r) for r in conn.execute(
                select(ct.c.id, ct.c.qa_id, ct.c.artifact_id, ct.c.note, ct.c.created_at, ct.c.status)
                .order_by(desc(ct.c.created_at))
                .limit(100)
            ).mappings().all()
        ]
    return {'items': items}


# ---------------------------------------------------------------------------
# Ask the dashboard: validated SQLAlchemy Core queries on allowlisted views
# ---------------------------------------------------------------------------

ALLOWED_VIEWS = frozenset(mysql_db.ANALYTICS_VIEWS.keys())

_FORBIDDEN_SQL = re.compile(
    r';|--|/\*|\*/|#|\b(?:DROP|UPDATE|DELETE|INSERT|ALTER|CREATE|TRUNCATE|REPLACE|GRANT|REVOKE|EXEC|CALL|INTO|UNION|SLEEP|BENCHMARK|LOAD_FILE)\b',
    re.I,
)
_WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
_OBJECT_TYPES = ('painting', 'sculpture', 'ceramic', 'vessel', 'textile', 'bronze', 'portrait', 'manuscript')

EXAMPLE_QUESTIONS = [
    'How many scans today?',
    'What is the least visited artifact?',
    'What were the most asked questions?',
    'How many failed questions or thumbs-down in the last 7 days?',
    'What is the answered vs refused rate and average latency?',
]


def validate_query(sql: str) -> str:
    """Enforce single-statement SELECT over allowlisted analytics views with bounded LIMIT."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError('Empty dashboard query')
    if _FORBIDDEN_SQL.search(sql):
        raise ValueError('Forbidden SQL keyword, comment, or stacked statement')
    if not re.match(r'^\s*SELECT\s+', sql, re.I):
        raise ValueError('Only SELECT queries are allowed')
    limit_match = re.search(r'\bLIMIT\s+(\d+)(?:\s+OFFSET\s+(?:\?|\d+))?\s*$', sql, re.I)
    if not limit_match or not 1 <= int(limit_match.group(1)) <= 100:
        raise ValueError('Dashboard query must include a bounded LIMIT (1-100)')
    tables = re.findall(r'\b(?:FROM|JOIN)\s+`?([a-zA-Z_][a-zA-Z0-9_]*)`?', sql, re.I)
    if not tables or any(table.lower() not in ALLOWED_VIEWS for table in tables):
        raise ValueError('Dashboard query references a non-allowlisted table or view')
    return sql


def _compile_stmt(stmt, engine=None) -> tuple[str, list[Any]]:
    dialect = engine.dialect if engine is not None else mysql_dialect.dialect()
    compiled = stmt.compile(dialect=dialect)
    params_obj = compiled.params or {}
    position = getattr(compiled, 'positiontup', None)
    if position:
        param_values = [params_obj[k] for k in position]
    else:
        param_values = list(params_obj.values())
    return str(compiled), param_values


def _extract_top_n(q: str, default: int = 10) -> int:
    m = re.search(r'\b(?:top|first|bottom|last)\s+(\d{1,2})\b', q)
    if m:
        return max(1, min(100, int(m.group(1))))
    return max(1, min(100, default))


def _extract_date_range(q: str, default_days: int | None = None) -> tuple[date | None, date | None, dict[str, str]]:
    today = datetime.now(timezone.utc).date()
    dates = re.findall(r'\b(\d{4}-\d{2}-\d{2})\b', q)
    if len(dates) >= 2:
        try:
            d1, d2 = date.fromisoformat(dates[0]), date.fromisoformat(dates[1])
            if d2 < d1:
                d1, d2 = d2, d1
            end = d2 + timedelta(days=1)
            return d1, end, {'from': str(d1), 'to': str(d2)}
        except ValueError:
            pass
    if len(dates) == 1:
        try:
            d1 = date.fromisoformat(dates[0])
            return d1, d1 + timedelta(days=1), {'from': str(d1), 'to': str(d1)}
        except ValueError:
            pass
    for idx, day_name in enumerate(_WEEKDAYS):
        if f'last {day_name}' in q:
            days = (today.weekday() - idx) % 7 or 7
            day = today - timedelta(days=days)
            return day, day + timedelta(days=1), {'from': str(day), 'to': str(day)}
    if 'yesterday' in q:
        day = today - timedelta(days=1)
        return day, day + timedelta(days=1), {'from': str(day), 'to': str(day)}
    if 'today' in q:
        return today, today + timedelta(days=1), {'from': str(today), 'to': str(today)}
    m_days = re.search(r'\b(?:last|past)\s+(\d{1,3})\s+days?\b', q)
    if m_days:
        span = max(1, min(365, int(m_days.group(1))))
        start = today - timedelta(days=span - 1)
        return start, today + timedelta(days=1), {'from': str(start), 'to': str(today)}
    if '7 day' in q or 'last week' in q or 'past week' in q or 'this week' in q:
        start = today - timedelta(days=6)
        return start, today + timedelta(days=1), {'from': str(start), 'to': str(today)}
    if '30 day' in q or 'past month' in q:
        start = today - timedelta(days=29)
        return start, today + timedelta(days=1), {'from': str(start), 'to': str(today)}
    if 'this month' in q:
        start = today.replace(day=1)
        return start, today + timedelta(days=1), {'from': str(start), 'to': str(today)}
    if 'last month' in q:
        first_this = today.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        first_prev = last_prev.replace(day=1)
        return first_prev, first_this, {'from': str(first_prev), 'to': str(last_prev)}
    if 'all time' in q or 'overall' in q or 'ever' in q:
        return None, None, {'from': 'all-time', 'to': str(today)}
    if default_days is not None:
        start = today - timedelta(days=default_days - 1)
        return start, today + timedelta(days=1), {'from': str(start), 'to': str(today)}
    return None, None, {'from': 'all-time', 'to': str(today)}


def _match_artifact(question: str, catalog: list[dict]) -> dict | None:
    if not catalog:
        return None
    q = question.casefold()
    id_hit = re.search(r'\b((?:CMA|WAM|UPL)-\d+)\b', question, re.I)
    if id_hit:
        target = id_hit.group(1).upper()
        for a in catalog:
            if a['id'].upper() == target:
                return a
    title_hits = [a for a in catalog if a.get('title') and len(a['title'].strip()) >= 4 and a['title'].casefold() in q]
    if title_hits:
        title_hits.sort(key=lambda a: len(a['title']), reverse=True)
        return title_hits[0]
    m = re.search(r'\b(?:about|for|on|of)\s+(?:the\s+)?([a-z0-9][a-z0-9\s\'-]{2,60})', q)
    if m:
        phrase = re.sub(r'\b(?:today|yesterday|last\s+\d+\s+days?|this\s+\w+|ever|please)\b.*$', '', m.group(1)).strip(' ?.,!')
        if len(phrase) >= 4:
            best_score, best_art = 0.0, None
            for a in catalog:
                title = (a.get('title') or '').casefold()
                if not title:
                    continue
                if phrase in title:
                    return a
                score = SequenceMatcher(None, phrase, title).ratio()
                if score > best_score:
                    best_score, best_art = score, a
            if best_score >= 0.72 and best_art is not None:
                return best_art
    return None


def _date_bounds(col, start_d: date | None, end_d: date | None):
    clauses = []
    if start_d is not None:
        clauses.append(col >= datetime.combine(start_d, datetime.min.time()))
    if end_d is not None:
        clauses.append(col < datetime.combine(end_d, datetime.min.time()))
    return clauses


def _bounded_limit(stmt, n: int):
    return stmt.limit(literal_column(str(max(1, min(100, int(n))))))


def _build_plan(intent: str, question: str, catalog: list[dict], *, date_range_override: tuple[date | None, date | None, dict[str, str]] | None = None, artifact_override: dict | None = None):
    q = question.casefold().strip()
    top_n = _extract_top_n(q, default=10)
    today = datetime.now(timezone.utc).date()

    v_art = mysql_db.v_dashboard_artifacts
    v_vis = mysql_db.v_dashboard_visitors
    v_scans = mysql_db.v_dashboard_scans
    v_q = mysql_db.v_dashboard_questions
    v_fail = mysql_db.v_dashboard_failed
    v_top = mysql_db.v_top_questions
    v_upl_out = mysql_db.v_upload_outcomes
    v_upl = mysql_db.v_dashboard_uploads
    v_rep = mysql_db.v_dashboard_reports

    if intent == 'visitors':
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        if start_d is not None and end_d == start_d + timedelta(days=1):
            stmt = _bounded_limit(select(v_vis.c.day, v_vis.c.visitors).where(v_vis.c.day == start_d.isoformat()), 1)
            return 'visitors_day', stmt, dr, {'artifact': None}
        stmt = _bounded_limit(select(
            func.count(func.distinct(v_scans.c.session_hash)).label('visitors'),
            func.count(v_scans.c.id).label('scans'),
        ).where(*_date_bounds(v_scans.c.created_at, start_d, end_d)), 1)
        return 'visitors_total', stmt, dr, {'artifact': None}

    if intent == 'scans':
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        artifact = artifact_override or _match_artifact(question, catalog)
        clauses = list(_date_bounds(v_scans.c.created_at, start_d, end_d))
        if artifact:
            clauses.append(v_scans.c.artifact_id == artifact['id'])
        if 'per day' in q or 'by day' in q or 'daily' in q:
            day_col = func.date(v_scans.c.created_at)
            stmt = _bounded_limit(
                select(
                    day_col.label('day'),
                    func.count(v_scans.c.id).label('scans'),
                    func.count(func.distinct(v_scans.c.session_hash)).label('visitors'),
                )
                .where(*clauses)
                .group_by(day_col)
                .order_by(day_col.desc()),
                min(top_n, 31),
            )
            return 'scans_by_day', stmt, dr, {'artifact': artifact}
        if 'per artifact' in q or 'by artifact' in q:
            scans_col = func.count(v_scans.c.id).label('scans')
            stmt = _bounded_limit(
                select(v_art.c.id, v_art.c.title, scans_col)
                .select_from(v_scans.join(v_art, v_art.c.id == v_scans.c.artifact_id))
                .where(*clauses)
                .group_by(v_art.c.id, v_art.c.title)
                .order_by(scans_col.desc(), v_art.c.title.asc()),
                top_n,
            )
            return 'scans_by_artifact', stmt, dr, {'artifact': artifact}
        stmt = _bounded_limit(select(
            func.count(v_scans.c.id).label('scans'),
            func.count(func.distinct(v_scans.c.session_hash)).label('visitors'),
        ).where(*clauses), 1)
        return 'scans_count', stmt, dr, {'artifact': artifact}

    if intent in ('least_scanned', 'most_scanned'):
        default_days = 30 if ('unattended' in q and 'all time' not in q and 'ever' not in q) else None
        start_d, end_d, dr = date_range_override or _extract_date_range(q, default_days=default_days)
        matched_type = next((kind for kind in _OBJECT_TYPES if kind in q), None)
        join_cond = v_scans.c.artifact_id == v_art.c.id
        bounds = _date_bounds(v_scans.c.created_at, start_d, end_d)
        if bounds:
            join_cond = and_(join_cond, *bounds)
        scans_expr = func.count(v_scans.c.id).label('scans')
        if intent == 'most_scanned':
            stmt = (
                select(v_art.c.id, v_art.c.title, v_art.c.object_type, scans_expr)
                .select_from(v_scans.join(v_art, v_art.c.id == v_scans.c.artifact_id))
                .where(*bounds)
            )
            if matched_type:
                stmt = stmt.where(func.coalesce(v_art.c.object_type, '').ilike(f'%{matched_type}%'))
            stmt = _bounded_limit(stmt.group_by(v_art.c.id, v_art.c.title, v_art.c.object_type).order_by(scans_expr.desc(), v_art.c.title.asc()), top_n)
            return 'most_scanned', stmt, dr, {'artifact': None}
        # least_scanned / never scanned / unattended
        stmt = (
            select(v_art.c.id, v_art.c.title, v_art.c.object_type, scans_expr)
            .select_from(v_art.outerjoin(v_scans, join_cond))
        )
        if matched_type:
            stmt = stmt.where(func.coalesce(v_art.c.object_type, '').ilike(f'%{matched_type}%'))
        stmt = stmt.group_by(v_art.c.id, v_art.c.title, v_art.c.object_type)
        if 'never' in q or 'zero' in q or 'unattended' in q:
            stmt = stmt.having(func.count(v_scans.c.id) == 0)
        stmt = _bounded_limit(stmt.order_by(scans_expr.asc(), v_art.c.title.asc()), max(top_n, 25))
        return 'least_scanned', stmt, dr, {'artifact': None}

    if intent == 'top_questions':
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        artifact = artifact_override or _match_artifact(question, catalog)
        clauses = list(_date_bounds(v_q.c.created_at, start_d, end_d))
        if artifact:
            clauses.append(v_q.c.artifact_id == artifact['id'])
        if not clauses and 'about' not in q:
            stmt = _bounded_limit(select(v_top.c.question, v_top.c.asked_count, v_top.c.last_asked_at).order_by(v_top.c.asked_count.desc()), top_n)
            return 'top_questions', stmt, {'from': 'all-time', 'to': str(today)}, {'artifact': None}
        asked_col = func.count(v_q.c.id).label('asked_count')
        last_col = func.max(v_q.c.created_at).label('last_asked_at')
        stmt = _bounded_limit(
            select(
                func.min(v_q.c.question).label('question'),
                v_q.c.artifact_id,
                asked_col,
                last_col,
            )
            .where(*clauses)
            .group_by(func.lower(func.trim(v_q.c.question)), v_q.c.artifact_id)
            .order_by(asked_col.desc(), last_col.desc()),
            top_n,
        )
        return 'top_questions', stmt, dr, {'artifact': artifact}

    if intent == 'question_count_artifact':
        artifact = artifact_override or _match_artifact(question, catalog)
        if not artifact:
            return None
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        question_filters = list(_date_bounds(v_q.c.created_at, start_d, end_d))
        join_condition = and_(v_q.c.artifact_id == v_art.c.id, *question_filters)
        stmt = _bounded_limit(
            select(v_art.c.id.label('artifact_id'), v_art.c.title.label('title'),
                   func.count(v_q.c.id).label('question_count'))
            .select_from(v_art.outerjoin(v_q, join_condition))
            .where(v_art.c.id == artifact['id'])
            .group_by(v_art.c.id, v_art.c.title),
            1,
        )
        return 'question_count_artifact', stmt, dr, {'artifact': artifact}

    if intent == 'questions_about':
        artifact = artifact_override or _match_artifact(question, catalog)
        if not artifact:
            return None
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        clauses = [v_q.c.artifact_id == artifact['id'], *_date_bounds(v_q.c.created_at, start_d, end_d)]
        stmt = _bounded_limit(
            select(v_q.c.created_at, v_q.c.artifact_id, v_q.c.question, v_q.c.answer_status)
            .where(*clauses)
            .order_by(v_q.c.created_at.desc()),
            30,
        )
        return 'questions_about', stmt, dr, {'artifact': artifact}

    if intent == 'failed_questions':
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        clauses = list(_date_bounds(v_fail.c.created_at, start_d, end_d))
        stmt = _bounded_limit(
            select(
                v_fail.c.created_at, v_fail.c.artifact_id, v_fail.c.question,
                v_fail.c.answer_status, v_fail.c.faithfulness, v_fail.c.crag_band, v_fail.c.thumbs_down,
            )
            .where(*clauses)
            .order_by(v_fail.c.created_at.desc()),
            50,
        )
        return 'failed_questions', stmt, dr, {'artifact': None}

    if intent == 'chatbot_metrics':
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        clauses = list(_date_bounds(v_q.c.created_at, start_d, end_d))
        stmt = _bounded_limit(select(
            func.count(v_q.c.id).label('total_questions'),
            func.coalesce(func.sum(case((v_q.c.answer_status == 'answered', 1), else_=0)), 0).label('answered'),
            func.coalesce(func.sum(case((v_q.c.answer_status == 'refused', 1), else_=0)), 0).label('refused'),
            func.coalesce(func.sum(case((v_q.c.answer_status == 'error', 1), else_=0)), 0).label('errors'),
            func.round(func.avg(v_q.c.faithfulness), 1).label('avg_faithfulness'),
            func.round(func.avg(v_q.c.total_ms), 1).label('avg_latency_ms'),
            func.coalesce(func.sum(case((v_q.c.cache_hit == True, 1), else_=0)), 0).label('cache_hits'),
            func.coalesce(func.sum(case((v_q.c.roamed == True, 1), else_=0)), 0).label('roamed_questions'),
            func.coalesce(func.sum(v_q.c.thumbs_up), 0).label('thumbs_up'),
            func.coalesce(func.sum(v_q.c.thumbs_down), 0).label('thumbs_down'),
        ).where(*clauses), 1)
        return 'chatbot_metrics', stmt, dr, {'artifact': None}

    if intent == 'uploads':
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        by_who = any(tok in q for tok in ('who', 'curator', 'uploader', 'added by', 'by ')) or start_d is not None
        if by_who:
            clauses = list(_date_bounds(v_upl.c.created_at, start_d, end_d))
            stmt = _bounded_limit(
                select(
                    v_upl.c.created_at, v_upl.c.filename, v_upl.c.artifact_id, v_upl.c.status,
                    v_upl.c.reason, func.coalesce(v_upl.c.uploader_name, v_upl.c.uploader_username, 'Staff').label('uploader'),
                )
                .where(*clauses)
                .order_by(v_upl.c.created_at.desc()),
                30,
            )
            return 'uploads_detail', stmt, dr, {'artifact': None}
        stmt = _bounded_limit(
            select(
                v_upl_out.c.status, v_upl_out.c.file_count,
                func.round(v_upl_out.c.avg_duration_ms, 1).label('avg_duration_ms'),
            )
            .order_by(v_upl_out.c.file_count.desc()),
            20,
        )
        return 'upload_outcomes', stmt, {'from': 'all-time', 'to': str(today)}, {'artifact': None}

    if intent == 'reports':
        start_d, end_d, dr = date_range_override or _extract_date_range(q)
        clauses = list(_date_bounds(v_rep.c.created_at, start_d, end_d))
        cnt_col = func.count(v_rep.c.id).label('report_count')
        stmt = _bounded_limit(
            select(v_rep.c.status, cnt_col)
            .where(*clauses)
            .group_by(v_rep.c.status)
            .order_by(cnt_col.desc()),
            10,
        )
        return 'problem_reports', stmt, dr, {'artifact': None}

    return None


def _ask_plan(question: str, catalog: list[dict]):
    if _FORBIDDEN_SQL.search(question):
        return None
    q = question.casefold().strip()

    has_visitor_kw = any(k in q for k in ('visitor', 'visitors', 'unique user', 'unique visitor', 'people visited'))
    # Keep the metric vocabulary separate from artifact/entity words. Treating
    # "artifact" as a scan signal made any "which artifact ..." question fall
    # through to the aggregate scan-count template.
    has_scan_kw = any(k in q for k in ('scan', 'scans', 'scanned', 'visit', 'visited', 'visits', 'open', 'opened', 'opens', 'view', 'viewed', 'views', 'looked at'))
    has_least_kw = any(k in q for k in ('least', 'lowest', 'fewest', 'minimum', 'never', 'zero', 'unattended', 'rarely', 'not visited', 'not scanned', 'nobody', 'no one', "didn't get scanned"))
    has_most_kw = any(k in q for k in ('most ', 'top ', 'popular', 'highest', 'frequent', 'busiest'))
    has_question_kw = any(k in q for k in ('question', 'questions', 'asked', 'ask'))
    has_failed_kw = any(k in q for k in ('failed', 'unanswered', 'refused', 'low faithfulness', 'thumbs down', 'thumbs-down', 'downvoted', 'downvote', "couldn't answer", 'could not answer'))
    has_metric_kw = any(k in q for k in ('rate', 'faithfulness', 'accuracy', 'latency', 'response time', 'how fast', 'speed', 'slow', 'cache hit', 'cache rate', 'cached', 'thumbs', 'feedback', 'rating', 'roaming', 'roamed', 'average', 'avg', 'answered vs', 'ratio'))
    has_upload_kw = any(k in q for k in ('upload', 'uploads', 'uploaded', 'pdf', 'duplicate', 'rejected'))
    has_report_kw = any(k in q for k in ('problem report', 'reports', 'issue report', 'bug report', 'inbox'))
    has_count_kw = any(k in q for k in ('how many', 'count', 'number of', 'total', 'show ', 'list ', 'what are', 'what were', 'what is', 'which '))

    if has_metric_kw and not (has_least_kw or (has_most_kw and has_scan_kw) or 'failed question' in q or 'unanswered question' in q):
        return _build_plan('chatbot_metrics', question, catalog)

    if has_failed_kw and (has_question_kw or 'thumbs' in q or 'refused' in q or 'failed' in q):
        return _build_plan('failed_questions', question, catalog)

    if has_upload_kw and not has_report_kw:
        return _build_plan('uploads', question, catalog)

    if has_report_kw:
        return _build_plan('reports', question, catalog)

    if has_visitor_kw and has_count_kw and not ('least' in q or 'most visited' in q or 'least visited' in q):
        return _build_plan('visitors', question, catalog)

    if (has_least_kw or has_most_kw) and (has_scan_kw or 'popular' in q) and not has_question_kw:
        return _build_plan('least_scanned' if has_least_kw else 'most_scanned', question, catalog)

    if has_question_kw:
        artifact = _match_artifact(question, catalog)
        if artifact and not has_failed_kw:
            count_requested = any(k in q for k in ('how many', 'count', 'number of', 'total'))
            return _build_plan('question_count_artifact' if count_requested else 'questions_about', question, catalog, artifact_override=artifact)
        if ('what did' in q or 'questions about' in q or 'asked about' in q) and not has_most_kw:
            plan = _build_plan('questions_about', question, catalog)
            if plan:
                return plan
        if has_most_kw or 'top' in q or 'what were the' in q or 'list questions' in q or 'what questions' in q:
            return _build_plan('top_questions', question, catalog)

    if has_scan_kw and has_count_kw:
        return _build_plan('scans', question, catalog)

    if has_visitor_kw:
        return _build_plan('visitors', question, catalog)

    return None


_ALLOWED_LLM_INTENTS = frozenset({
    'visitors', 'scans', 'least_scanned', 'most_scanned', 'top_questions',
    'questions_about', 'failed_questions', 'chatbot_metrics', 'uploads', 'reports',
})


def _is_local_llm() -> bool:
    from urllib.parse import urlsplit
    return urlsplit(config.LLM_BASE_URL).hostname in {'localhost', '127.0.0.1', '::1'}


async def _llm_map_intent(question: str, catalog: list[dict]):
    """Optionally ask the local LLM to classify intent + parameters ONLY (never SQL or numbers)."""
    if _FORBIDDEN_SQL.search(question):
        return None
    from . import main
    from .rag.generate import fast_json

    client = main.state.get('client')
    if not client or not config.LLM_BASE_URL or not config.LLM_MODEL or (config.ROAMING_RAG and not _is_local_llm()):
        return None
    prompt = (
        'Classify this museum manager analytics question into ONE JSON object with keys: '
        '"intent" (one of visitors, scans, least_scanned, most_scanned, top_questions, '
        'questions_about, failed_questions, chatbot_metrics, uploads, reports, content, unknown), '
        '"days" (integer 1..365 or null), "artifact" (short artifact name/ID or null). Never output numbers as facts.\n'
        f'Question: {question}'
    )
    try:
        parsed = await asyncio.wait_for(fast_json(client, prompt, max_tokens=80), timeout=3.0)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    intent = str(parsed.get('intent') or '').strip()
    if intent not in _ALLOWED_LLM_INTENTS:
        return None
    days_raw = parsed.get('days')
    dr_override = None
    if isinstance(days_raw, int) and 1 <= days_raw <= 365:
        today = datetime.now(timezone.utc).date()
        start = today - timedelta(days=days_raw - 1)
        dr_override = (start, today + timedelta(days=1), {'from': str(start), 'to': str(today)})
    art_hint = str(parsed.get('artifact') or '').strip()
    artifact = _match_artifact(art_hint, catalog) if art_hint else None
    return _build_plan(intent, question, catalog, date_range_override=dr_override, artifact_override=artifact)


def _is_stat_like_question(q: str) -> bool:
    return bool(re.search(
        r'\b(?:how many|count|total|scans?|visitors?|visited|least|most asked|top questions?|'
        r'failed|refused|latency|faithfulness|cache|thumbs|upload|problem report|unattended|rate|sql|dashboard)\b',
        q,
        re.I,
    ))


def _dashboard_suggestions(question: str, limit: int = 4) -> list[str]:
    """Return the closest supported examples using only local token similarity."""
    tokens = set(_norm(question).split())
    ranked = []
    for example in EXAMPLE_QUESTIONS:
        example_tokens = set(_norm(example).split())
        overlap = len(tokens & example_tokens) / max(1, len(tokens | example_tokens))
        score = max(overlap, SequenceMatcher(None, _norm(question), _norm(example)).ratio())
        ranked.append((score, example))
    return [example for _, example in sorted(ranked, key=lambda row: (-row[0], row[1]))[:limit]]


def _artifact_usage(artifact_ids: list[str]) -> dict[str, dict]:
    """Best-effort aggregates from approved views; no visitor identifiers are returned."""
    if not artifact_ids:
        return {}
    scans, questions = mysql_db.v_dashboard_scans, mysql_db.v_dashboard_questions
    with mysql_db.ro_connection() as conn:
        scan_stmt = _bounded_limit(
            select(scans.c.artifact_id, func.count(scans.c.id).label('scans'))
            .where(scans.c.artifact_id.in_(artifact_ids))
            .group_by(scans.c.artifact_id), 100,
        )
        question_stmt = _bounded_limit(
            select(
                questions.c.artifact_id,
                func.count(questions.c.id).label('questions'),
                func.round(func.avg(questions.c.faithfulness), 1).label('avg_faithfulness'),
            )
            .where(questions.c.artifact_id.in_(artifact_ids))
            .group_by(questions.c.artifact_id), 100,
        )
        result = {ident: {'scans': 0, 'questions': 0, 'avg_faithfulness': None}
                  for ident in artifact_ids}
        for row in conn.execute(scan_stmt).mappings().all():
            result[str(row['artifact_id'])]['scans'] = int(row['scans'] or 0)
        for row in conn.execute(question_stmt).mappings().all():
            item = result.setdefault(str(row['artifact_id']), {'scans': 0, 'questions': 0, 'avg_faithfulness': None})
            item['questions'] = int(row['questions'] or 0)
            item['avg_faithfulness'] = row['avg_faithfulness']
        return result


def _answer_length_rows() -> tuple[list[dict], str, list[Any]]:
    questions = mysql_db.v_dashboard_questions
    value = func.max(questions.c.answer_chars).label('answer_chars')
    stmt = _bounded_limit(
        select(questions.c.artifact_id, value)
        .where(questions.c.answer_chars.is_not(None))
        .group_by(questions.c.artifact_id)
        .order_by(value.desc(), questions.c.artifact_id.asc()), 100,
    )
    with mysql_db.ro_connection() as conn:
        sql, params = _compile_stmt(stmt, conn.engine)
        validate_query(sql)
        rows = [dict(row) for row in conn.execute(stmt).mappings().all()]
    return rows, sql, params


def _fact_value(item: dict, metric: str) -> tuple[Any, str | None, float]:
    dims = item.get('dimensions') or {}
    weight = item.get('weight') or {}
    if metric in {'max_dimension_cm', 'height_cm', 'width_cm', 'length_cm', 'depth_cm'}:
        return dims.get(metric), 'cm', float(dims.get('parse_confidence') or 0)
    if metric == 'weight_kg':
        return weight.get('weight_kg'), 'kg', float(weight.get('parse_confidence') or 0)
    if metric == 'summary_words':
        return item.get('summary_words'), 'words', 1.0 if item.get('summary') else 0.0
    if metric == 'summary_chars':
        return item.get('summary_chars'), 'characters', 1.0 if item.get('summary') else 0.0
    if metric == 'period_year':
        year, confidence = extract_year(item.get('period'))
        return year, 'year (from record date)', confidence
    return None, None, 0.0


def _artifact_identity(item: dict) -> str:
    accession = item.get('accession_no')
    label = f"{item['artifact_id']} — {item['name']}"
    return f"{label} (accession {accession})" if accession else label


def _source_note(item: dict) -> str:
    if not item.get('source_pdf'):
        return ''
    source = str(item['source_pdf'])
    if item.get('source_page'):
        source += f", page {item['source_page']}"
    return f' Source: {source}.'


def _answer_numbers_match_rows(answer: str, rows: list[dict]) -> bool:
    allowed: set[str] = set()
    for row in rows:
        for value in row.values():
            if value is not None:
                for number in re.findall(r'(?<![A-Za-z])\d+(?:\.\d+)?', str(value)):
                    allowed.add(number)
                    try:
                        allowed.add(format(float(number), 'g'))
                    except ValueError:
                        pass
    return all(number in allowed for number in re.findall(r'(?<![A-Za-z])\d+(?:\.\d+)?', answer))


def _public_artifact_fact(item: dict, value: Any, unit: str | None, confidence: float,
                          usage: dict | None = None) -> dict:
    dims = item.get('dimensions') or {}
    weight = item.get('weight') or {}
    return {
        'artifact_id': item['artifact_id'],
        'artifact_no': item['artifact_no'],
        'accession_no': item.get('accession_no'),
        'name': item['name'],
        'value': value,
        'unit': unit,
        'value_parse_confidence': confidence,
        'facts': {
            'period': item.get('period'),
            'origin': item.get('origin'),
            'material': item.get('material'),
            'dimensions': dims.get('raw'),
            'dimensions_cm': dims.get('dimensions_cm'),
            'dimension_parse_confidence': dims.get('parse_confidence'),
            'weight': weight.get('raw'),
            'weight_kg': weight.get('weight_kg'),
            'weight_parse_confidence': weight.get('parse_confidence'),
        },
        'summary': item.get('summary'),
        'source_pdf': item.get('source_pdf'),
        'source_page': item.get('source_page'),
        'image_url': item.get('image_url'),
        'page_url': item.get('page_url'),
        'usage': usage,
    }


def _rank_fact_rows(candidates: list[tuple], question: str, direction: str = 'max') -> list[tuple]:
    reverse = direction != 'min'
    candidates.sort(key=lambda row: ((-float(row[1])) if reverse else float(row[1]), row[0]['artifact_id']))
    multi = bool(re.search(r'\b(?:top|first|bottom|last|list|show all)\b', question.casefold()))
    requested = _extract_top_n(question.casefold(), default=10) if multi else 1
    selected = candidates[:requested]
    if selected:
        boundary = selected[-1][1]
        selected.extend(row for row in candidates[requested:] if row[1] == boundary)
    return selected[:100]


async def _artifact_fact_result(question: str, plan: dict, facts: list[dict],
                                fact_meta: dict, request_id: str) -> dict:
    """Compose an evidence-backed answer from SQLite facts and, when available, read-only stats."""
    metric = plan['metric']
    artifact = plan.get('artifact')
    status = plan.get('status', 'answered')
    alternatives = plan.get('alternatives', [])
    date_range = {'from': 'all-time', 'to': datetime.now(timezone.utc).date().isoformat()}
    table: list[dict] = []
    selected: list[dict] = []
    evidence_sql = fact_meta.get('sql')
    evidence_params = list(fact_meta.get('params') or [])
    evidence_sources = [{'name': 'sqlite_artifact_records', 'sql': evidence_sql, 'params': evidence_params}]
    coverage: dict = {'available': None, 'total': len(facts), 'note': None}
    unit = None
    answer_source = 'museum_record'

    if status == 'unsupported' and plan['intent'] == 'viewing_duration':
        answer = 'The museum system does not collect time spent viewing each artifact, so I cannot rank viewing duration.'
        coverage['note'] = 'Viewing-duration telemetry is not collected.'
        status = 'unsupported'
    elif plan['intent'] == 'answer_length':
        answer_source = 'analytics_view'
        try:
            raw_rows, sql, params = await asyncio.wait_for(asyncio.to_thread(_answer_length_rows), timeout=1.0)
        except Exception:
            raw_rows, sql, params = [], None, []
        evidence_sql = sql
        evidence_params = list(params)
        evidence_sources = [{'name': 'v_dashboard_questions', 'sql': sql, 'params': list(params)}]
        candidates = []
        facts_by_id = {item['artifact_id']: item for item in facts}
        for row in raw_rows:
            item = facts_by_id.get(str(row.get('artifact_id')))
            if item and row.get('answer_chars') is not None and (not artifact or item['artifact_id'] == artifact['artifact_id']):
                candidates.append((item, int(row['answer_chars']), 'characters', 1.0))
        if not raw_rows:
            answer = ('Recorded answer lengths are unavailable because the read-only analytics view is not ready.'
                      if sql is None else 'No recorded answers are available to compare.')
            status = 'unsupported'
            coverage['note'] = 'Answer length is derived from qa_log through v_dashboard_questions; its current availability could not be verified.'
        elif not candidates:
            answer = 'No historical answers were recorded for the selected artifact.' if artifact else 'No matching historical answers are available.'
            status = 'unsupported'
            coverage['note'] = 'Answer length is computed from logged answers and is available only for artifacts with a recorded answer.'
        else:
            unit = 'characters'
            selected_rows = _rank_fact_rows(candidates, question, 'max')
            selected = [row[0] for row in selected_rows]
            table = [
                {'artifact_id': item['artifact_id'], 'accession_no': item.get('accession_no'),
                 'name': item['name'], 'value': value, 'unit': row_unit,
                 'source_pdf': item.get('source_pdf'), 'source_page': item.get('source_page')}
                for item, value, row_unit, _confidence in selected_rows
            ]
            best = selected_rows[0]
            suffix = f' {best[2]}' if best[2] else ''
            if len(selected_rows) == 1:
                answer = f'{_artifact_identity(best[0])} has the longest recorded answer: {best[1]}{suffix}.'
            else:
                names = '; '.join(_artifact_identity(row[0]) for row in selected_rows)
                answer = f'{names} tie for the longest recorded answer at {best[1]}{suffix}.'
            coverage['available'] = len(raw_rows)
            coverage['note'] = f'Answer-length data is present for {len(raw_rows)} returned artifact(s); the ranking table is capped at 100 rows.'
    elif plan['intent'] == 'facet_frequency':
        attribute = metric
        counter = Counter(str(item.get(attribute)).strip() for item in facts if item.get(attribute))
        if not counter:
            answer = f'No recorded {attribute} values are available to count.'
            status = 'unsupported'
            coverage['note'] = f'No published artifact records contain a {attribute} value.'
        else:
            max_count = max(counter.values())
            tied = sorted((value for value, count in counter.items() if count == max_count), key=str.casefold)
            table = [{attribute: value, 'artifact_count': max_count} for value in tied]
            for value in tied:
                selected.extend(item for item in facts if str(item.get(attribute) or '').strip() == value)
            selected = selected[:100]
            unit = 'artifacts'
            coverage = {'available': sum(bool(item.get(attribute)) for item in facts), 'total': len(facts),
                        'note': f'{attribute.title()} is recorded for {sum(bool(item.get(attribute)) for item in facts)} of {len(facts)} published artifacts.'}
            joined = ', '.join(tied)
            answer = f'{joined} is the most common recorded {attribute}, appearing on {max_count} artifact(s).' if len(tied) == 1 else f'{joined} tie as the most common recorded {attribute}, with {max_count} artifact(s) each.'
    elif plan['intent'] == 'facet_filter':
        attribute, target = metric, str(plan['filter_value'])
        selected = [item for item in facts if str(item.get(attribute) or '').casefold() == target.casefold()]
        table = [{'artifact_id': item['artifact_id'], 'name': item['name'], attribute: target,
                  'match_count': len(selected)} for item in selected[:100]]
        coverage = {'available': len(selected), 'total': len(facts),
                    'note': f'{attribute.title()} is recorded as {target!r} for {len(selected)} of {len(facts)} published artifacts.'}
        if not selected:
            answer = f'No published artifact record lists {attribute} as {target}.'
            status = 'unsupported'
        elif re.search(r'\b(?:how many|count|number of)\b', question.casefold()):
            answer = f'{len(selected)} published artifact(s) are recorded with {attribute} {target}.'
        else:
            preview = '; '.join(f'{item["artifact_id"]} — {item["name"]}' for item in selected[:10])
            more = f' (+ {len(selected) - 10} more)' if len(selected) > 10 else ''
            answer = f'{len(selected)} published artifact(s) match {attribute} {target}: {preview}{more}.'
    elif plan['intent'] in {'artifact_field_lookup', 'artifact_summary'}:
        if not artifact:
            answer = 'I could not match that name to an artifact in the published collection.'
            status = 'unsupported'
            coverage['note'] = 'Use the artifact ID, accession number, or a distinctive part of the catalog title.'
        else:
            field = metric
            if plan['intent'] == 'artifact_summary':
                value, label, unit = artifact.get('summary'), 'summary', None
            elif field == 'dimensions':
                value, label, unit = (artifact.get('dimensions') or {}).get('raw'), 'dimensions', 'as recorded'
            elif field == 'weight':
                value, label, unit = (artifact.get('weight') or {}).get('raw'), 'weight', 'as recorded'
            else:
                value = artifact.get(field)
                label = {'accession_no': 'accession number', 'maker': 'maker', 'material': 'materials and technique',
                         'period': 'date', 'origin': 'culture or place'}.get(field, field.replace('_', ' '))
                unit = None
            if not value:
                answer = f'{artifact["artifact_id"]} — {artifact["name"]} has no recorded {label} value in the museum record.'
                status = 'unsupported'
                coverage['note'] = f'The selected artifact record has no {label} value.'
            else:
                answer = f'{_artifact_identity(artifact)}: {label}: {value}.' + _source_note(artifact)
                selected = [artifact]
                table = [{'artifact_id': artifact['artifact_id'], 'accession_no': artifact.get('accession_no'),
                          'name': artifact['name'], 'field': label, 'value': value, 'unit': unit,
                          'source_pdf': artifact.get('source_pdf'), 'source_page': artifact.get('source_page')}]
                coverage = {'available': 1, 'total': 1, 'note': 'Value copied from the selected artifact record.'}
    else:
        candidates = []
        for item in facts:
            if artifact and item['artifact_id'] != artifact['artifact_id']:
                continue
            value, unit, confidence = _fact_value(item, metric)
            if value is not None:
                candidates.append((item, value, unit, confidence))
        coverage['available'] = sum(_fact_value(item, metric)[0] is not None for item in facts)
        if artifact:
            coverage['total'] = 1
            coverage['available'] = sum(_fact_value(artifact, metric)[0] is not None for _ in (0,))
        if not candidates:
            label = metric.replace('_', ' ')
            answer = f'No published artifact has a parseable recorded {label} value, so I cannot rank it.'
            status = 'unsupported'
            coverage['note'] = f'Parseable {label} values are available for 0 of {coverage["total"]} published artifacts.'
        else:
            reverse = plan.get('direction', 'max') != 'min'
            candidates.sort(key=lambda row: ((-float(row[1])) if reverse else float(row[1]), row[0]['artifact_id']))
            multi = bool(re.search(r'\b(?:top|first|bottom|last|list|show all)\b', question.casefold()))
            requested = _extract_top_n(question.casefold(), default=10) if multi else 1
            selected_rows = candidates[:requested]
            boundary = selected_rows[-1][1]
            selected_rows.extend(row for row in candidates[requested:] if row[1] == boundary)
            selected_rows = selected_rows[:100]
            selected = [row[0] for row in selected_rows]
            table = [
                {'artifact_id': item['artifact_id'], 'accession_no': item.get('accession_no'),
                 'name': item['name'], 'value': value, 'unit': value_unit,
                 'source_pdf': item.get('source_pdf'), 'source_page': item.get('source_page')}
                for item, value, value_unit, _confidence in selected_rows
            ]
            unit = selected_rows[0][2]
            coverage['note'] = (
                f'{metric.replace("_", " ").title()} is available for {coverage["available"]} of '
                f'{coverage["total"]} published artifacts; the ranking includes records with parseable values.'
            )
            best = selected_rows[0]
            label = plan.get('interpretation_label') or metric.replace('_', ' ')
            label = re.sub(r'^(?:largest|smallest) recorded\s+', '', label, flags=re.I)
            formatted_value = f'{best[1]:g}' if isinstance(best[1], (int, float)) else str(best[1])
            if len(selected_rows) == 1:
                answer = f'{_artifact_identity(best[0])} has the {"largest" if reverse else "smallest"} recorded {label}: {formatted_value} {unit or ""}.'.replace('  ', ' ').strip()
                answer += _source_note(best[0])
            else:
                names = '; '.join(_artifact_identity(row[0]) for row in selected_rows)
                answer = f'{names} tie for the {"largest" if reverse else "smallest"} recorded {label} at {formatted_value} {unit or ""}.'.replace('  ', ' ').strip()

    usage: dict[str, dict] = {}
    try:
        usage = await asyncio.wait_for(asyncio.to_thread(_artifact_usage, [item['artifact_id'] for item in selected[:100]]), timeout=0.9)
    except Exception:
        usage = {}
    artifacts = []
    for item in selected[:100]:
        item_value, item_unit, confidence = _fact_value(item, metric)
        if plan['intent'] == 'answer_length':
            item_value = next((row['value'] for row in table if row.get('artifact_id') == item['artifact_id']), None)
            item_unit = 'characters'
            confidence = 1.0 if item_value is not None else 0.0
        elif plan['intent'] in {'artifact_field_lookup', 'artifact_summary'} and table:
            item_value = table[0].get('value')
            item_unit = table[0].get('unit')
        elif plan['intent'] == 'facet_filter':
            item_value = plan['filter_value']
            item_unit = None
        artifacts.append(_public_artifact_fact(
            item, item_value, item_unit, confidence,
            usage.get(item['artifact_id']),
        ))
    if not artifacts and status == 'answered' and plan['intent'] not in {'facet_frequency'}:
        status = 'unsupported'

    # The narrative is generated only from rows included in this response.
    for row in table:
        if row.get('artifact_id'):
            match = next((item for item in selected if item['artifact_id'] == row['artifact_id']), None)
            mentions_id = row['artifact_id'] in answer
            mentions_name = bool(match and match['name'] in answer)
            if match and (mentions_id or mentions_name) and not (mentions_id and mentions_name):
                status = 'error'
                answer = 'The result failed its artifact identity check. Please retry.'
                break
    if status in {'answered', 'needs_clarification'} and table and not _answer_numbers_match_rows(answer, table):
        status = 'error'
        answer = 'The result failed its evidence check. Please retry.'

    suggestions = [] if status == 'answered' else _dashboard_suggestions(question)
    result = {
        'status': status,
        'request_id': request_id,
        'interpretation': {
            'intent': plan['intent'], 'metric': metric,
            'label': plan.get('interpretation_label') or metric.replace('_', ' '),
            'confidence': plan.get('confidence', 0.0),
        },
        'headline': answer,
        'answer': answer,
        'answer_source': answer_source if status == 'answered' else 'unanswerable',
        'artifacts': artifacts,
        'table': table,
        'coverage': coverage,
        'alternatives': alternatives,
        'suggestions': suggestions,
        'evidence': {
            'sql': evidence_sql, 'params': evidence_params, 'row_count': len(table),
            'data_as_of': fact_meta.get('data_as_of'), 'sources': evidence_sources,
        },
        'query': evidence_sql,
        'parameters': [str(param) for param in evidence_params],
        'rows': table,
        'date_range': date_range,
    }
    return result


def _format_sql_answer(kind: str, result_rows: list[dict], date_range: dict[str, str], meta: dict[str, Any]) -> str:
    artifact = meta.get('artifact')
    dr_label = date_range['from'] if date_range['from'] == date_range['to'] else f"{date_range['from']} to {date_range['to']}"

    if kind == 'visitors_day':
        if not result_rows:
            return f"0 visitors recorded on {date_range['from']} (no scans recorded yet)."
        return f"{int(result_rows[0]['visitors'])} unique visitor(s) on {result_rows[0]['day']}."

    if kind == 'visitors_total':
        v = int(result_rows[0]['visitors'] or 0) if result_rows else 0
        s = int(result_rows[0]['scans'] or 0) if result_rows else 0
        if s == 0:
            return f"0 visitors and 0 scans recorded ({dr_label})."
        return f"{v} unique visitor(s) across {s} scan(s) ({dr_label})."

    if kind == 'scans_count':
        s = int(result_rows[0]['scans'] or 0) if result_rows else 0
        v = int(result_rows[0]['visitors'] or 0) if result_rows else 0
        target = f" for {artifact['title']} ({artifact['id']})" if artifact else ''
        if s == 0:
            return f"No scans recorded yet{target} ({dr_label})."
        return f"{s} scan(s) from {v} unique visitor(s){target} ({dr_label})."

    if kind == 'scans_by_day':
        if not result_rows:
            return f"No scans recorded yet ({dr_label})."
        total = sum(int(r['scans']) for r in result_rows)
        return f"{total} scan(s) across {len(result_rows)} day(s) ({dr_label})."

    if kind == 'scans_by_artifact':
        if not result_rows:
            return f"No artifact scans recorded yet ({dr_label})."
        first = result_rows[0]
        return f"Top scanned: {first['title']} ({first['id']}) with {int(first['scans'])} scan(s) ({dr_label})."

    if kind == 'least_scanned':
        if not result_rows:
            return f"No matching artifacts found ({dr_label})."
        min_scans = int(result_rows[0]['scans'])
        tied = [r for r in result_rows if int(r['scans']) == min_scans]
        if len(tied) > 1:
            preview = ', '.join(f"{r['title']} ({r['id']})" for r in tied[:3])
            more = ' (and more)' if len(tied) == len(result_rows) and len(result_rows) >= 25 else ''
            return f"{len(tied)} artifacts shown tie at {min_scans} scan(s){more}, starting with: {preview}."
        first = result_rows[0]
        return f"Least visited: {first['title']} ({first['id']}) with {min_scans} scan(s) ({dr_label})."

    if kind == 'most_scanned':
        if not result_rows:
            return f"No scans recorded yet ({dr_label})."
        max_scans = int(result_rows[0]['scans'])
        tied = [r for r in result_rows if int(r['scans']) == max_scans]
        if len(tied) > 1:
            preview = ', '.join(f"{r['title']} ({r['id']})" for r in tied[:3])
            return f"{len(tied)} artifacts tie at {max_scans} scan(s), including: {preview}."
        first = result_rows[0]
        return f"Most visited: {first['title']} ({first['id']}) with {max_scans} scan(s) ({dr_label})."

    if kind == 'top_questions':
        if not result_rows:
            target = f" about {artifact['title']}" if artifact else ''
            return f"No questions recorded yet{target} ({dr_label})."
        first = result_rows[0]
        return f"Top question ({int(first['asked_count'])} time(s)): {first['question']}"

    if kind == 'questions_about':
        if not result_rows:
            return f"No questions recorded yet for {artifact['title']} ({artifact['id']}) ({dr_label})."
        return f"{len(result_rows)} recorded question(s) found for {artifact['title']} ({artifact['id']})."

    if kind == 'question_count_artifact':
        count = int(result_rows[0]['question_count']) if result_rows else 0
        return f"{count} question(s) recorded for {artifact['title']} ({artifact['id']}) ({dr_label})."

    if kind == 'failed_questions':
        if not result_rows:
            return f"No failed, refused, low-faithfulness, or down-voted questions recorded ({dr_label})."
        return f"{len(result_rows)} failed/refused/low-faithfulness/down-voted question(s) shown ({dr_label})."

    if kind == 'chatbot_metrics':
        row = result_rows[0] if result_rows else {}
        total = int(row.get('total_questions') or 0)
        if total == 0:
            return f"No chatbot questions recorded yet ({dr_label})."
        ans = int(row.get('answered') or 0)
        ref = int(row.get('refused') or 0)
        ans_pct = round(100 * ans / total, 1)
        ref_pct = round(100 * ref / total, 1)
        up = int(row.get('thumbs_up') or 0)
        down = int(row.get('thumbs_down') or 0)
        cache_pct = round(100 * int(row.get('cache_hits') or 0) / total, 1)
        faith = f"{row['avg_faithfulness']}%" if row.get('avg_faithfulness') is not None else 'N/A'
        lat = f"{row['avg_latency_ms']} ms" if row.get('avg_latency_ms') is not None else 'N/A'
        thumbs_txt = f"{up} up / {down} down ({round(100 * up / (up + down), 1)}% positive)" if (up + down) else '0 feedback ratings'
        return (
            f"{total} question(s) ({dr_label}): {ans} answered ({ans_pct}%), {ref} refused ({ref_pct}%), "
            f"avg faithfulness {faith}, avg latency {lat}, cache hit rate {cache_pct}%, feedback {thumbs_txt}."
        )

    if kind == 'uploads_detail':
        if not result_rows:
            return f"No curator uploads recorded yet ({dr_label})."
        return f"{len(result_rows)} curator upload record(s) found ({dr_label})."

    if kind == 'upload_outcomes':
        if not result_rows:
            return 'No uploads recorded yet.'
        summary = ', '.join(f"{r['status']}: {int(r['file_count'])}" for r in result_rows)
        return f'Upload outcomes from SQL: {summary}.'

    if kind == 'problem_reports':
        if not result_rows:
            return f"No problem reports recorded yet ({dr_label})."
        total = sum(int(r['report_count']) for r in result_rows)
        parts = ', '.join(f"{r['status']}: {int(r['report_count'])}" for r in result_rows)
        return f"{total} problem report(s) ({parts}) ({dr_label})."

    return 'Query completed.'


async def _answer_content_question(artifact: dict, question: str) -> dict | None:
    """Route non-statistical museum artifact questions through the existing offline retrieval/RAG path."""
    from . import main
    from .rag.generate import stream_answer
    from .rag.roam import roam
    from .rag.structured import referenced_structured_answer, structured_answer

    ident = artifact['id']
    record = main.state.get('records', {}).get(ident)
    if not record:
        return None
    details = json.loads(record['details'])
    exact_ref = referenced_structured_answer(question, ident, record['title'], details)
    exact = exact_ref[0] if exact_ref else structured_answer(question, details)
    if exact:
        return {
            'answer': exact,
            'answer_source': 'museum_record',
            'label': 'Museum-record answer (offline Roaming RAG)',
            'artifact_id': ident,
            'artifact_title': record['title'],
            'query': None,
            'parameters': [],
            'date_range': None,
            'rows': [],
        }
    models = main.state.get('models')
    chunks = [{'page': 1, 'text': record['title'] + '. ' + ' '.join(f'{k}: {v}.' for k, v in details.items()), 'section': 'details'}] + list(main.state.get('chunks', {}).get(ident, []))
    spans = main.state.get('spans', {})
    roamed = await asyncio.to_thread(roam, question, ident, main.state.get('records', {}), main.state.get('chunks', {}), models, None, spans, config.CONTEXT_BUDGET)
    context = roamed.get('context', '')
    if not context or roamed.get('score', 0) < config.T_LOW:
        from .rag.crag import plan as retrieve_plan
        from .rag.context import select_verified_context
        res = await asyncio.to_thread(retrieve_plan, question, chunks, models, ident, None)
        context, _, _ = select_verified_context(ident, question, res['ranked'], config.CONTEXT_BUDGET, None, spans)
    if not context.strip():
        return None
    client = main.state.get('client')
    if client and config.LLM_BASE_URL and config.LLM_MODEL and (not config.ROAMING_RAG or _is_local_llm()):
        parts = []
        async for token in stream_answer(client, question, context):
            parts.append(token)
        text_answer = ''.join(parts).strip()
        if not text_answer:
            return None
        return {
            'answer': text_answer,
            'answer_source': 'museum_record',
            'label': 'Museum-record answer (offline Roaming RAG)',
            'artifact_id': ident,
            'artifact_title': record['title'],
            'query': None,
            'parameters': [],
            'date_range': None,
            'rows': [],
        }
    return None


@router.get('/ask/status')
async def ask_status(request: Request):
    access.require(request, 'MANAGER')
    return await asyncio.to_thread(mysql_db.readonly_status)


class DashboardQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@router.post('/ask')
async def ask_dashboard(body: DashboardQuestion, request: Request):
    actor = access.require(request, 'MANAGER')
    request_id = uuid.uuid4().hex
    if _dashboard_rate_limited(actor):
        _record_dashboard_ask(actor, request_id, body.question, 'rate_limited', None)
        _safe_dashboard_audit('dashboard_question', None, 'rate_limited', actor,
                              {'request_id': request_id, 'status': 'rate_limited'})
        raise HTTPException(429, 'Please wait before asking another dashboard question.')
    if _PRIVATE_MANAGER_REQUEST.search(body.question):
        suggestions = [
            'How many visitors today?',
            'What were the most asked questions?',
            'What is the least visited artifact?',
        ]
        result = {
            'status': 'unsupported', 'request_id': request_id,
            'interpretation': {'intent': 'private_visitor_data', 'confidence': 0.99},
            'headline': 'I can only provide aggregated museum activity, not visitor contact or identity details.',
            'answer': 'I can only provide aggregated museum activity, not visitor contact or identity details.',
            'answer_source': 'unanswerable', 'suggestions': suggestions, 'alternatives': [],
            'query': None, 'parameters': [], 'rows': [], 'date_range': None,
        }
        _record_dashboard_ask(actor, request_id, body.question, 'unsupported', 'private_visitor_data')
        _safe_dashboard_audit('dashboard_question', 'private_visitor_data', 'unsupported', actor,
                              {'request_id': request_id, 'status': 'unsupported'})
        return result
    try:
        facts, fact_meta = load_artifact_facts(config.DATA)
    except Exception:
        facts, fact_meta = [], {'sql': None, 'params': [], 'data_as_of': None}
    vocabularies = build_vocabularies(facts)
    # SQLite is the primary source for deterministic artifact facts.
    catalog = [{'id': item['artifact_id'], 'title': item['name']} for item in facts]
    fact_plan = classify_artifact_question(
        body.question, facts, vocabularies,
        high=config.DASHBOARD_INTENT_HIGH,
        low=config.DASHBOARD_INTENT_LOW,
        margin=config.DASHBOARD_INTENT_MARGIN,
    )
    if fact_plan:
        result = await _artifact_fact_result(body.question, fact_plan, facts, fact_meta, request_id)
        _record_dashboard_ask(actor, request_id, body.question, result['status'], fact_plan['intent'],
                              {'row_count': result['evidence']['row_count']})
        _safe_dashboard_audit('dashboard_question', fact_plan['intent'], result['status'], actor,
                              {'request_id': request_id, 'status': result['status'],
                               'question': redact_text(body.question), 'row_count': result['evidence']['row_count']})
        return result

    # For analytics questions, merge names missing from SQLite so legacy
    # activity records and recent catalog syncs remain addressable.
    v_art = mysql_db.v_dashboard_artifacts
    try:
        with mysql_db.ro_connection() as conn:
            known = {str(item['id']) for item in catalog}
            catalog.extend(
                {'id': str(row['id']), 'title': str(row['title'])}
                for row in conn.execute(select(v_art.c.id, v_art.c.title)).mappings().all()
                if str(row['id']) not in known
            )
    except Exception:
        pass

    plan = _ask_plan(body.question, catalog)
    if not plan and config.DASHBOARD_LLM_PLAN and _is_stat_like_question(body.question):
        plan = await _llm_map_intent(body.question, catalog)
    if not plan:
        # Optional artifact-content route via offline Roaming RAG when clearly non-statistical
        if not _FORBIDDEN_SQL.search(body.question) and not _is_stat_like_question(body.question):
            artifact = _match_artifact(body.question, catalog)
            if artifact:
                rag_reply = await _answer_content_question(artifact, body.question)
                if rag_reply:
                    rag_reply.update(
                        status='answered',
                        request_id=request_id,
                        headline=rag_reply.get('answer', ''),
                        interpretation={'intent': 'artifact_content', 'confidence': 0.8},
                    )
                    _record_dashboard_ask(actor, request_id, body.question, 'answered', 'artifact_content',
                                          {'artifact_id': artifact['id']})
                    _safe_dashboard_audit('dashboard_question', 'museum_record', 'answered', actor,
                                          {'request_id': request_id, 'status': 'answered',
                                           'question': redact_text(body.question), 'artifact_id': artifact['id']})
                    return rag_reply

        suggestions = _dashboard_suggestions(body.question)
        examples_text = '; '.join(suggestions)
        result = {
            'status': 'unsupported',
            'request_id': request_id,
            'interpretation': {'intent': 'unknown', 'confidence': 0.0},
            'headline': "I can't answer that from the available data.",
            'answer': f"I can't answer that from the available data. Try: {examples_text}",
            'examples': suggestions,
            'suggestions': suggestions,
            'alternatives': [],
            'answer_source': 'unanswerable',
            'query': None,
            'parameters': [],
            'rows': [],
            'date_range': None,
        }
        _record_dashboard_ask(actor, request_id, body.question, 'unsupported', None)
        _safe_dashboard_audit('dashboard_question', None, 'unsupported', actor,
                              {'request_id': request_id, 'status': 'unsupported',
                               'question': redact_text(body.question)})
        return result

    intent, stmt, date_range, meta = plan
    sql_display = validate_query(_compile_stmt(stmt)[0])

    _, ro_pw = config.resolve_readonly_credentials()
    if not ro_pw or ro_pw.startswith('replace-'):
        _record_dashboard_ask(actor, request_id, body.question, 'error', intent,
                              {'reason': 'readonly_not_configured'})
        _safe_dashboard_audit('dashboard_question', intent, 'unavailable', actor,
                              {'request_id': request_id, 'reason': 'readonly_not_configured'})
        raise HTTPException(503, 'Dashboard question account is not configured')

    def read():
        with mysql_db.ro_connection() as conn:
            compiled_sql, bound_params = _compile_stmt(stmt, conn.engine)
            validate_query(compiled_sql)
            result_rows = [dict(r) for r in conn.execute(stmt).mappings().all()]
            return compiled_sql, bound_params, result_rows

    try:
        sql_ran, bound_params, result_rows = await asyncio.wait_for(asyncio.to_thread(read), timeout=4)
    except Exception as exc:
        err_text = str(exc)
        if '1142' in err_text and intent in ('problem_reports', 'uploads_detail'):
            _record_dashboard_ask(actor, request_id, body.question, 'error', intent,
                                  {'reason': 'readonly_view_grant_missing'})
            _safe_dashboard_audit('dashboard_question', intent, 'unavailable', actor,
                                  {'request_id': request_id, 'reason': 'readonly_view_grant_missing'})
            raise HTTPException(
                503,
                'The read-only account needs updated grants for the reports/uploads view. Run .\\scripts\\mysql_readonly_setup.ps1.',
            )
        reason = mysql_db.sanitize_db_error(exc)
        _record_dashboard_ask(actor, request_id, body.question, 'error', intent, {'reason': reason})
        _safe_dashboard_audit('dashboard_question', intent, 'unavailable', actor,
                              {'request_id': request_id, 'reason': reason})
        raise HTTPException(503, f'Dashboard data is unavailable: {reason}')

    answer = _format_sql_answer(intent, result_rows, date_range, meta)
    artifacts_by_id = {item['artifact_id']: item for item in facts}
    enriched_artifacts = []
    for row in result_rows[:10]:
        ident = str(row.get('artifact_id') or row.get('id') or '')
        item = artifacts_by_id.get(ident)
        if not item:
            continue
        value_key = next((key for key in ('scans', 'questions', 'visitors', 'count', 'avg_faithfulness', 'faithfulness')
                          if row.get(key) is not None), None)
        value = row.get(value_key) if value_key else None
        unit = {'scans': 'scans', 'questions': 'questions', 'visitors': 'visitors',
                'count': 'records', 'avg_faithfulness': '%', 'faithfulness': '%'}.get(value_key)
        usage = {
            'scans': row.get('scans'), 'questions': row.get('questions'),
            'avg_faithfulness': row.get('avg_faithfulness', row.get('faithfulness')),
        }
        enriched_artifacts.append(_public_artifact_fact(
            item, value, unit, 1.0, usage if any(v is not None for v in usage.values()) else None,
        ))
    for item in enriched_artifacts:
        if item['artifact_id'] in answer and item['name'] in answer:
            if item.get('accession_no') and item['accession_no'] not in answer:
                answer = answer.replace(item['name'], f"{item['name']} (accession {item['accession_no']})", 1)
            local_fact = artifacts_by_id[item['artifact_id']]
            answer += _source_note(local_fact)
            break
    # The visible answer may include catalog accession and source metadata.
    # Include only metadata for artifacts returned by the read-only query, so
    # those copied numbers can be checked without admitting unrelated records.
    evidence_check_rows = list(result_rows)
    for row in result_rows:
        item = artifacts_by_id.get(str(row.get('artifact_id') or row.get('id') or ''))
        if item:
            evidence_check_rows.append({
                'accession_no': item.get('accession_no'),
                'source_pdf': item.get('source_pdf'),
                'source_page': item.get('source_page'),
            })
    evidence_check_rows.append({
        'returned_row_count': len(result_rows),
        'range_from': date_range.get('from'),
        'range_to': date_range.get('to'),
    })
    identity_failed = any(
        str(row.get('artifact_id') or row.get('id') or '') in answer
        and (row.get('title') or row.get('name'))
        and str(row.get('title') or row.get('name')) not in answer
        for row in result_rows
    )
    if identity_failed or not _answer_numbers_match_rows(answer, evidence_check_rows):
        answer = 'The result failed its evidence check. Please retry.'
        answer_status = 'error'
    else:
        answer_status = 'answered'
    result = {
        'status': answer_status,
        'request_id': request_id,
        'interpretation': {'intent': intent, 'label': intent.replace('_', ' '), 'confidence': 0.93},
        'headline': answer,
        'answer': answer,
        'answer_source': 'sql' if answer_status == 'answered' else 'unanswerable',
        'artifacts': enriched_artifacts,
        'table': result_rows,
        'coverage': {'available': len(result_rows), 'total': None,
                     'note': f'The read-only analytics view returned {len(result_rows)} matching row(s); query results are capped at 100.'},
        'alternatives': [],
        'suggestions': [] if answer_status == 'answered' else _dashboard_suggestions(body.question),
        'query': sql_display if '?' in sql_ran or ':' in sql_ran else sql_ran,
        'parameters': [str(p) for p in bound_params],
        'rows': result_rows,
        'date_range': date_range,
        'evidence': {
            'sql': sql_ran,
            'params': bound_params,
            'row_count': len(result_rows),
            'data_as_of': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'sources': [{'name': 'read_only_analytics_views', 'sql': sql_ran, 'params': bound_params}],
        },
    }
    _record_dashboard_ask(actor, request_id, body.question, answer_status, intent,
                          {'row_count': len(result_rows), 'date_range': date_range})
    _safe_dashboard_audit('dashboard_question', intent, answer_status, actor,
                          {'request_id': request_id, 'status': answer_status,
                           'question': redact_text(body.question), 'row_count': len(result_rows),
                           'date_range': date_range})
    return result
