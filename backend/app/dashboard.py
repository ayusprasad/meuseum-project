"""Manager-only analytics and constrained SQL-backed dashboard questions."""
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

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import access, config
from .qa_logging import configured_connection, mysql_connection, redact_text, utc_now_sql

router = APIRouter(prefix='/api/manager')


def rows(cur):
    names = [column[0] for column in cur.description]
    return [dict(zip(names, record)) for record in cur.fetchall()]


def sync_catalog(records):
    if not config.MYSQL_ENABLED:
        return
    con = configured_connection()
    try:
        with con.cursor() as cur:
            for record in records.values():
                details = json.loads(record['details'])
                cur.execute('INSERT INTO artifact_catalog(id,title,source,object_type,updated_at) '
                            'VALUES (%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE '
                            'title=VALUES(title),source=VALUES(source),object_type=VALUES(object_type),updated_at=VALUES(updated_at)',
                            (record['id'], record['title'][:255], record.get('source', 'original'),
                             str(details.get('Object type') or '')[:160] or None, utc_now_sql()))
        con.commit()
    finally:
        con.close()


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


def _summary(start, end):
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT DATE(created_at) AS day,COUNT(DISTINCT session_hash) AS visitors,'
                        'COUNT(*) AS scans FROM scan_events WHERE created_at >= %s AND created_at < %s '
                        'GROUP BY DATE(created_at) ORDER BY day', (start, end))
            visitors = rows(cur)
            cur.execute('SELECT s.id,s.artifact_id,a.title AS artifact_name,s.created_at,s.source '
                        'FROM scan_events s LEFT JOIN artifact_catalog a ON a.id=s.artifact_id '
                        'WHERE s.created_at >= %s AND s.created_at < %s ORDER BY s.created_at DESC LIMIT 30', (start, end))
            scan_feed = rows(cur)
            cur.execute('SELECT artifact_id,COUNT(*) AS scans,MAX(created_at) AS last_scanned '
                        'FROM scan_events WHERE created_at >= %s AND created_at < %s GROUP BY artifact_id', (start, end))
            scan_counts = {item['artifact_id']: item for item in rows(cur)}
            cur.execute('SELECT id,title,source,object_type FROM artifact_catalog ORDER BY id')
            artifacts = rows(cur)
            cur.execute('SELECT q.id,q.created_at,q.artifact_id,q.question,q.answer_status,q.crag_band,q.roamed,'
                        'q.faithfulness,q.est_accuracy,q.hallucination_flag,q.total_ms,q.cache_hit,q.input_mode,'
                        'q.reviewed_at,COALESCE(SUM(f.rating=-1),0) AS thumbs_down '
                        'FROM qa_log q LEFT JOIN feedback f ON f.qa_id=q.id '
                        'WHERE q.created_at >= %s AND q.created_at < %s GROUP BY q.id '
                        'ORDER BY q.created_at DESC LIMIT 5000', (start, end))
            questions = rows(cur)
            cur.execute('SELECT l.id,l.created_at,l.filename,l.artifact_id,l.status,l.reason,l.user_id,'
                        'u.display_name AS uploader FROM upload_log l LEFT JOIN users u ON u.id=l.user_id '
                        'WHERE l.created_at >= %s AND l.created_at < %s ORDER BY l.created_at DESC LIMIT 200', (start, end))
            uploads = rows(cur)
            cur.execute('SELECT status,COALESCE(reason,\'\') AS reason,COUNT(*) AS count '
                        'FROM upload_log WHERE created_at >= %s AND created_at < %s GROUP BY status,reason', (start, end))
            upload_outcomes = rows(cur)
            cur.execute('SELECT COUNT(*) AS reports FROM problem_reports WHERE created_at >= %s AND created_at < %s', (start, end))
            report_count = cur.fetchone()[0]
        failures = [q for q in questions if q['answer_status'] != 'answered' or
                    (q['faithfulness'] is not None and q['faithfulness'] < 72) or q['thumbs_down']]
        bands, per_artifact = defaultdict(int), defaultdict(int)
        for q in questions:
            bands[q['crag_band'] or 'unknown'] += 1
            per_artifact[q['artifact_id']] += 1
        n = len(questions)
        values = lambda key: [float(q[key]) for q in questions if q[key] is not None]
        unattended = []
        for a in artifacts:
            scan = scan_counts.get(a['id'], {})
            count = scan.get('scans', 0)
            if count < 2 and per_artifact.get(a['id'], 0) < 2:
                unattended.append({**a, 'scans': count, 'questions': per_artifact.get(a['id'], 0),
                                   'last_scanned': scan.get('last_scanned'), 'needs_attention': True})
        unattended.sort(key=lambda a: (a['scans'] + a['questions'], a['last_scanned'] or datetime.min, a['id']))
        return {'date_range': {'from': start.date().isoformat(), 'to': (end - timedelta(days=1)).date().isoformat()},
                'visitors_per_day': visitors, 'scan_count': sum(v['scans'] for v in visitors),
                'scan_feed': scan_feed, 'top_questions': _group_questions(questions),
                'questions_per_artifact': sorted(({'artifact_id': k, 'count': v} for k, v in per_artifact.items()),
                                                 key=lambda x: -x['count'])[:30],
                'failed_questions': failures[:100], 'unattended_artifacts': unattended[:50],
                'new_documents': uploads, 'upload_outcomes': upload_outcomes,
                'problem_reports': report_count,
                'chatbot': {'total': n, 'answered': sum(q['answer_status'] == 'answered' for q in questions),
                            'refused': sum(q['answer_status'] == 'refused' for q in questions),
                            'errors': sum(q['answer_status'] == 'error' for q in questions),
                            'roamed': sum(bool(q['roamed']) for q in questions),
                            'bands': dict(bands), 'avg_faithfulness': round(sum(values('faithfulness')) / len(values('faithfulness')), 1) if values('faithfulness') else None,
                            'avg_est_accuracy': round(sum(values('est_accuracy')) / len(values('est_accuracy')), 1) if values('est_accuracy') else None,
                            'hallucination_flags': sum((q['hallucination_flag'] or '').casefold() not in ('passed','not flagged','') for q in questions),
                            'latency_p50_ms': _percentile(values('total_ms'), .5),
                            'latency_p95_ms': _percentile(values('total_ms'), .95),
                            'cache_hits': sum(bool(q['cache_hit']) for q in questions),
                            'voice': sum(q['input_mode'] == 'voice' for q in questions),
                            'text': sum(q['input_mode'] == 'text' for q in questions),
                            'thumbs_down': sum(q['thumbs_down'] for q in questions)}}
    finally:
        con.close()


