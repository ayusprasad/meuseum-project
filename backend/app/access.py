"""Local MySQL identity, HttpOnly sessions and deny-by-default API role policy (SQLAlchemy Core)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher, exceptions as argon_errors
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select, text, update

from . import config
from .db import mysql as mysql_db

router = APIRouter(prefix='/api/auth')
passwords = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
COOKIE = 'museum_session'
MAX_PASSWORD_LENGTH = 1024
_dummy_hash = passwords.hash(secrets.token_urlsafe(32))


def validate_password(password: str) -> str:
    """Allow any password text except completely empty or excessively large (>1024 chars)."""
    if not isinstance(password, str) or len(password) == 0:
        raise HTTPException(422, 'Password cannot be empty')
    if len(password) > MAX_PASSWORD_LENGTH:
        raise HTTPException(422, f'Password must be {MAX_PASSWORD_LENGTH} characters or fewer')
    return password


def hash_password(password: str) -> str:
    """Hash the exact password string with Argon2id (zero trimming or normalization)."""
    return passwords.hash(validate_password(password))


def verify_password(stored_hash: str, password: str) -> bool:
    """Verify the exact password string against Argon2id without alteration."""
    if not isinstance(password, str) or len(password) == 0 or len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        return passwords.verify(stored_hash, password)
    except (argon_errors.VerifyMismatchError, argon_errors.InvalidHashError, argon_errors.VerificationError):
        return False
_attempts = defaultdict(deque)
_recovery_attempts = defaultdict(deque)
_attempt_lock = threading.Lock()
ROLES = ('AUDIENCE', 'CURATOR', 'MANAGER')


def _localhost_setup(request):
    direct = request.client.host if request.client else ''
    if direct not in ('127.0.0.1', '::1', 'localhost', 'testclient'):
        return False
    # Vite proxies LAN clients to loopback; it replaces incoming forwarding
    # headers with the socket peer, so check the original client as well.
    forwarded = (request.headers.get('x-real-ip') or request.headers.get('x-forwarded-for') or '').split(',')[0].strip()
    return not forwarded or forwarded in ('127.0.0.1', '::1', 'localhost', 'testclient')


def enabled():
    return bool(config.AUTH_ENABLED and config.MYSQL_ENABLED)


def digest(value):
    return hashlib.sha256(value.encode('utf8')).hexdigest()


def csrf_for(token):
    return hmac.new(config.MYSQL_SESSION_SALT.encode('utf8'), token.encode('utf8'), hashlib.sha256).hexdigest()


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def audit(action, target=None, result='ok', principal=None, details=None):
    if not enabled():
        return
    with mysql_db.rw_connection() as conn:
        conn.execute(
            insert(mysql_db.audit_log).values(
                id=uuid.uuid4().hex,
                created_at=_now(),
                user_id=(principal or {}).get('id'),
                role=(principal or {}).get('role'),
                action=action,
                target=(target or '')[:200],
                result=result,
                details_json=json.dumps(details, separators=(',', ':')) if details else None,
            )
        )


def _session(token):
    if not enabled() or not token or len(token) > 200:
        return None
    u, s = mysql_db.users, mysql_db.user_sessions
    tok_hash = digest(token)
    with mysql_db.rw_connection() as conn:
        row = conn.execute(
            select(
                u.c.id, u.c.username, u.c.display_name, u.c.email, u.c.role,
                u.c.is_active, u.c.must_change_password, s.c.csrf_hash,
                s.c.expires_at, s.c.last_seen_at,
            )
            .select_from(s.join(u, u.c.id == s.c.user_id))
            .where(s.c.token_hash == tok_hash)
        ).mappings().first()
        if not row:
            return None
        now = _now()
        if not row['is_active'] or row['expires_at'] <= now or row['last_seen_at'] < now - timedelta(minutes=config.AUTH_IDLE_MINUTES):
            conn.execute(delete(s).where(s.c.token_hash == tok_hash))
            return None
        if row['last_seen_at'] < now - timedelta(seconds=30):
            conn.execute(update(s).where(s.c.token_hash == tok_hash).values(last_seen_at=now))
        return dict(row)


async def principal_for(request):
    if not enabled():
        return {'role': 'MANAGER', 'id': None, 'username': 'local-dev', 'legacy': True}
    token = request.cookies.get(COOKIE)
    if not token:
        return {'role': 'AUDIENCE', 'id': None, 'username': None, 'guest': True}
    try:
        row = await asyncio.to_thread(_session, token)
    except Exception:
        # Database outages remove staff privileges, but visitor scan/chat stays usable.
        return {'role': 'AUDIENCE', 'id': None, 'username': None, 'guest': True}
    return row or {'role': 'AUDIENCE', 'id': None, 'username': None, 'guest': True}


def _policy(path, method):
    if path.startswith('/api/auth/'):
        if path in ('/api/auth/me', '/api/auth/login', '/api/auth/logout', '/api/auth/bootstrap', '/api/auth/setup', '/api/auth/password', '/api/auth/recover'):
            return 'AUDIENCE'
        return 'MANAGER'
    if path.startswith('/api/manager/') or path in ('/api/metrics',) or path.startswith('/api/trace/'):
        return 'MANAGER'
    if path.startswith('/api/curator/') or path in ('/api/upload', '/api/upload-events', '/api/upload-and-ask'):
        return 'CURATOR'
    if path.startswith('/api/reports'):
        return 'AUDIENCE' if method == 'POST' else 'MANAGER'
    if path == '/api/health/deep':
        return 'MANAGER'
    if path in ('/api/health', '/api/voice/config', '/api/stt', '/api/feedback',
                '/api/match', '/api/artifacts', '/api/decode-qr', '/api/chat'):
        return 'AUDIENCE'
    if re.fullmatch(r'/api/artifacts/[^/]+(?:/warm)?', path):
        return 'AUDIENCE'
    return None


async def authorize(request):
    if not request.url.path.startswith('/api/'):
        return
    if request.method == 'OPTIONS':
        return
    direct_client = request.client.host if request.client else ''
    if direct_client.startswith('::ffff:'):
        direct_client = direct_client[7:]
    if direct_client in ('127.0.0.1', '::1', 'localhost'):
        forwarded = (request.headers.get('x-real-ip') or request.headers.get('x-forwarded-for') or '').split(',')[0].strip()
        if forwarded.startswith('::ffff:'):
            forwarded = forwarded[7:]
        if forwarded:
            direct_client = forwarded
    if request.url.path == '/api/health/deep' and direct_client in ('127.0.0.1', '::1', 'localhost', 'testclient'):
        request.state.principal = {'role': 'MANAGER', 'id': None, 'username': 'local-health-check', 'legacy': True}
        return
    if not enabled():
        request.state.principal = {'role': 'MANAGER', 'id': None, 'username': 'local-dev', 'legacy': True}
        return
    who = await principal_for(request)
    request.state.principal = who
    need = _policy(request.url.path, request.method)
    if need is None:
        raise HTTPException(403, 'Access denied')
    if who.get('guest') and config.AUDIENCE_LOGIN_REQUIRED and need == 'AUDIENCE' and request.url.path not in (
            '/api/health', '/api/voice/config', '/api/auth/me', '/api/auth/login', '/api/auth/bootstrap', '/api/auth/setup', '/api/auth/logout', '/api/auth/recover'):
        raise HTTPException(401, 'Please sign in')
    if ROLES.index(who['role']) < ROLES.index(need):
        raise HTTPException(401 if who.get('guest') else 403, 'Please sign in' if who.get('guest') else 'Access denied')
    if who.get('must_change_password') and request.url.path not in ('/api/auth/me', '/api/auth/password', '/api/auth/logout', '/api/auth/recover'):
        raise HTTPException(403, 'Change your password before continuing')
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and not who.get('guest') and request.url.path not in (
            '/api/auth/login', '/api/auth/bootstrap', '/api/auth/recover'):
        supplied = request.headers.get('x-csrf-token', '')
        if not supplied or not hmac.compare_digest(digest(supplied), who['csrf_hash']):
            raise HTTPException(403, 'Invalid request token')


def require(request, role):
    who = getattr(request.state, 'principal', None)
    if who is None or ROLES.index(who['role']) < ROLES.index(role):
        raise HTTPException(403, 'Access denied')
    return who


def _cookie(response, request, token):
    secure = request.url.scheme == 'https' or (request.client and request.client.host in ('127.0.0.1', '::1')
             and request.headers.get('x-forwarded-proto') == 'https')
    response.set_cookie(COOKIE, token, httponly=True, secure=secure, samesite='lax',
                        max_age=config.AUTH_SESSION_HOURS * 3600, path='/')


def _issue(conn, user_id, request):
    token = secrets.token_urlsafe(32)
    csrf = csrf_for(token)
    now = _now()
    conn.execute(
        insert(mysql_db.user_sessions).values(
            token_hash=digest(token),
            user_id=user_id,
            csrf_hash=digest(csrf),
            created_at=now,
            expires_at=now + timedelta(hours=config.AUTH_SESSION_HOURS),
            last_seen_at=now,
        )
    )
    response = JSONResponse({'role': None, 'csrf_token': csrf})
    _cookie(response, request, token)
    return response


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str


@router.get('/me')
async def me(request: Request):
    who = getattr(request.state, 'principal', None) or await principal_for(request)
    csrf = None
    if not who.get('guest') and not who.get('legacy'):
        # The first-party UI obtains this per-session value after the HttpOnly
        # cookie identifies the user. It is kept in memory, never localStorage.
        csrf = csrf_for(request.cookies.get(COOKIE, ''))
        if not hmac.compare_digest(digest(csrf), who['csrf_hash']):
            csrf = None
    return {'id': who.get('id'), 'username': who.get('username'), 'display_name': who.get('display_name'),
            'role': who['role'], 'guest': bool(who.get('guest')), 'must_change_password': bool(who.get('must_change_password')),
            'csrf_token': csrf, 'auth_enabled': enabled()}


@router.get('/setup')
async def setup_status(request: Request):
    if not _localhost_setup(request) or not enabled():
        return {'available': False}
    with mysql_db.rw_connection() as conn:
        count = conn.execute(select(func.count()).select_from(mysql_db.users)).scalar() or 0
        return {'available': int(count) == 0}


@router.post('/login')
async def login(body: LoginInput, request: Request):
    if not enabled():
        raise HTTPException(503, 'Sign-in is not configured')
    username = body.username.strip().casefold()
    key = digest(username)
    now = time.monotonic()
    with _attempt_lock:
        attempts = _attempts[key]
        while attempts and attempts[0] < now - 900:
            attempts.popleft()
        if len(attempts) >= 12:
            try:
                audit('login', username, 'rate_limited')
            except Exception:
                pass
            raise HTTPException(429, 'Sign-in unavailable. Try again later.')
        attempts.append(now)
    u = mysql_db.users
    with mysql_db.rw_connection() as conn:
        user = conn.execute(select(u).where(u.c.username == username)).mappings().first()
        if user:
            valid = verify_password(user['password_hash'], body.password)
        else:
            verify_password(_dummy_hash, body.password if 1 <= len(body.password) <= MAX_PASSWORD_LENGTH else 'dummy')
            valid = False
        locked = bool(user and user['locked_until'] and user['locked_until'] > _now())
        if not user or not valid or not user['is_active'] or locked:
            if user and not locked:
                count = int(user['failed_logins']) + 1
                conn.execute(
                    update(u)
                    .where(u.c.id == user['id'])
                    .values(failed_logins=count, locked_until=_now() + timedelta(minutes=15) if count >= 5 else None)
                )
            conn.commit()
            try:
                audit('login', username, 'denied')
            except Exception:
                pass
            raise HTTPException(401, 'Invalid username or password')
        login_updates = {'failed_logins': 0, 'locked_until': None, 'last_login_at': _now()}
        if passwords.check_needs_rehash(user['password_hash']):
            login_updates['password_hash'] = hash_password(body.password)
        conn.execute(update(u).where(u.c.id == user['id']).values(**login_updates))
        response = _issue(conn, user['id'], request)
        payload = json.loads(response.body)
        response.body = json.dumps({
            'id': user['id'], 'username': username, 'role': user['role'],
            'display_name': user['display_name'], 'must_change_password': bool(user['must_change_password']),
            'csrf_token': payload['csrf_token'],
        }).encode()
        response.headers['content-length'] = str(len(response.body))
    audit('login', username, principal=dict(user))
    return response


@router.post('/logout')
async def logout(request: Request):
    who = getattr(request.state, 'principal', None)
    token = request.cookies.get(COOKIE)
    if token and enabled():
        with mysql_db.rw_connection() as conn:
            conn.execute(delete(mysql_db.user_sessions).where(mysql_db.user_sessions.c.token_hash == digest(token)))
    response = JSONResponse({'ok': True})
    response.delete_cookie(COOKIE, path='/')
    if who and who.get('id'):
        audit('logout', who['username'], principal=who)
    return response


@router.post('/bootstrap')
async def bootstrap(body: LoginInput, request: Request):
    if not enabled():
        raise HTTPException(503, 'Sign-in is not configured')
    if not _localhost_setup(request):
        raise HTTPException(403, 'First manager setup is localhost only')
    u = mysql_db.users
    with mysql_db.rw_connection() as conn:
        is_mysql = conn.dialect.name == 'mysql'
        if is_mysql:
            got = conn.execute(text("SELECT GET_LOCK('museum_first_manager',5)")).scalar()
            if got != 1:
                raise HTTPException(409, 'Setup is busy')
        try:
            count = conn.execute(select(func.count()).select_from(u)).scalar() or 0
            if count:
                raise HTTPException(404, 'Setup is complete')
            if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_.-]{2,79}', body.username):
                raise HTTPException(422, 'Use a valid username (3 to 80 letters, numbers, dots, underscores, or hyphens)')
            password_hash = hash_password(body.password)
            username = body.username.casefold()
            res = conn.execute(
                insert(u).values(
                    username=username,
                    display_name=body.username,
                    password_hash=password_hash,
                    role='MANAGER',
                    is_active=True,
                    must_change_password=False,
                    created_at=_now(),
                )
            )
            user_id = res.lastrowid
        finally:
            if is_mysql:
                conn.execute(text("SELECT RELEASE_LOCK('museum_first_manager')"))
    audit('bootstrap_manager', username, principal={'id': user_id, 'role': 'MANAGER'})
    return {'created': True, 'message': 'Manager account created. Sign in to continue.'}


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


@router.post('/password')
async def change_password(body: PasswordChange, request: Request):
    who = require(request, 'AUDIENCE')
    if who.get('guest'):
        raise HTTPException(401, 'Please sign in')
    new_hash = hash_password(body.new_password)
    u, s = mysql_db.users, mysql_db.user_sessions
    cur_token = request.cookies.get(COOKIE)
    cur_hash = digest(cur_token) if cur_token else None
    with mysql_db.rw_connection() as conn:
        row = conn.execute(select(u.c.password_hash).where(u.c.id == who['id'])).first()
        good = verify_password(row[0], body.current_password) if row else False
        if not good:
            raise HTTPException(401, 'Current password is incorrect')
        conn.execute(
            update(u)
            .where(u.c.id == who['id'])
            .values(password_hash=new_hash, must_change_password=False)
        )
        if cur_hash:
            conn.execute(delete(s).where(s.c.user_id == who['id'], s.c.token_hash != cur_hash))
        else:
            conn.execute(delete(s).where(s.c.user_id == who['id']))
        conn.execute(delete(mysql_db.password_recovery_codes).where(
            mysql_db.password_recovery_codes.c.user_id == who['id']))
    audit('password_change', who['username'], principal=who)
    return {'ok': True, 'message': 'Password saved.'}


def issue_recovery_code(user_id: int, created_by: int | None = None) -> str:
    """Create a short-lived, single-use code; only its SHA-256 digest is stored."""
    u, codes = mysql_db.users, mysql_db.password_recovery_codes
    code = secrets.token_urlsafe(32)
    now = _now()
    with mysql_db.rw_connection() as conn:
        user = conn.execute(select(u.c.id, u.c.role, u.c.is_active).where(u.c.id == user_id).with_for_update()).first()
        if not user or not user.is_active or user.role not in ('MANAGER', 'CURATOR'):
            raise HTTPException(404, 'Active staff account not found')
        conn.execute(delete(codes).where(codes.c.user_id == user_id))
        conn.execute(insert(codes).values(token_hash=digest(code), user_id=user_id,
                                          created_at=now, expires_at=now + timedelta(minutes=15),
                                          created_by=created_by))
    return code


class PasswordRecovery(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    code: str = Field(min_length=1, max_length=128)
    new_password: str


@router.post('/recover')
async def recover_password(body: PasswordRecovery, request: Request):
    if not enabled():
        raise HTTPException(503, 'Staff sign-in is unavailable')
    validate_password(body.new_password)
    username = body.username.strip().casefold()
    key = digest(username)
    now_monotonic = time.monotonic()
    with _attempt_lock:
        attempts = _recovery_attempts[key]
        while attempts and attempts[0] < now_monotonic - 900:
            attempts.popleft()
        if len(attempts) >= 8:
            raise HTTPException(429, 'Too many recovery attempts. Try again later.')
        attempts.append(now_monotonic)

    u, codes, sessions = mysql_db.users, mysql_db.password_recovery_codes, mysql_db.user_sessions
    with mysql_db.rw_connection() as conn:
        user = conn.execute(select(u.c.id, u.c.role, u.c.is_active).where(u.c.username == username).with_for_update()).first()
        row = conn.execute(select(codes.c.user_id).where(
            codes.c.token_hash == digest(body.code), codes.c.expires_at > _now()
        ).with_for_update()).first()
        if not user or not user.is_active or user.role not in ('MANAGER', 'CURATOR') or not row or row.user_id != user.id:
            raise HTTPException(400, 'Invalid or expired recovery code')
        new_hash = hash_password(body.new_password)
        conn.execute(update(u).where(u.c.id == user.id).values(
            password_hash=new_hash, must_change_password=False,
            failed_logins=0, locked_until=None,
        ))
        conn.execute(delete(sessions).where(sessions.c.user_id == user.id))
        conn.execute(delete(codes).where(codes.c.user_id == user.id))
    audit('password_recovery', username, principal={'id': user.id, 'role': user.role})
    return {'ok': True, 'message': 'Password saved. Sign in with the new password.'}
