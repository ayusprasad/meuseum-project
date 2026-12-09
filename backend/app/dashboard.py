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


def _publication_states():
    from .db.sqlite_util import connect_db
    db_path = config.DATA / 'museum.db'
    if not db_path.is_file():
        return {}
    with connect_db(db_path, readonly=True) as db:
        rows_list = db.execute("SELECT id, publication, deleted_at FROM artifacts WHERE source='uploaded'").fetchall()
    return {ident: ('deleted' if deleted_at else publication) for ident, publication, deleted_at in rows_list}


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
                        'q.reviewed_at,COALESCE(SUM(f.rating=-1),0) AS thumbs_down,'
                        'COALESCE(SUM(f.rating=1),0) AS thumbs_up '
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
        pub_states = _publication_states()
        for item in uploads:
            ident = item.get('artifact_id')
            item['publication_state'] = pub_states.get(ident) if ident and ident.startswith('UPL-') else None
        failures = [q for q in questions if q['answer_status'] != 'answered' or
                    (q['faithfulness'] is not None and q['faithfulness'] < 72) or q['thumbs_down']]
        bands, per_artifact = defaultdict(int), defaultdict(int)
        for q in questions:
            bands[q['crag_band'] or 'unknown'] += 1
            per_artifact[q['artifact_id']] += 1
        n = len(questions)
        roamed_count = sum(bool(q['roamed']) for q in questions)
        cache_hits_count = sum(bool(q['cache_hit']) for q in questions)
        thumbs_up_count = sum(int(q.get('thumbs_up') or 0) for q in questions)
        thumbs_down_count = sum(int(q.get('thumbs_down') or 0) for q in questions)
        thumbs_total = thumbs_up_count + thumbs_down_count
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
                            'roamed': roamed_count,
                            'roamed_rate': round(100 * roamed_count / n, 1) if n else None,
                            'bands': dict(bands), 'avg_faithfulness': round(sum(values('faithfulness')) / len(values('faithfulness')), 1) if values('faithfulness') else None,
                            'avg_est_accuracy': round(sum(values('est_accuracy')) / len(values('est_accuracy')), 1) if values('est_accuracy') else None,
                            'hallucination_flags': sum((q['hallucination_flag'] or '').casefold() not in ('passed','not flagged','n/a','') for q in questions),
                            'latency_p50_ms': _percentile(values('total_ms'), .5),
                            'latency_p95_ms': _percentile(values('total_ms'), .95),
                            'cache_hits': cache_hits_count,
                            'cache_hit_rate': round(100 * cache_hits_count / n, 1) if n else None,
                            'voice': sum(q['input_mode'] == 'voice' for q in questions),
                            'text': sum(q['input_mode'] == 'text' for q in questions),
                            'thumbs_up': thumbs_up_count,
                            'thumbs_down': thumbs_down_count,
                            'thumbs_ratio': round(100 * thumbs_up_count / thumbs_total, 1) if thumbs_total else None}}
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
        last = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=2)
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
            await asyncio.sleep(.25)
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


ALLOWED_VIEWS = frozenset({
    'v_dashboard_artifacts', 'v_dashboard_visitors', 'v_dashboard_scans',
    'v_dashboard_questions', 'v_dashboard_failed', 'v_top_questions',
    'v_upload_outcomes', 'v_daily_volume', 'v_roaming_rate',
})

