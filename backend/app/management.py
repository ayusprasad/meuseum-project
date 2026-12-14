"""Manager and curator operations over the existing upload catalog (SQLAlchemy Core)."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, insert, select, update

from . import access, config
from .db import mysql as mysql_db

router = APIRouter(prefix='/api')


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def public_user(row):
    return {key: row.get(key) for key in ('id', 'username', 'display_name', 'email', 'role', 'is_active',
                                          'must_change_password', 'created_at', 'last_login_at', 'failed_logins', 'locked_until')}


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    display_name: str = Field(min_length=1, max_length=160)
    email: str | None = Field(default=None, max_length=255)
    password: str
    role: str = 'CURATOR'


class UserChange(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    display_name: str | None = Field(default=None, max_length=160)
    password: str | None = None


@router.get('/manager/users')
async def list_users(request: Request):
    access.require(request, 'MANAGER')
    u, a = mysql_db.users, mysql_db.audit_log
    with mysql_db.rw_connection() as conn:
        user_rows = conn.execute(
            select(
                u.c.id, u.c.username, u.c.display_name, u.c.email, u.c.role, u.c.is_active,
                u.c.must_change_password, u.c.created_at, u.c.last_login_at, u.c.failed_logins, u.c.locked_until,
            ).order_by(desc(u.c.created_at)).limit(500)
        ).mappings().all()
        items = [public_user(dict(r)) for r in user_rows]
        recent_logins = [
            dict(r) for r in conn.execute(
                select(
                    a.c.id, a.c.created_at, a.c.user_id, a.c.role, a.c.target, a.c.result, u.c.display_name,
                )
                .select_from(a.outerjoin(u, u.c.id == a.c.user_id))
                .where(a.c.action == 'login')
                .order_by(desc(a.c.created_at))
                .limit(50)
            ).mappings().all()
        ]
    return {'items': items, 'recent_logins': recent_logins}


@router.post('/manager/users')
async def create_user(body: UserCreate, request: Request):
    actor = access.require(request, 'MANAGER')
    if body.role not in access.ROLES or not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_.-]{2,79}', body.username):
        raise HTTPException(422, 'Invalid user role or username')
    password_hash = access.hash_password(body.password)
    force_change = bool(config.PASSWORD_FORCE_CHANGE)
    u = mysql_db.users
    username = body.username.casefold()
    with mysql_db.rw_connection() as conn:
        exists = conn.execute(select(u.c.id).where(u.c.username == username)).first()
        if exists:
            raise HTTPException(409, 'Username already exists')
        res = conn.execute(
            insert(u).values(
                username=username,
                display_name=body.display_name.strip(),
                email=body.email or None,
                password_hash=password_hash,
                role=body.role,
                is_active=True,
                must_change_password=force_change,
                created_at=_now(),
            )
        )
        ident = res.lastrowid
    access.audit('user_create', username, principal=actor, details={'role': body.role})
    return {'id': ident, 'username': username, 'role': body.role, 'must_change_password': force_change}


@router.patch('/manager/users/{ident}')
async def change_user(ident: int, body: UserChange, request: Request):
    actor = access.require(request, 'MANAGER')
    if body.role is not None and body.role not in access.ROLES:
        raise HTTPException(422, 'Invalid role')
    if body.display_name is not None and not body.display_name.strip():
        raise HTTPException(422, 'Display name required')
    u, s = mysql_db.users, mysql_db.user_sessions
    with mysql_db.rw_connection() as conn:
        found = conn.execute(
            select(u.c.username, u.c.role, u.c.is_active).where(u.c.id == ident).with_for_update()
        ).first()
        if not found:
            raise HTTPException(404, 'User not found')
        if ident == actor['id'] and (body.is_active is False or body.role not in (None, 'MANAGER')):
            raise HTTPException(409, 'You cannot remove your own manager access')
        values = {}
        if body.role is not None:
            values['role'] = body.role
        if body.is_active is not None:
            values['is_active'] = body.is_active
        if body.display_name is not None:
            values['display_name'] = body.display_name.strip()
        if body.password is not None:
            values['password_hash'] = access.hash_password(body.password)
            values['must_change_password'] = bool(config.PASSWORD_FORCE_CHANGE)
        if values:
            conn.execute(update(u).where(u.c.id == ident).values(**values))
            if body.is_active is False or body.password is not None or body.role is not None:
                conn.execute(delete(s).where(s.c.user_id == ident))
                conn.execute(delete(mysql_db.password_recovery_codes).where(
                    mysql_db.password_recovery_codes.c.user_id == ident))
    access.audit('user_change', str(ident), principal=actor,
                 details={'role': body.role, 'is_active': body.is_active,
                          'password_reset': body.password is not None})
    return {'ok': True}


@router.post('/manager/users/{ident}/recovery-code')
async def create_recovery_code(ident: int, request: Request):
    actor = access.require(request, 'MANAGER')
    if actor.get('id') is None:
        raise HTTPException(403, 'Sign in as a manager to issue a recovery code')
    code = access.issue_recovery_code(ident, actor['id'])
    access.audit('password_recovery_issued', str(ident), principal=actor)
    return {'code': code, 'expires_in_minutes': 15}


@router.get('/curator/uploads')
async def curator_uploads(request: Request):
    actor = access.require(request, 'CURATOR')
    l, u = mysql_db.upload_log, mysql_db.users
    stmt = (
        select(
            l.c.id, l.c.created_at, l.c.filename, l.c.artifact_id, l.c.status, l.c.reason,
            l.c.similarity, l.c.duration_ms, l.c.user_id, u.c.display_name.label('uploader'),
        )
        .select_from(l.outerjoin(u, u.c.id == l.c.user_id))
        .order_by(desc(l.c.created_at))
        .limit(500)
    )
    if actor['role'] != 'MANAGER':
        stmt = stmt.where(l.c.user_id == actor['id'])
    with mysql_db.rw_connection() as conn:
        items = [dict(r) for r in conn.execute(stmt).mappings().all()]
    from .dashboard import _publication_states
    pub_states = _publication_states()
    for item in items:
        ident = item.get('artifact_id')
        item['publication_state'] = pub_states.get(ident) if ident and ident.startswith('UPL-') else None
    return {'items': items}


def _owned_upload(ident, actor):
    if actor.get('role') == 'MANAGER':
        from .db.sqlite_util import connect_db
        with connect_db(config.DATA / 'museum.db', readonly=True) as db:
            exists = db.execute("SELECT 1 FROM artifacts WHERE id=? AND source='uploaded'", (ident,)).fetchone()
        if not exists:
            raise HTTPException(404, 'Upload not found')
        return
    l = mysql_db.upload_log
    with mysql_db.rw_connection() as conn:
        row = conn.execute(
            select(l.c.user_id)
            .where(l.c.artifact_id == ident, l.c.status.in_(('UNIQUE', 'added')))
            .order_by(l.c.created_at.asc())
            .limit(1)
        ).first()
        if not row or row[0] != actor['id']:
            raise HTTPException(404, 'Upload not found')


@router.post('/curator/uploads/{ident}/{action}')
async def manage_upload(ident: str, action: str, request: Request):
    actor = access.require(request, 'CURATOR')
    if not re.fullmatch(r'UPL-\d+', ident) or action not in ('approve', 'restore', 'unpublish', 'delete'):
        raise HTTPException(422, 'Invalid upload action')
    if actor['role'] != 'MANAGER' and action not in ('unpublish', 'delete'):
        raise HTTPException(403, 'Only a manager can approve or restore')
    _owned_upload(ident, actor)
    from ingest.manage import manage_artifact
    from . import main
    try:
        result = await asyncio.to_thread(manage_artifact, ident, action, config.DATA)
    except ValueError:
        raise HTTPException(404, 'Upload not found')
    await main._apply_catalog_transition(ident, action)
    access.audit('upload_' + action, ident, principal=actor)
    result['publication'] = 'published' if action in ('approve', 'restore') else 'unpublished'
    return result


@router.get('/curator/uploads/{ident}/pdf')
async def download_upload(ident: str, request: Request):
    actor = access.require(request, 'CURATOR')
    if not re.fullmatch(r'UPL-\d+', ident):
        raise HTTPException(404, 'Upload not found')
    _owned_upload(ident, actor)
    from .db.sqlite_util import connect_db
    with connect_db(config.DATA / 'museum.db', readonly=True) as db:
        row = db.execute("SELECT pdf FROM artifacts WHERE id=? AND source='uploaded'", (ident,)).fetchone()
    if not row:
        raise HTTPException(404, 'Upload not found')
    base = (config.DATA / 'documents').resolve()
    target = (base / row[0]).resolve()
    if target.parent != base or not target.is_file() or target.suffix.lower() != '.pdf':
        raise HTTPException(404, 'PDF unavailable')
    return FileResponse(target, media_type='application/pdf', filename=target.name)
