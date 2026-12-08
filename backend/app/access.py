"""Local MySQL identity, HttpOnly sessions and deny-by-default API role policy."""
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

from . import config
from .qa_logging import configured_connection, utc_now_sql

router = APIRouter(prefix='/api/auth')
passwords = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
COOKIE = 'museum_session'
_dummy_hash = passwords.hash(secrets.token_urlsafe(32))
_attempts = defaultdict(deque)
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


def _row(cursor):
    row = cursor.fetchone()
    if row is None:
        return None
    return dict(zip([c[0] for c in cursor.description], row))


def _rows(cursor):
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, item)) for item in cursor.fetchall()]


def digest(value):
    return hashlib.sha256(value.encode('utf8')).hexdigest()


def csrf_for(token):
    return hmac.new(config.MYSQL_SESSION_SALT.encode('utf8'), token.encode('utf8'), hashlib.sha256).hexdigest()


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def audit(action, target=None, result='ok', principal=None, details=None):
    if not enabled():
        return
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('INSERT INTO audit_log(id,created_at,user_id,role,action,target,result,details_json) '
                        'VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                        (uuid.uuid4().hex, utc_now_sql(), (principal or {}).get('id'),
                         (principal or {}).get('role'), action, (target or '')[:200], result,
                         json.dumps(details, separators=(',', ':')) if details else None))
        con.commit()
    finally:
        con.close()


