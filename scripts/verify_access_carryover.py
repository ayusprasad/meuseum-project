"""Bounded five-client LAN-free soak, including three simultaneous duplicate PDFs."""
import asyncio
import json
import secrets
import sqlite3
import statistics
import time
from pathlib import Path

import httpx

from backend.app.qa_logging import configured_connection

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:8001'


async def main():
    con = configured_connection()
    name = 'soak_' + secrets.token_hex(5)
    password = secrets.token_urlsafe(32)
    try:
        with con.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM users')
            if cur.fetchone()[0]:
                print('SKIP: first manager already exists; use a curator account for upload soak')
                return
        con.commit()
        with sqlite3.connect(ROOT / 'data' / 'museum.db') as db:
            filename = db.execute('SELECT pdf FROM artifacts WHERE id=?', ('CMA-101358',)).fetchone()[0]
        pdf = (ROOT / 'data' / 'documents' / filename).read_bytes()
        async with httpx.AsyncClient(base_url=BASE, timeout=90) as staff:
            assert (await staff.post('/api/auth/bootstrap', json={'username': name, 'password': password})).status_code == 200
            login = await staff.post('/api/auth/login', json={'username': name, 'password': password})
            assert login.status_code == 200
            token = login.json()['csrf_token']
            headers = {'X-CSRF-Token': token}
            async def upload():
                started = time.perf_counter()
                response = await staff.post('/api/upload', headers=headers,
                                            files={'files': (filename, pdf, 'application/pdf')})
                return {'status': response.status_code, 'duration_ms': round((time.perf_counter()-started)*1000, 2),
                        'outcome': response.json().get('results', [{}])[0].get('outcome') if response.status_code == 200 else None}
            uploads = await asyncio.gather(upload(), upload(), upload())
            samples, errors = [], []
            deadline = time.monotonic() + 180
            async def worker(number):
                async with httpx.AsyncClient(base_url=BASE, timeout=20) as client:
                    turn = 0
                    while time.monotonic() < deadline:
                        started = time.perf_counter()
                        try:
                            if turn % 3 == 0:
                                response = await client.get('/api/health')
                            elif turn % 3 == 1:
                                response = await client.get('/api/artifacts/CMA-101358')
                            else:
                                response = await client.post('/api/match', json={'payload': 'CMA-101358', 'source': 'camera'})
                            samples.append(round((time.perf_counter()-started)*1000, 2))
                            if response.status_code != 200:
                                errors.append(response.status_code)
                        except Exception as exc:
                            errors.append(type(exc).__name__)
                        turn += 1
                        await asyncio.sleep(4)
            await asyncio.gather(*(worker(i) for i in range(5)))
            ordered = sorted(samples)
            result = {'clients': 5, 'duration_s': 180, 'requests': len(samples), 'errors': len(errors),
                      'error_kinds': sorted(set(str(error) for error in errors)),
                      'p50_ms': ordered[len(ordered)//2] if ordered else None,
                      'p95_ms': ordered[max(0, int(len(ordered)*.95+.999)-1)] if ordered else None,
                      'max_ms': max(ordered) if ordered else None, 'simultaneous_uploads': uploads}
            (ROOT / 'docs' / 'access_carryover_soak.json').write_text(json.dumps(result, indent=2), encoding='utf8')
            print(json.dumps(result))
    finally:
        con.rollback()
        with con.cursor() as cur:
            cur.execute('SELECT id FROM users WHERE username=%s', (name,))
            found = cur.fetchone()
            if found:
                cur.execute('DELETE FROM user_sessions WHERE user_id=%s', (found[0],))
                cur.execute('DELETE FROM users WHERE id=%s', (found[0],))
        con.commit()
        con.close()


if __name__ == '__main__':
    asyncio.run(main())