TEMPLATES = {
 'visitors': 'SELECT day,visitors FROM v_dashboard_visitors WHERE day=%s LIMIT 1',
 'visitors_range': 'SELECT day,visitors FROM v_dashboard_visitors WHERE day >= %s AND day < %s ORDER BY day ASC LIMIT 31',
 'least_scanned': 'SELECT a.id,a.title,a.object_type,COUNT(s.id) AS scans FROM v_dashboard_artifacts a LEFT JOIN v_dashboard_scans s ON s.artifact_id=a.id AND s.created_at >= %s AND s.created_at < %s WHERE COALESCE(a.object_type,\'\') LIKE %s GROUP BY a.id,a.title,a.object_type ORDER BY scans ASC,a.title ASC LIMIT 10',
 'questions_about': 'SELECT created_at,artifact_id,question,answer_status FROM v_dashboard_questions WHERE artifact_id=%s AND created_at >= %s AND created_at < %s ORDER BY created_at DESC LIMIT 30',
 'failed': 'SELECT created_at,artifact_id,question,answer_status,faithfulness,crag_band FROM v_dashboard_failed WHERE created_at >= %s AND created_at < %s ORDER BY created_at DESC LIMIT 30',
 'top_questions': 'SELECT question,asked_count,last_asked_at FROM v_top_questions ORDER BY asked_count DESC LIMIT 20',
 'upload_outcomes': 'SELECT status,file_count,ROUND(avg_duration_ms,1) AS avg_duration_ms FROM v_upload_outcomes ORDER BY file_count DESC LIMIT 20',
}

_FORBIDDEN_SQL = re.compile(
    r';|--|/\*|\*/|#|\b(?:DROP|UPDATE|DELETE|INSERT|ALTER|CREATE|TRUNCATE|REPLACE|GRANT|REVOKE|EXEC|CALL|INTO|UNION|SLEEP|BENCHMARK|LOAD_FILE)\b',
    re.I,
)
_WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
_OBJECT_TYPES = ('painting', 'sculpture', 'ceramic', 'vessel', 'textile', 'bronze', 'portrait', 'manuscript')