def _session(token):
    if not enabled() or not token or len(token) > 200:
        return None
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT u.id,u.username,u.display_name,u.email,u.role,u.is_active,'
                        'u.must_change_password,s.csrf_hash,s.expires_at,s.last_seen_at '
                        'FROM user_sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=%s',
                        (digest(token),))
            row = _row(cur)
            if not row:
                return None
            now = _now()
            if not row['is_active'] or row['expires_at'] <= now or row['last_seen_at'] < now - timedelta(minutes=config.AUTH_IDLE_MINUTES):
                cur.execute('DELETE FROM user_sessions WHERE token_hash=%s', (digest(token),))
                con.commit()
                return None
            if row['last_seen_at'] < now - timedelta(seconds=30):
                cur.execute('UPDATE user_sessions SET last_seen_at=%s WHERE token_hash=%s', (now, digest(token)))
                con.commit()
            return row
    finally:
        con.close()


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
        if path in ('/api/auth/me', '/api/auth/login', '/api/auth/logout', '/api/auth/bootstrap', '/api/auth/setup', '/api/auth/password'):
            return 'AUDIENCE'
        return 'MANAGER'
    if path.startswith('/api/manager/') or path in ('/api/metrics',) or path.startswith('/api/trace/'):
        return 'MANAGER'
    if path.startswith('/api/curator/') or path in ('/api/upload', '/api/upload-events', '/api/upload-and-ask'):
        return 'CURATOR'
    if path.startswith('/api/reports'):
        return 'AUDIENCE' if method == 'POST' else 'MANAGER'
    if path in ('/api/health', '/api/site-settings', '/api/voice/config', '/api/stt', '/api/feedback',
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
    if not enabled():
        request.state.principal = {'role': 'MANAGER', 'id': None, 'username': 'local-dev', 'legacy': True}
        return
    who = await principal_for(request)
    request.state.principal = who
    need = _policy(request.url.path, request.method)
    if need is None:
        raise HTTPException(403, 'Access denied')
    if who.get('guest') and config.AUDIENCE_LOGIN_REQUIRED and need == 'AUDIENCE' and request.url.path not in (
            '/api/health', '/api/voice/config', '/api/auth/me', '/api/auth/login', '/api/auth/bootstrap', '/api/auth/setup', '/api/auth/logout'):
        raise HTTPException(401, 'Please sign in')
    if ROLES.index(who['role']) < ROLES.index(need):
        raise HTTPException(401 if who.get('guest') else 403, 'Please sign in' if who.get('guest') else 'Access denied')
    if who.get('must_change_password') and request.url.path not in ('/api/auth/me', '/api/auth/password', '/api/auth/logout'):
        raise HTTPException(403, 'Change your password before continuing')
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and not who.get('guest') and request.url.path not in (
            '/api/auth/login', '/api/auth/bootstrap'):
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


def _issue(con, user_id, request):
    token = secrets.token_urlsafe(32)
    csrf = csrf_for(token)
    now = _now()
    with con.cursor() as cur:
        cur.execute('INSERT INTO user_sessions(token_hash,user_id,csrf_hash,created_at,expires_at,last_seen_at) '
                    'VALUES (%s,%s,%s,%s,%s,%s)',
                    (digest(token), user_id, digest(csrf), now, now + timedelta(hours=config.AUTH_SESSION_HOURS), now))
    con.commit()
    response = JSONResponse({'role': None, 'csrf_token': csrf})
    _cookie(response, request, token)
    return response


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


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
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM users')
            return {'available': cur.fetchone()[0] == 0}
    finally:
        con.close()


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
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT * FROM users WHERE username=%s', (username,))
            user = _row(cur)
            try:
                valid = passwords.verify(user['password_hash'] if user else _dummy_hash, body.password)
            except (argon_errors.VerifyMismatchError, argon_errors.InvalidHashError, argon_errors.VerificationError):
                valid = False
            locked = bool(user and user['locked_until'] and user['locked_until'] > _now())
            if not user or not valid or not user['is_active'] or locked:
                if user and not locked:
                    count = int(user['failed_logins']) + 1
                    cur.execute('UPDATE users SET failed_logins=%s,locked_until=%s WHERE id=%s',
                                (count, _now() + timedelta(minutes=15) if count >= 5 else None, user['id']))
                    con.commit()
                try:
                    audit('login', username, 'denied')
                except Exception:
                    pass
                raise HTTPException(401, 'Invalid username or password')
            cur.execute('UPDATE users SET failed_logins=0,locked_until=NULL,last_login_at=%s WHERE id=%s',
                        (_now(), user['id']))
        con.commit()
        response = _issue(con, user['id'], request)
        response.body = json.dumps({'id': user['id'], 'username': username, 'role': user['role'],
            'display_name': user['display_name'], 'must_change_password': bool(user['must_change_password']),
            'csrf_token': json.loads(response.body)['csrf_token']}).encode()
        response.headers['content-length'] = str(len(response.body))
        audit('login', username, principal=user)
        return response
    finally:
        con.close()


@router.post('/logout')
async def logout(request: Request):
    who = getattr(request.state, 'principal', None)
    token = request.cookies.get(COOKIE)
    if token and enabled():
        con = configured_connection()
        try:
            with con.cursor() as cur:
                cur.execute('DELETE FROM user_sessions WHERE token_hash=%s', (digest(token),))
            con.commit()
        finally:
            con.close()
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
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute("SELECT GET_LOCK('museum_first_manager',5)")
            if cur.fetchone()[0] != 1:
                raise HTTPException(409, 'Setup is busy')
            cur.execute('SELECT COUNT(*) FROM users')
            if cur.fetchone()[0]:
                raise HTTPException(404, 'Setup is complete')
            if len(body.password) < 12 or not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_.-]{2,79}', body.username):
                raise HTTPException(422, 'Use a valid username and a password of at least 12 characters')
            username = body.username.casefold()
            cur.execute('INSERT INTO users(username,display_name,password_hash,role,is_active,created_at) '
                        "VALUES (%s,%s,%s,'MANAGER',TRUE,%s)",
                        (username, body.username, passwords.hash(body.password), _now()))
            user_id = cur.lastrowid
            con.commit()
            cur.execute("SELECT RELEASE_LOCK('museum_first_manager')")
        audit('bootstrap_manager', username, principal={'id': user_id, 'role': 'MANAGER'})
        return {'created': True, 'message': 'Manager account created. Sign in to continue.'}
    finally:
        con.close()


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=12, max_length=256)


@router.post('/password')
async def change_password(body: PasswordChange, request: Request):
    who = require(request, 'AUDIENCE')
    if who.get('guest'):
        raise HTTPException(401, 'Please sign in')
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT password_hash FROM users WHERE id=%s', (who['id'],))
            row = cur.fetchone()
            try:
                good = passwords.verify(row[0] if row else _dummy_hash, body.current_password)
            except (argon_errors.VerifyMismatchError, argon_errors.InvalidHashError, argon_errors.VerificationError):
                good = False
            if not good:
                raise HTTPException(401, 'Invalid password')
            cur.execute('UPDATE users SET password_hash=%s,must_change_password=FALSE WHERE id=%s',
                        (passwords.hash(body.new_password), who['id']))
        con.commit()
        audit('password_change', who['username'], principal=who)
        return {'ok': True}
    finally:
        con.close()
