"""Manager-only analytics and constrained SQLAlchemy Core dashboard questions."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import uuid
from collections import defaultdict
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
from .qa_logging import redact_text

router = APIRouter(prefix='/api/manager')


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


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
        since = _now() - timedelta(seconds=2)
        last_scan_ts, last_scan_id = since, ''
        last_qa_ts, last_qa_id = since, ''
        last_doc_ts, last_doc_id = since, ''
        al = mysql_db.audit_log
        heartbeat_at = asyncio.get_running_loop().time()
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
                yield 'event: status\ndata: {"message":"Live feed reconnecting"}\n\n'
            await asyncio.sleep(0.25)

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
        stmt = _bounded_limit(
            select(func.count(v_q.c.id).label('question_count'))
            .where(v_q.c.artifact_id == artifact['id'], *_date_bounds(v_q.c.created_at, start_d, end_d)),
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
    v_art = mysql_db.v_dashboard_artifacts
    with mysql_db.rw_connection() as conn:
        catalog = [dict(r) for r in conn.execute(select(v_art.c.id, v_art.c.title)).mappings().all()]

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
                    access.audit('dashboard_question', 'museum_record', principal=actor,
                                 details={'request_id': request_id, 'status': 'answered',
                                          'question': redact_text(body.question), 'artifact_id': artifact['id']})
                    return rag_reply

        examples_text = '; '.join(EXAMPLE_QUESTIONS)
        result = {
            'status': 'unsupported',
            'request_id': request_id,
            'interpretation': {'intent': 'unknown', 'confidence': 0.0},
            'headline': "I can't answer that from the available data.",
            'answer': f"I can't answer that from the available data. Try: {examples_text}",
            'examples': EXAMPLE_QUESTIONS,
            'suggestions': EXAMPLE_QUESTIONS,
            'alternatives': [],
            'answer_source': 'unanswerable',
            'query': None,
            'parameters': [],
            'rows': [],
            'date_range': None,
        }
        access.audit('dashboard_question', None, 'unanswerable', actor,
                     {'request_id': request_id, 'status': 'unsupported',
                      'question': redact_text(body.question), 'answer': result['answer'][:300]})
        return result

    intent, stmt, date_range, meta = plan
    sql_display = validate_query(_compile_stmt(stmt)[0])

    _, ro_pw = config.resolve_readonly_credentials()
    if not ro_pw or ro_pw.startswith('replace-'):
        access.audit('dashboard_question', intent, 'unavailable', actor,
                     {'question': redact_text(body.question), 'reason': 'readonly_not_configured'})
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
            access.audit('dashboard_question', intent, 'unavailable', actor,
                         {'question': redact_text(body.question), 'reason': 'readonly_view_grant_missing'})
            raise HTTPException(
                503,
                'The read-only account needs updated grants for the reports/uploads view. Run .\\scripts\\mysql_readonly_setup.ps1.',
            )
        reason = mysql_db.sanitize_db_error(exc)
        access.audit('dashboard_question', intent, 'unavailable', actor,
                     {'question': redact_text(body.question), 'reason': reason})
        raise HTTPException(503, f'Dashboard data is unavailable: {reason}')

    answer = _format_sql_answer(intent, result_rows, date_range, meta)
    result = {
        'status': 'answered',
        'request_id': request_id,
        'interpretation': {'intent': intent, 'confidence': 0.93},
        'headline': answer,
        'answer': answer,
        'answer_source': 'sql',
        'query': sql_display if '?' in sql_ran or ':' in sql_ran else sql_ran,
        'parameters': [str(p) for p in bound_params],
        'rows': result_rows,
        'date_range': date_range,
    }
    access.audit('dashboard_question', intent, principal=actor,
                 details={'request_id': request_id, 'status': 'answered',
                          'question': redact_text(body.question), 'row_count': len(result_rows),
                          'date_range': date_range, 'answer': redact_text(answer)[:300]})
    return result
