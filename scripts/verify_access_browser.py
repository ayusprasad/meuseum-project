"""Temporary local accounts for the role-based Playwright flow."""
import os
import json
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import httpx
import pymupdf as fitz

from backend.app.qa_logging import configured_connection

ROOT = Path(__file__).resolve().parents[1]


def cleanup_browser_artifacts(data):
    """Hard-remove only this script's disposable PDF fixtures after the UI check."""
    from ingest.runtime import folders, writer_lock
    data = data.resolve()
    removed = []
    with writer_lock(folders(data)), sqlite3.connect(data / 'museum.db') as db:
        rows = db.execute("SELECT id,pdf FROM artifacts WHERE source='uploaded' "
                          "AND title LIKE 'Browser Study Textile %'").fetchall()
        for ident, filename in rows:
            if not re.fullmatch(r'UPL-\d{6,}', ident) or filename != ident + '_access_browser_fixture.pdf':
                continue
            db.execute('DELETE FROM evidence_spans WHERE artifact_id=?', (ident,))
            db.execute('DELETE FROM chunks WHERE artifact_id=?', (ident,))
            db.execute('DELETE FROM uploads WHERE artifact_id=?', (ident,))
            db.execute('DELETE FROM artifacts WHERE id=?', (ident,))
            removed.append((ident, filename))
        db.commit()
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        manifest_path = data / 'vectors' / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf8'))
        for ident, filename in removed:
            manifest.pop(ident, None)
            for folder, name in (('uploads/processed', filename), ('documents', filename),
                                 ('images', ident + '.webp'), ('qrs', ident + '.png'),
                                 ('vectors', ident + '.faiss'), ('vectors', ident + '.bm25.json')):
                target = (data / folder / name).resolve()
                if data in target.parents:
                    target.unlink(missing_ok=True)
        if removed:
            from backend.app.db.sqlite_util import atomic_write_json
            atomic_write_json(manifest_path, manifest)
    return [ident for ident, _ in removed]


def main():
    manager = 'browser_' + secrets.token_hex(5)
    curator = 'browser_' + secrets.token_hex(5)
    manager_password, curator_password, new_password = (secrets.token_urlsafe(32) for _ in range(3))
    con = configured_connection()
    fixture = ROOT / 'logs' / 'access_browser_fixture.pdf'
    try:
        with con.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM users')
            if cur.fetchone()[0]:
                print('SKIP: manager already exists; Playwright temporary bootstrap was not used')
                return
        con.commit()
        with httpx.Client(base_url=os.environ.get('BACKEND_URL', 'http://127.0.0.1:8001'), timeout=20) as client:
            response = client.post('/api/auth/bootstrap', json={'username': manager, 'password': manager_password})
            assert response.status_code == 200, response.status_code
        document = fitz.open()
        page = document.new_page()
        title = 'Browser Study Textile ' + secrets.token_hex(4)
        unique = secrets.token_hex(6)
        page.insert_textbox(fitz.Rect(50, 60, 520, 700), title + '\n'
            'MATERIALS AND TECHNIQUE\npainted brass and glass\nDATE\n1917\n'
            + (f'This museum collection instrument {unique} records a painted brass lunar dial with a glass pointer. '
               'A curator used it in a gallery lesson about astronomy, calibration and engraved orbit marks. ' * 5), fontsize=12)
        fixture.write_bytes(document.tobytes())
        document.close()
        environment = os.environ.copy()
        environment.update(TEST_MANAGER_USER=manager, TEST_MANAGER_PASS=manager_password,
            TEST_CURATOR_USER=curator, TEST_CURATOR_PASS=curator_password,
            TEST_CURATOR_NEW_PASS=new_password, TEST_PDF=str(fixture),
            TEST_QR=str(ROOT / 'data' / 'qrs' / 'CMA-101358.png'),
            NODE_PATH=str(ROOT / 'frontend' / 'node_modules'))
        node = shutil.which('node')
        if not node:
            raise RuntimeError('Node is unavailable')
        with (ROOT / 'logs' / 'access_browser_playwright.log').open('w', encoding='utf8') as log:
            completed = subprocess.run([node, str(ROOT / 'scripts' / 'e2e_access_roles.cjs')],
                cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=240)
        if completed.returncode:
            raise RuntimeError('Playwright flow failed; see ignored logs/access_browser_playwright.log')
        print('OK: Playwright role flow passed; browser screenshots saved')
    finally:
        con.rollback()
        with con.cursor() as cur:
            cur.execute('SELECT id FROM users WHERE username IN (%s,%s)', (manager, curator))
            ids = [item[0] for item in cur.fetchall()]
            artifacts = []
            if ids:
                marks = ','.join(['%s'] * len(ids))
                cur.execute(f"SELECT artifact_id FROM upload_log WHERE user_id IN ({marks}) AND status='UNIQUE'", ids)
                artifacts = [row[0] for row in cur.fetchall() if row[0]]
                cur.execute(f'DELETE FROM user_sessions WHERE user_id IN ({marks})', ids)
                cur.execute(f'DELETE FROM users WHERE id IN ({marks})', ids)
        con.commit()
        from ingest.manage import manage_artifact
        for ident in artifacts:
            manage_artifact(ident, 'delete', ROOT / 'data')
        disposable = cleanup_browser_artifacts(ROOT / 'data')
        report_messages = ('Museum browser role check ' + manager,
                           'The museum guide browser access flow is being checked.')
        with con.cursor() as cur:
            if disposable:
                marks = ','.join(['%s'] * len(disposable))
                cur.execute(f'DELETE FROM upload_log WHERE artifact_id IN ({marks})', disposable)
                cur.execute(f'DELETE FROM scan_events WHERE artifact_id IN ({marks})', disposable)
                cur.execute(f'DELETE FROM artifact_catalog WHERE id IN ({marks})', disposable)
            cur.execute('SELECT session_hash FROM problem_reports WHERE message IN (%s,%s)', report_messages)
            sessions = [row[0] for row in cur.fetchall()]
            if sessions:
                marks = ','.join(['%s'] * len(sessions))
                cur.execute(f'DELETE FROM scan_events WHERE session_hash IN ({marks})', sessions)
            cur.execute('DELETE FROM email_outbox WHERE report_id IN '
                        '(SELECT id FROM problem_reports WHERE message IN (%s,%s))', report_messages)
            cur.execute('DELETE FROM problem_reports WHERE message IN (%s,%s)', report_messages)
        con.commit()
        con.close()
        fixture.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
