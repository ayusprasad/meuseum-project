"""Manager and curator operations over the existing upload catalog."""
from __future__ import annotations

import asyncio
import re
import secrets
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import access, config
from .qa_logging import configured_connection, utc_now_sql

router = APIRouter(prefix='/api')


def rows(cur):
    names = [col[0] for col in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def public_user(row):
    return {key: row.get(key) for key in ('id', 'username', 'display_name', 'email', 'role', 'is_active',
                                          'must_change_password', 'created_at', 'last_login_at', 'failed_logins', 'locked_until')}


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    display_name: str = Field(min_length=1, max_length=160)
    email: str | None = Field(default=None, max_length=255)
    password: str = Field(min_length=12, max_length=256)
    role: str = 'CURATOR'


class UserChange(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    display_name: str | None = Field(default=None, max_length=160)
    password: str | None = Field(default=None, min_length=12, max_length=256)


@router.get('/manager/users')
async def list_users(request: Request):
    access.require(request, 'MANAGER')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT id,username,display_name,email,role,is_active,must_change_password,created_at,'
                        'last_login_at,failed_logins,locked_until FROM users ORDER BY created_at DESC LIMIT 500')
            items = [public_user(row) for row in rows(cur)]
            cur.execute("SELECT a.id,a.created_at,a.user_id,a.role,a.target,a.result,u.display_name "
                        "FROM audit_log a LEFT JOIN users u ON u.id=a.user_id "
                        "WHERE a.action='login' ORDER BY a.created_at DESC LIMIT 50")
            recent_logins = rows(cur)
            return {'items': items, 'recent_logins': recent_logins}
    finally:
        con.close()


@router.post('/manager/users')
async def create_user(body: UserCreate, request: Request):
    actor = access.require(request, 'MANAGER')
    if body.role not in access.ROLES or not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_.-]{2,79}', body.username):
        raise HTTPException(422, 'Invalid user role or username')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT id FROM users WHERE username=%s', (body.username.casefold(),))
            if cur.fetchone():
                raise HTTPException(409, 'Username already exists')
            cur.execute('INSERT INTO users(username,display_name,email,password_hash,role,is_active,'
                        'must_change_password,created_at) VALUES (%s,%s,%s,%s,%s,TRUE,TRUE,%s)',
                        (body.username.casefold(), body.display_name.strip(), body.email or None,
                         access.passwords.hash(body.password), body.role, utc_now_sql()))
            ident = cur.lastrowid
        con.commit()
        access.audit('user_create', body.username.casefold(), principal=actor, details={'role': body.role})
        return {'id': ident, 'username': body.username.casefold(), 'role': body.role, 'must_change_password': True}
    finally:
        con.close()


@router.patch('/manager/users/{ident}')
async def change_user(ident: int, body: UserChange, request: Request):
    actor = access.require(request, 'MANAGER')
    if body.role is not None and body.role not in access.ROLES:
        raise HTTPException(422, 'Invalid role')
    if body.display_name is not None and not body.display_name.strip():
        raise HTTPException(422, 'Display name required')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT username,role,is_active FROM users WHERE id=%s FOR UPDATE', (ident,))
            found = cur.fetchone()
            if not found:
                raise HTTPException(404, 'User not found')
            if ident == actor['id'] and (body.is_active is False or body.role not in (None, 'MANAGER')):
                raise HTTPException(409, 'You cannot remove your own manager access')
            updates, args = [], []
            if body.role is not None:
                updates.append('role=%s'); args.append(body.role)
            if body.is_active is not None:
                updates.append('is_active=%s'); args.append(body.is_active)
            if body.display_name is not None:
                updates.append('display_name=%s'); args.append(body.display_name.strip())
            if body.password is not None:
                updates += ['password_hash=%s', 'must_change_password=TRUE']
                args.append(access.passwords.hash(body.password))
            if updates:
                cur.execute('UPDATE users SET ' + ','.join(updates) + ' WHERE id=%s', (*args, ident))
                if body.is_active is False or body.password is not None or body.role is not None:
                    cur.execute('DELETE FROM user_sessions WHERE user_id=%s', (ident,))
        con.commit()
        access.audit('user_change', str(ident), principal=actor,
                     details={'role': body.role, 'is_active': body.is_active,
                              'password_reset': body.password is not None})
        return {'ok': True}
    finally:
        con.close()


@router.get('/curator/uploads')
async def curator_uploads(request: Request):
    actor = access.require(request, 'CURATOR')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            base = ('SELECT l.id,l.created_at,l.filename,l.artifact_id,l.status,l.reason,l.similarity,'
                    'l.duration_ms,l.user_id,u.display_name AS uploader FROM upload_log l '
                    'LEFT JOIN users u ON u.id=l.user_id ')
            if actor['role'] == 'MANAGER':
                cur.execute(base + 'ORDER BY l.created_at DESC LIMIT 500')
            else:
                cur.execute(base + 'WHERE l.user_id=%s ORDER BY l.created_at DESC LIMIT 500', (actor['id'],))
            items = rows(cur)
        from .dashboard import _publication_states
        pub_states = _publication_states()
        for item in items:
            ident = item.get('artifact_id')
            item['publication_state'] = pub_states.get(ident) if ident and ident.startswith('UPL-') else None
        return {'items': items}
    finally:
        con.close()


def _owned_upload(ident, actor):
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT user_id FROM upload_log WHERE artifact_id=%s AND status IN ('
                        "'UNIQUE','added') ORDER BY created_at ASC LIMIT 1", (ident,))
            row = cur.fetchone()
            if not row or (actor['role'] != 'MANAGER' and row[0] != actor['id']):
                raise HTTPException(404, 'Upload not found')
    finally:
        con.close()


@router.post('/curator/uploads/{ident}/{action}')
async def manage_upload(ident: str, action: str, request: Request):
    actor = access.require(request, 'CURATOR')
    if not re.fullmatch(r'UPL-\d+', ident) or action not in ('approve','restore','unpublish','delete'):
        raise HTTPException(422, 'Invalid upload action')
    if actor['role'] != 'MANAGER' and action not in ('unpublish','delete'):
        raise HTTPException(403, 'Only a manager can approve or restore')
    _owned_upload(ident, actor)
    from ingest.manage import manage_artifact
    from . import main
    try:
        result = await asyncio.to_thread(manage_artifact, ident, action, config.DATA)
    except ValueError:
        raise HTTPException(404, 'Upload not found')
    await main._sync_catalog()
    access.audit('upload_' + action, ident, principal=actor)
    return result


@router.get('/curator/uploads/{ident}/pdf')
async def download_upload(ident: str, request: Request):
    actor = access.require(request, 'CURATOR')
    if not re.fullmatch(r'UPL-\d+', ident):
        raise HTTPException(404, 'Upload not found')
    _owned_upload(ident, actor)
    from .db.sqlite_util import connect_db
    with connect_db(config.DATA / 'museum.db', readonly=True) as db:
        row = db.execute('SELECT pdf FROM artifacts WHERE id=? AND source=\'uploaded\'', (ident,)).fetchone()
    if not row:
        raise HTTPException(404, 'Upload not found')
    base = (config.DATA / 'documents').resolve()
    target = (base / row[0]).resolve()
    if target.parent != base or not target.is_file() or target.suffix.lower() != '.pdf':
        raise HTTPException(404, 'PDF unavailable')
    return FileResponse(target, media_type='application/pdf', filename=target.name)