def validate_query(sql):
    """Enforce single-statement SELECT over allowlisted views with LIMIT and reviewed template check."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError('Empty dashboard query')
    if _FORBIDDEN_SQL.search(sql):
        raise ValueError('Forbidden SQL keyword, comment, or stacked statement')
    if not re.match(r'^\s*SELECT\s+', sql, re.I):
        raise ValueError('Only SELECT queries are allowed')
    limit_match = re.search(r'\bLIMIT\s+(\d+)\s*$', sql, re.I)
    if not limit_match or not 1 <= int(limit_match.group(1)) <= 100:
        raise ValueError('Dashboard query must include a bounded LIMIT (1-100)')
    tables = re.findall(r'\b(?:FROM|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_]*)', sql, re.I)
    if not tables or any(table.lower() not in ALLOWED_VIEWS for table in tables):
        raise ValueError('Dashboard query references a non-allowlisted table or view')
    if sql not in TEMPLATES.values():
        raise ValueError('Dashboard query is not on the approved view/column allowlist')
    return sql


def _ask_plan(question, catalog):
    if _FORBIDDEN_SQL.search(question):
        return None
    q = question.casefold().strip()
    today = datetime.now(timezone.utc).date()
    if 'visitor' in q and ('how many' in q or 'count' in q or 'total' in q):
        for idx, day_name in enumerate(_WEEKDAYS):
            if f'last {day_name}' in q:
                days = (today.weekday() - idx) % 7 or 7
                day = today - timedelta(days=days)
                return 'visitors', (day,), {'from': str(day), 'to': str(day)}
        if 'yesterday' in q:
            day = today - timedelta(days=1)
            return 'visitors', (day,), {'from': str(day), 'to': str(day)}
        if 'today' in q:
            return 'visitors', (today,), {'from': str(today), 'to': str(today)}
        if '7 day' in q or 'last week' in q or 'this week' in q:
            start, end = date_window('7d')
            return 'visitors_range', (start.date(), end.date()), {'from': str(start.date()), 'to': str((end - timedelta(days=1)).date())}
        if '30 day' in q or 'this month' in q:
            start = today.replace(day=1) if 'this month' in q else today - timedelta(days=29)
            end = today + timedelta(days=1)
            return 'visitors_range', (start, end), {'from': str(start), 'to': str(today)}
        return None
    if ('least' in q or 'fewest' in q or 'unattended' in q) and ('scan' in q or 'visit' in q):
        start = today.replace(day=1) if 'this month' in q else today - timedelta(days=29)
        end = today + timedelta(days=1)
        matched_type = next((kind for kind in _OBJECT_TYPES if kind in q), None)
        kind = f'%{matched_type}%' if matched_type else '%'
        return 'least_scanned', (start, end, kind), {'from': str(start), 'to': str(today)}
    if ('failed' in q or 'unanswered' in q or 'refused' in q) and 'question' in q:
        if 'yesterday' in q:
            start = today - timedelta(days=1)
            end = start + timedelta(days=1)
        elif '7 day' in q or 'this week' in q:
            start_dt, end_dt = date_window('7d')
            start, end = start_dt.date(), end_dt.date()
        elif '30 day' in q or 'this month' in q:
            start = today.replace(day=1) if 'this month' in q else today - timedelta(days=29)
            end = today + timedelta(days=1)
        else:
            start, end = today, today + timedelta(days=1)
        return 'failed', (start, end), {'from': str(start), 'to': str(end - timedelta(days=1))}
    if (('what did' in q and 'ask' in q) or 'questions about' in q) and 'about' in q:
        matches = [a for a in catalog if a['id'].casefold() in q or a['title'].casefold() in q]
        if len(matches) != 1:
            return None
        start, end = date_window('30d')
        return 'questions_about', (matches[0]['id'], start, end), {'from': str(start.date()), 'to': str((end - timedelta(days=1)).date())}
    if ('most asked' in q or 'top question' in q or 'popular question' in q):
        return 'top_questions', (), {'from': 'all-time', 'to': str(today)}
    if 'upload' in q and ('outcome' in q or 'status' in q or 'how many' in q):
        return 'upload_outcomes', (), {'from': 'all-time', 'to': str(today)}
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
        access.audit('dashboard_question', None, 'unanswerable', actor,
                     {'question': redact_text(body.question), 'answer': result['answer']})
        return result
    intent, params, date_range = plan
    sql = validate_query(TEMPLATES[intent])
    if not config.MYSQL_READONLY_PASSWORD or config.MYSQL_READONLY_PASSWORD.startswith('replace-'):
        access.audit('dashboard_question', intent, 'unavailable', actor,
                     {'question': redact_text(body.question), 'reason': 'readonly_not_configured'})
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
        access.audit('dashboard_question', intent, 'unavailable', actor,
                     {'question': redact_text(body.question), 'reason': 'readonly_query_unavailable'})
        raise HTTPException(503, 'Dashboard data is temporarily unavailable')
    if not result_rows and intent in ('visitors', 'visitors_range'):
        answer = f'0 visitors on {date_range["from"]}.' if date_range['from'] == date_range['to'] else f'0 visitors between {date_range["from"]} and {date_range["to"]}.'
    elif not result_rows:
        answer = 'No matching records were found for that date range.'
    elif intent == 'visitors':
        answer = f"{int(result_rows[0]['visitors'])} visitors on {result_rows[0]['day']}."
    elif intent == 'visitors_range':
        total = sum(int(row['visitors']) for row in result_rows)
        answer = f"{total} daily visitor sessions recorded from {date_range['from']} to {date_range['to']}."
    elif intent == 'least_scanned':
        first = result_rows[0]
        answer = f"{first['title']} ({first['id']}) had {int(first['scans'])} scans in the selected period."
    elif intent == 'questions_about':
        answer = f'{len(result_rows)} recorded questions are shown for this artifact (up to 30).'
    elif intent == 'top_questions':
        first = result_rows[0]
        answer = f"Top question ({int(first['asked_count'])} times): {first['question']}"
    elif intent == 'upload_outcomes':
        summary = ', '.join(f"{row['status']}: {int(row['file_count'])}" for row in result_rows)
        answer = f'Upload outcomes from SQL: {summary}.'
    else:
        answer = f'{len(result_rows)} failed questions are shown (up to 30).'
    result = {'answer': answer, 'query': sql, 'parameters': [str(p) for p in params],
              'rows': result_rows, 'date_range': date_range}
    access.audit('dashboard_question', intent, principal=actor,
                 details={'question': redact_text(body.question), 'row_count': len(result_rows),
                          'date_range': date_range, 'answer': redact_text(answer)[:300]})
    return result
