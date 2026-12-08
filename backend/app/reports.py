"""Visitor problem reports, manager inbox and opt-in SMTP outbox."""
from __future__ import annotations

import asyncio
import io
import re
import smtplib
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from PIL import Image, UnidentifiedImageError

from . import access, config
from .qa_logging import configured_connection, session_hash, utc_now_sql

router = APIRouter(prefix='/api')
_report_limits = defaultdict(deque)
CATEGORIES = {'incorrect_answer', 'broken_qr', 'accessibility', 'upload', 'other'}


@router.post('/reports', status_code=202)
async def submit_report(request: Request, category: str = Form(...), message: str = Form(...),
                        name: str = Form(''), email: str = Form(''), page_url: str = Form(''),
                        screenshot: UploadFile | None = File(None)):
    if category not in CATEGORIES or not 10 <= len(message.strip()) <= 4000 or len(name) > 160 or len(email) > 255 or len(page_url) > 500:
        raise HTTPException(422, 'Please check the report details')
    if email and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        raise HTTPException(422, 'Enter a valid email or leave it blank')
    visitor = request.state.visitor_session
    now = asyncio.get_running_loop().time()
    events = _report_limits[visitor]
    while events and events[0] < now - 3600:
        events.popleft()
    if len(events) >= 5:
        raise HTTPException(429, 'Please wait before sending another report')
    events.append(now)
    file_name = None
    if screenshot is not None:
        raw = await screenshot.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024 or not raw:
            raise HTTPException(413, 'Screenshot must be under 2 MB')
        try:
            picture = Image.open(io.BytesIO(raw))
            picture.load()
            if picture.width * picture.height > 5_000_000 or picture.format not in ('PNG', 'JPEG', 'WEBP'):
                raise ValueError('Screenshot is too large or unsupported')
            picture = picture.convert('RGB')
            folder = config.DATA / 'report_screenshots'
            folder.mkdir(parents=True, exist_ok=True)
            file_name = uuid.uuid4().hex + '.jpg'
            picture.save(folder / file_name, format='JPEG', quality=82)
        except (UnidentifiedImageError, OSError, ValueError):
            raise HTTPException(415, 'Please choose a PNG, JPEG or WebP screenshot')
        finally:
            await screenshot.close()
    who = getattr(request.state, 'principal', {}) or {}
    ident = uuid.uuid4().hex
    logger = __import__('backend.app.main', fromlist=['state']).state.get('qa_logger')
    if logger is None:
        raise HTTPException(503, 'Reports are temporarily unavailable')
    accepted = logger.enqueue_report({'id': ident, 'created_at': utc_now_sql(),
        'user_id': who.get('id'), 'session_hash': session_hash(visitor, config.MYSQL_SESSION_SALT),
        'name': name.strip() or None, 'email': email.strip() or None, 'category': category,
        'message': message.strip(), 'page_url': page_url.strip() or None, 'screenshot_path': file_name})
    if not accepted:
        raise HTTPException(503, 'Report could not be saved. Please retry')
    return {'id': ident, 'accepted': True}


def _rows(cur):
    names = [column[0] for column in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


@router.get('/manager/reports')
async def list_reports(request: Request):
    access.require(request, 'MANAGER')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT id,created_at,name,email,category,message,page_url,screenshot_path,status,'
                        'assigned_to,resolution_note FROM problem_reports ORDER BY created_at DESC LIMIT 300')
            return {'items': _rows(cur)}
    finally:
        con.close()


class ReportChange(BaseModel):
    status: str
    resolution_note: str = Field(default='', max_length=4000)
    assigned_to: int | None = None
    reply: bool = False


@router.patch('/manager/reports/{ident}')
async def change_report(ident: str, body: ReportChange, request: Request):
    actor = access.require(request, 'MANAGER')
    if body.status not in ('new', 'in_progress', 'resolved') or not re.fullmatch(r'[0-9a-f]{32}', ident):
        raise HTTPException(422, 'Invalid report update')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT email FROM problem_reports WHERE id=%s', (ident,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, 'Report not found')
            cur.execute('UPDATE problem_reports SET status=%s,resolution_note=%s,assigned_to=%s WHERE id=%s',
                        (body.status, body.resolution_note.strip() or None, body.assigned_to, ident))
            if body.reply and row[0] and body.resolution_note.strip() and _mail_configured():
                cur.execute('INSERT INTO email_outbox(id,report_id,recipient,subject,body,created_at,next_attempt_at) '
                            'VALUES (%s,%s,%s,%s,%s,%s,%s)',
                            (uuid.uuid4().hex, ident, row[0], 'Museum guide report update',
                             body.resolution_note.strip(), utc_now_sql(), utc_now_sql()))
        con.commit()
        access.audit('report_update', ident, principal=actor, details={'status': body.status, 'reply': body.reply})
        return {'ok': True, 'email_queued': bool(body.reply and row[0] and _mail_configured())}
    finally:
        con.close()


@router.get('/manager/reports/{ident}/screenshot')
async def report_screenshot(ident: str, request: Request):
    access.require(request, 'MANAGER')
    if not re.fullmatch(r'[0-9a-f]{32}', ident):
        raise HTTPException(404, 'Screenshot unavailable')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT screenshot_path FROM problem_reports WHERE id=%s', (ident,))
            row = cur.fetchone()
    finally:
        con.close()
    if not row or not row[0] or not re.fullmatch(r'[0-9a-f]{32}\.jpg', row[0]):
        raise HTTPException(404, 'Screenshot unavailable')
    target = config.DATA / 'report_screenshots' / row[0]
    if not target.is_file():
        raise HTTPException(404, 'Screenshot unavailable')
    return FileResponse(target, media_type='image/jpeg', headers={'Cache-Control': 'private, no-store'})


def _mail_configured():
    return config.SMTP_ENABLED and all((config.SMTP_HOST, config.SMTP_USER, config.SMTP_PASSWORD,
                                        config.SMTP_FROM, config.MANAGER_NOTIFY_EMAIL))


def _deliver_once():
    if not _mail_configured():
        return
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT id,recipient,subject,body,attempts FROM email_outbox '
                        'WHERE delivered_at IS NULL AND next_attempt_at <= %s ORDER BY created_at LIMIT 5',
                        (utc_now_sql(),))
            pending = cur.fetchall()
            for ident, recipient, subject, body, attempts in pending:
                message = EmailMessage()
                message['From'], message['To'], message['Subject'] = config.SMTP_FROM, recipient, subject
                message.set_content(body)
                try:
                    if config.SMTP_PORT == 465:
                        with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=8) as smtp:
                            smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
                            smtp.send_message(message)
                    else:
                        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=8) as smtp:
                            smtp.starttls()
                            smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
                            smtp.send_message(message)
                    cur.execute('UPDATE email_outbox SET delivered_at=%s,attempts=attempts+1 WHERE id=%s',
                                (utc_now_sql(), ident))
                except Exception:
                    delay = min(3600, 30 * 2 ** min(int(attempts), 7))
                    cur.execute('UPDATE email_outbox SET attempts=attempts+1,next_attempt_at=%s WHERE id=%s',
                                ((datetime.now(timezone.utc) + timedelta(seconds=delay)).replace(tzinfo=None), ident))
            con.commit()
    finally:
        con.close()


async def outbox_worker():
    while True:
        try:
            await asyncio.to_thread(_deliver_once)
        except Exception:
            pass  # SMTP and MySQL outages never break visitor requests.
        await asyncio.sleep(15)
