"""Exercise real HTTP roles without storing or printing generated test passwords."""
import secrets
import time
from pathlib import Path

import httpx

from backend.app.qa_logging import configured_connection

BASE = 'http://127.0.0.1:8001'


def main():
    manager_name = 'smoke_' + secrets.token_hex(5)
    curator_name = 'smoke_' + secrets.token_hex(5)
    audience_name = 'smoke_' + secrets.token_hex(5)
    manager_password = secrets.token_urlsafe(32)
    curator_password = secrets.token_urlsafe(32)
    audience_password = secrets.token_urlsafe(32)
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM users')
            if cur.fetchone()[0]:
                print('SKIP: first-manager setup already completed; no account changed')
                return
        con.commit()
        with httpx.Client(base_url=BASE, timeout=40) as guest, httpx.Client(base_url=BASE, timeout=40) as manager:
            assert guest.get('/api/auth/setup').json()['available'] is True
            assert guest.get('/api/manager/dashboard').status_code == 401
            assert guest.post('/api/upload').status_code == 401
            assert guest.get('/api/artifacts/CMA-101358').status_code == 200
            bootstrap = manager.post('/api/auth/bootstrap', json={'username': manager_name, 'password': manager_password})
            assert bootstrap.status_code == 200, bootstrap.status_code
            assert manager.post('/api/auth/bootstrap', json={'username': manager_name, 'password': manager_password}).status_code == 404
            login = manager.post('/api/auth/login', json={'username': manager_name, 'password': manager_password})
            assert login.status_code == 200, login.status_code
            csrf = login.json()['csrf_token']
            assert manager.get('/api/auth/me').json()['csrf_token'] == csrf
            assert manager.get('/api/manager/dashboard').status_code == 200
            assert manager.post('/api/manager/users', json={'username': curator_name, 'display_name': 'Smoke Curator',
                'password': curator_password, 'role': 'CURATOR'}).status_code == 403
            headers = {'X-CSRF-Token': csrf}
            for name, password, role in ((curator_name, curator_password, 'CURATOR'),
                                          (audience_name, audience_password, 'AUDIENCE')):
                created = manager.post('/api/manager/users', headers=headers, json={
                    'username': name, 'display_name': 'Smoke ' + role, 'password': password, 'role': role})
                assert created.status_code == 200, created.status_code
            with httpx.Client(base_url=BASE, timeout=40) as curator, httpx.Client(base_url=BASE, timeout=40) as audience:
                curator_login = curator.post('/api/auth/login', json={'username': curator_name, 'password': curator_password})
                audience_login = audience.post('/api/auth/login', json={'username': audience_name, 'password': audience_password})
                assert curator_login.status_code == audience_login.status_code == 200
                assert curator.get('/api/manager/dashboard').status_code == 403
                assert audience.get('/api/curator/uploads').status_code == 403
                assert curator.get('/api/curator/uploads').status_code == 403  # must change password
                changed = curator.post('/api/auth/password', headers={'X-CSRF-Token': curator_login.json()['csrf_token']},
                    json={'current_password': curator_password, 'new_password': secrets.token_urlsafe(32)})
                assert changed.status_code == 200, changed.status_code
                assert curator.get('/api/curator/uploads').status_code == 200
                assert audience.get('/api/artifacts/CMA-101358').status_code == 403
                changed = audience.post('/api/auth/password', headers={'X-CSRF-Token': audience_login.json()['csrf_token']},
                    json={'current_password': audience_password, 'new_password': secrets.token_urlsafe(32)})
                assert changed.status_code == 200
                assert audience.get('/api/artifacts/CMA-101358').status_code == 200
                with configured_connection() as expiry:
                    with expiry.cursor() as cur:
                        cur.execute('UPDATE user_sessions SET expires_at=DATE_SUB(UTC_TIMESTAMP(), INTERVAL 1 SECOND) '
                                    'WHERE user_id=(SELECT id FROM users WHERE username=%s)', (curator_name,))
                    expiry.commit()
                assert curator.get('/api/curator/uploads').status_code == 401
                for _ in range(5):
                    assert audience.post('/api/auth/login', json={'username': audience_name, 'password': 'incorrect'}).status_code == 401
                assert audience.post('/api/auth/login', json={'username': audience_name, 'password': audience_password}).status_code == 401
            report = guest.post('/api/reports', data={'category': 'other', 'message': 'This is a temporary access smoke report.'})
            assert report.status_code == 202, report.status_code
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if any(item['id'] == report.json()['id'] for item in manager.get('/api/manager/reports').json()['items']):
                    break
                time.sleep(.2)
            else:
                raise AssertionError('Report did not reach manager inbox')
            assert manager.post('/api/auth/logout', headers=headers).status_code == 200
            assert manager.get('/api/manager/dashboard').status_code == 401
        print('OK: guest scan, bootstrap, login, CSRF, role denial, forced password, expiry, lockout, dashboard, report, logout')
    finally:
        con.rollback()
        with con.cursor() as cur:
            cur.execute('SELECT id FROM users WHERE username IN (%s,%s,%s)', (manager_name, curator_name, audience_name))
            ids = [row[0] for row in cur.fetchall()]
            if ids:
                marks = ','.join(['%s'] * len(ids))
                cur.execute(f'DELETE FROM user_sessions WHERE user_id IN ({marks})', ids)
                cur.execute(f'DELETE FROM users WHERE id IN ({marks})', ids)
        con.commit()
        con.close()


if __name__ == '__main__':
    main()
