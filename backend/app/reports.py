"""Visitor problem reports, manager inbox and opt-in SMTP outbox (SQLAlchemy Core)."""
from __future__ import annotations

import asyncio
import io
import re
import smtplib
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from PIL import Image, UnidentifiedImageError
from sqlalchemy import desc, insert, select, update

from . import access, config
from .db import mysql as mysql_db
from .qa_logging import session_hash, utc_now_sql

router = APIRouter(prefix='/api')
_report_limits = defaultdict(deque)
CATEGORIES = {'incorrect_answer', 'broken_qr', 'accessibility', 'upload', 'other'}


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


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


@router.get('/manager/reports')
async def list_reports(request: Request):
    access.require(request, 'MANAGER')
    r = mysql_db.problem_reports
    with mysql_db.rw_connection() as conn:
        rows = conn.execute(
            select(
                r.c.id, r.c.created_at, r.c.name, r.c.email, r.c.category, r.c.message,
                r.c.page_url, r.c.screenshot_path, r.c.status, r.c.assigned_to, r.c.resolution_note,
            ).order_by(desc(r.c.created_at)).limit(300)
        ).mappings().all()
        return {'items': [dict(row) for row in rows]}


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
    r, ob = mysql_db.problem_reports, mysql_db.email_outbox
    now = _now()
    note_clean = body.resolution_note.strip()
    with mysql_db.rw_connection() as conn:
        row = conn.execute(select(r.c.email).where(r.c.id == ident)).first()
        if not row:
            raise HTTPException(404, 'Report not found')
        recipient = row[0]
        conn.execute(
            update(r)
            .where(r.c.id == ident)
            .values(status=body.status, resolution_note=note_clean or None, assigned_to=body.assigned_to)
        )
        queued = bool(body.reply and recipient and note_clean and _mail_configured())
        if queued:
            conn.execute(
                insert(ob).values(
                    id=uuid.uuid4().hex,
                    report_id=ident,
                    recipient=recipient,
                    subject='Museum guide report update',
                    body=note_clean,
                    created_at=now,
                    attempts=0,
                    next_attempt_at=now,
                )
            )
    access.audit('report_update', ident, principal=actor, details={'status': body.status, 'reply': body.reply})
    return {'ok': True, 'email_queued': queued}


@router.get('/manager/reports/{ident}/screenshot')
async def report_screenshot(ident: str, request: Request):
    access.require(request, 'MANAGER')
    if not re.fullmatch(r'[0-9a-f]{32}', ident):
        raise HTTPException(404, 'Screenshot unavailable')
    r = mysql_db.problem_reports
    with mysql_db.rw_connection() as conn:
        row = conn.execute(select(r.c.screenshot_path).where(r.c.id == ident)).first()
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
    ob = mysql_db.email_outbox
    now = _now()
    with mysql_db.rw_connection() as conn:
        pending = conn.execute(
            select(ob.c.id, ob.c.recipient, ob.c.subject, ob.c.body, ob.c.attempts)
            .where(ob.c.delivered_at.is_(None), ob.c.next_attempt_at <= now)
            .order_by(ob.c.created_at)
            .limit(5)
        ).all()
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
                conn.execute(
                    update(ob).where(ob.c.id == ident).values(delivered_at=_now(), attempts=int(attempts) + 1)
                )
            except Exception:
                delay = min(3600, 30 * 2 ** min(int(attempts), 7))
                conn.execute(
                    update(ob)
                    .where(ob.c.id == ident)
                    .values(attempts=int(attempts) + 1, next_attempt_at=_now() + timedelta(seconds=delay))
                )


async def outbox_worker():
    while True:
        try:
            await asyncio.to_thread(_deliver_once)
        except Exception:
            pass  # SMTP and MySQL outages never break visitor requests.
        await asyncio.sleep(15)