@router.get('/dashboard')
async def dashboard(request: Request, period: str = '7d', from_date: str | None = Query(None, alias='from'),
                    to_date: str | None = Query(None, alias='to')):
    access.require(request, 'MANAGER')
    start, end = date_window(period, from_date, to_date)
    return await asyncio.to_thread(_summary, start, end)


@router.get('/scans/stream')
async def scan_stream(request: Request):
    access.require(request, 'MANAGER')
    async def events():
        last = datetime.utcnow() - timedelta(seconds=2)
        while not await request.is_disconnected():
            def read():
                con = configured_connection()
                try:
                    with con.cursor() as cur:
                        cur.execute('SELECT s.id,s.artifact_id,a.title AS artifact_name,s.created_at,s.source '
                                    'FROM scan_events s LEFT JOIN artifact_catalog a ON a.id=s.artifact_id '
                                    'WHERE s.created_at > %s ORDER BY s.created_at,id LIMIT 30', (last,))
                        return rows(cur)
                finally:
                    con.close()
            try:
                items = await asyncio.to_thread(read)
                for item in items:
                    last = max(last, item['created_at'])
                    yield 'event: scan\ndata: ' + json.dumps(item, default=str) + '\n\n'
            except Exception:
                yield 'event: status\ndata: {"message":"Scan feed reconnecting"}\n\n'
            await asyncio.sleep(.75)
    return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache','X-Accel-Buffering':'no'})


