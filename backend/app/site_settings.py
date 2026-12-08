"""Audited non-secret site settings stored in local MySQL."""
from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from . import access, config
from .qa_logging import configured_connection, utc_now_sql

router = APIRouter(prefix='/api')
PRESETS = {'low': (.995, .95), 'medium': (.985, .90), 'high': (.95, .80)}


def defaults():
    return {'museum_name': 'Museum Guide', 'qr_base_url': config.UPLOAD_QR_BASE_URL,
            'upload_limit_mb': config.UPLOAD_MAX_MB, 'duplicate_sensitivity': 'medium',
            'retention_days': config.MYSQL_LOG_RETENTION_DAYS,
            'notification_email': config.MANAGER_NOTIFY_EMAIL}


def current():
    values = defaults()
    if not config.MYSQL_ENABLED:
        return values
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT name,value_text FROM settings')
            for key, value in cur.fetchall():
                if key in values:
                    values[key] = int(value) if key in ('upload_limit_mb', 'retention_days') else value
        return values
    finally:
        con.close()


def apply_runtime(values):
    config.UPLOAD_MAX_MB = int(values['upload_limit_mb'])
    config.MYSQL_LOG_RETENTION_DAYS = int(values['retention_days'])
    config.UPLOAD_QR_BASE_URL = values['qr_base_url']
    config.MANAGER_NOTIFY_EMAIL = values['notification_email']
    config.DUP_SIM_THRESHOLD, config.DUP_CHUNK_OVERLAP = PRESETS[values['duplicate_sensitivity']]


class SettingsInput(BaseModel):
    museum_name: str
    qr_base_url: str
    upload_limit_mb: int
    duplicate_sensitivity: str
    retention_days: int
    notification_email: str = ''


def validate(values):
    if not 2 <= len(values['museum_name'].strip()) <= 100:
        raise HTTPException(422, 'Museum name must be 2 to 100 characters')
    origin = urlsplit(values['qr_base_url'])
    if origin.scheme not in ('http','https') or not origin.hostname or origin.username or origin.password or origin.path not in ('','/'):
        raise HTTPException(422, 'Enter a valid QR base URL')
    if origin.scheme == 'http' and origin.hostname not in ('localhost','127.0.0.1'):
        raise HTTPException(422, 'Use HTTPS for non-local QR links')
    if not 1 <= values['upload_limit_mb'] <= 100 or not 30 <= values['retention_days'] <= 3650:
        raise HTTPException(422, 'Upload or retention limit is out of range')
    if values['duplicate_sensitivity'] not in PRESETS:
        raise HTTPException(422, 'Choose low, medium or high duplicate sensitivity')
    if values['notification_email'] and ('@' not in values['notification_email'] or len(values['notification_email']) > 255):
        raise HTTPException(422, 'Enter a valid notification email')


@router.get('/site-settings')
async def public_settings():
    values = current()
    return {'museum_name': values['museum_name']}


@router.get('/manager/settings')
async def get_settings(request: Request):
    access.require(request, 'MANAGER')
    return current()


@router.patch('/manager/settings')
async def set_settings(body: SettingsInput, request: Request):
    actor = access.require(request, 'MANAGER')
    values = body.model_dump()
    validate(values)
    con = configured_connection()
    try:
        with con.cursor() as cur:
            for key, value in values.items():
                cur.execute('INSERT INTO settings(name,value_text,updated_at,updated_by) VALUES (%s,%s,%s,%s) '
                            'ON DUPLICATE KEY UPDATE value_text=VALUES(value_text),updated_at=VALUES(updated_at),updated_by=VALUES(updated_by)',
                            (key, str(value), utc_now_sql(), actor['id']))
        con.commit()
    finally:
        con.close()
    apply_runtime(values)
    access.audit('settings_change', 'site', principal=actor,
                 details={'changed': list(values)})
    return values