@router.get('/export')
async def export_csv(request: Request, section: str = 'visitors_per_day', period: str = '7d',
                     from_date: str | None = Query(None, alias='from'), to_date: str | None = Query(None, alias='to')):
    actor = access.require(request, 'MANAGER')
    if section not in ('visitors_per_day','scan_feed','top_questions','failed_questions','unattended_artifacts','new_documents','upload_outcomes'):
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


class ReviewInput(BaseModel):
    reviewed: bool = True


@router.post('/failed/{qa_id}/review')
async def review_failed(qa_id: str, request: Request):
    actor = access.require(request, 'MANAGER')
    if not re.fullmatch(r'[0-9a-f]{32}', qa_id):
        raise HTTPException(422, 'Invalid question')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('UPDATE qa_log SET reviewed_at=%s,reviewed_by=%s WHERE id=%s', (utc_now_sql(), actor['id'], qa_id))
            if not cur.rowcount:
                raise HTTPException(404, 'Question not found')
        con.commit()
        access.audit('question_review', qa_id, principal=actor)
        return {'ok': True}
    finally:
        con.close()


class TaskInput(BaseModel):
    qa_id: str | None = None
    artifact_id: str | None = None
    note: str = Field(min_length=1, max_length=1000)


@router.post('/tasks')
async def create_task(body: TaskInput, request: Request):
    actor = access.require(request, 'MANAGER')
    ident = uuid.uuid4().hex
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('INSERT INTO curator_tasks(id,qa_id,artifact_id,note,created_at,created_by) '
                        'VALUES (%s,%s,%s,%s,%s,%s)',
                        (ident, body.qa_id, body.artifact_id, redact_text(body.note), utc_now_sql(), actor['id']))
        con.commit()
        access.audit('curator_task_create', ident, principal=actor)
        return {'id': ident}
    finally:
        con.close()


@router.get('/tasks')
async def list_tasks(request: Request):
    access.require(request, 'MANAGER')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT id,qa_id,artifact_id,note,created_at,status FROM curator_tasks ORDER BY created_at DESC LIMIT 100')
            return {'items': rows(cur)}
    finally:
        con.close()


TEMPLATES = {
 'visitors': 'SELECT day,visitors FROM v_dashboard_visitors WHERE day=%s LIMIT 1',
 'least_scanned': 'SELECT a.id,a.title,a.object_type,COUNT(s.id) AS scans FROM v_dashboard_artifacts a LEFT JOIN v_dashboard_scans s ON s.artifact_id=a.id AND s.created_at >= %s AND s.created_at < %s WHERE a.object_type LIKE %s GROUP BY a.id,a.title,a.object_type ORDER BY scans ASC,a.title ASC LIMIT 10',
 'questions_about': 'SELECT created_at,artifact_id,question,answer_status FROM v_dashboard_questions WHERE artifact_id=%s AND created_at >= %s AND created_at < %s ORDER BY created_at DESC LIMIT 30',
 'failed': 'SELECT created_at,artifact_id,question,answer_status,faithfulness,crag_band FROM v_dashboard_failed WHERE created_at >= %s AND created_at < %s ORDER BY created_at DESC LIMIT 30',
}


def validate_query(sql):
    """Only shipped, reviewed SELECT templates can execute; no visitor text enters SQL."""
    if sql not in TEMPLATES.values():
        raise ValueError('Dashboard query is not on the approved view/column allowlist')
    return sql


def _ask_plan(question, catalog):
    q = question.casefold().strip()
    today = datetime.now(timezone.utc).date()
    if 'visitor' in q and ('how many' in q or 'count' in q):
        if 'last tuesday' in q:
            days = (today.weekday() - 1) % 7 or 7
            day = today - timedelta(days=days)
        elif 'yesterday' in q:
            day = today - timedelta(days=1)
        elif 'today' in q:
            day = today
        else:
            return None
        return 'visitors', (day,), {'from': str(day), 'to': str(day)}
    if ('least' in q or 'fewest' in q) and ('scan' in q):
        start = today.replace(day=1) if 'this month' in q else today - timedelta(days=29)
        end = today + timedelta(days=1)
        kind = '%painting%' if 'painting' in q else '%'
        return 'least_scanned', (start, end, kind), {'from': str(start), 'to': str(today)}
    if ('failed' in q or 'unanswered' in q or 'refused' in q) and 'question' in q:
        start = today - timedelta(days=1) if 'yesterday' in q else today
        end = start + timedelta(days=1)
        return 'failed', (start, end), {'from': str(start), 'to': str(start)}
    if ('what did people ask' in q or 'questions about' in q) and ('about' in q):
        matches = [a for a in catalog if a['id'].casefold() in q or a['title'].casefold() in q]
        if len(matches) != 1:
            return None
        start, end = date_window('30d')
        return 'questions_about', (matches[0]['id'], start, end), {'from': str(start.date()), 'to': str((end - timedelta(days=1)).date())}
    return None


class DashboardQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@router.post('/ask')
async def ask_dashboard(body: DashboardQuestion, request: Request):
    actor = access.require(request, 'MANAGER')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT id,title FROM artifact_catalog')
            catalog = rows(cur)
    finally:
        con.close()
    plan = _ask_plan(body.question, catalog)
    if not plan:
        result = {'answer': 'The available dashboard data cannot answer that question.',
                  'query': None, 'parameters': [], 'rows': [], 'date_range': None}
        access.audit('dashboard_question', None, 'unanswerable', actor, {'question': redact_text(body.question)})
        return result
    intent, params, date_range = plan
    sql = validate_query(TEMPLATES[intent])
    if not config.MYSQL_READONLY_PASSWORD or config.MYSQL_READONLY_PASSWORD.startswith('replace-'):
        raise HTTPException(503, 'Dashboard question account is not configured')
    def read():
        connection = mysql_connection(host=config.MYSQL_HOST, port=config.MYSQL_PORT, database=config.MYSQL_DB,
                                      user=config.MYSQL_READONLY_USER, password=config.MYSQL_READONLY_PASSWORD,
                                      timeout=2)
        try:
            with connection.cursor() as cur:
                cur.execute('SET SESSION MAX_EXECUTION_TIME=1500')
                cur.execute(sql, params)
                return rows(cur)
        finally:
            connection.close()
    try:
        result_rows = await asyncio.wait_for(asyncio.to_thread(read), timeout=3)
    except Exception:
        raise HTTPException(503, 'Dashboard data is temporarily unavailable')
    if not result_rows and intent == 'visitors':
        answer = f'0 visitors on {date_range["from"]}.'
    elif not result_rows:
        answer = 'No matching records were found for that date range.'
    elif intent == 'visitors':
        answer = f"{int(result_rows[0]['visitors'])} visitors on {result_rows[0]['day']}."
    elif intent == 'least_scanned':
        first = result_rows[0]
        answer = f"{first['title']} ({first['id']}) had {int(first['scans'])} scans in the selected period."
    elif intent == 'questions_about':
        answer = f'{len(result_rows)} recorded questions are shown for this artifact (up to 30).'
    else:
        answer = f'{len(result_rows)} failed questions are shown (up to 30).'
    result = {'answer': answer, 'query': sql, 'parameters': [str(p) for p in params],
              'rows': result_rows, 'date_range': date_range}
    access.audit('dashboard_question', intent, principal=actor,
                 details={'question': redact_text(body.question), 'row_count': len(result_rows)})
    return result
