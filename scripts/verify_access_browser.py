"""Temporary local accounts and self-managed dev lifecycle for the role-based Playwright flow."""
import os
import json
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.qa_logging import configured_connection


def cleanup_browser_artifacts(data, marker):
    """Hard-remove only this script's disposable PDF fixtures after the UI check."""
    from ingest.runtime import folders, writer_lock
    data = data.resolve()
    removed = []
    with writer_lock(folders(data)), sqlite3.connect(data / 'museum.db') as db:
        rows = db.execute("SELECT id,pdf FROM artifacts WHERE source='uploaded' "
                          "AND title LIKE ?", ('Browser Study Textile ' + marker + '%',)).fetchall()
        for ident, filename in rows:
            if not re.fullmatch(r'UPL-\d{6,}', ident) or not filename.startswith(ident + '_access_browser_' + marker):
                continue
            db.execute('DELETE FROM evidence_spans WHERE artifact_id=?', (ident,))
            db.execute('DELETE FROM chunks WHERE artifact_id=?', (ident,))
            db.execute('DELETE FROM uploads WHERE artifact_id=?', (ident,))
            db.execute('DELETE FROM artifacts WHERE id=?', (ident,))
            removed.append((ident, filename))
        db.execute('DELETE FROM uploads WHERE filename LIKE ?', ('access_browser_' + marker + '%',))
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
        for reason in (data / 'uploads' / 'rejected').glob('*.reason.json'):
            try:
                if str(json.loads(reason.read_text(encoding='utf8')).get('filename', '')).startswith('access_browser_' + marker):
                    reason.with_name(reason.name.removesuffix('.reason.json')).unlink(missing_ok=True)
                    reason.unlink(missing_ok=True)
            except (OSError, ValueError):
                continue
    return [ident for ident, _ in removed]


def start_servers(backend_port=8001, frontend_port=5174):
    env = os.environ.copy()
    env['VITE_BACKEND_URL'] = f'http://127.0.0.1:{backend_port}'
    backend = subprocess.Popen(
        [sys.executable, '-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', str(backend_port)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    node = shutil.which('node')
    if not node:
        backend.terminate()
        raise RuntimeError('Node is unavailable')
    vite_entry = str(ROOT / 'frontend' / 'node_modules' / 'vite' / 'bin' / 'vite.js')
    frontend = subprocess.Popen(
        [node, vite_entry, '--host', '127.0.0.1', '--port', str(frontend_port), '--strictPort'],
        cwd=ROOT / 'frontend', env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if backend.poll() is not None:
            frontend.terminate()
            raise RuntimeError('Backend exited during startup')
        if frontend.poll() is not None:
            backend.terminate()
            raise RuntimeError('Frontend exited during startup')
        try:
            h = httpx.get(f'http://127.0.0.1:{backend_port}/api/health', timeout=2)
            f = httpx.get(f'http://127.0.0.1:{frontend_port}/', timeout=2)
            if h.status_code == 200 and f.status_code == 200 and h.json().get('llm_state') in ('warm', 'not configured', 'unavailable'):
                return backend, frontend
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    stop_servers(backend, frontend)
    raise RuntimeError('Dev servers did not become healthy within 120s')


def stop_servers(*procs):
    for proc in procs:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


def main():
    manager = 'browser_' + secrets.token_hex(5)
    curator = 'browser_' + secrets.token_hex(5)
    manager_password, curator_password, curator_reset_password, new_password = (secrets.token_urlsafe(32) for _ in range(4))
    con = configured_connection()
    fixture = ROOT / 'logs' / ('access_browser_' + manager + '.pdf')
    variants = {name: ROOT / 'logs' / ('access_browser_' + manager + '_' + name + '.pdf')
                for name in ('renamed', 'edited', 'corrupt', 'spoofed', 'empty', 'encrypted', 'oversize')}
    scan_ids_file = ROOT / 'logs' / 'access_browser_scan_ids.json'
    dashboard_file = ROOT / 'logs' / 'access_browser_dashboard.json'
    upload_id_file = ROOT / 'logs' / 'access_browser_uploaded_id.txt'
    expire_signal = ROOT / 'logs' / 'access_browser_expire_ready.txt'
    expired_done = ROOT / 'logs' / 'access_browser_expire_done.txt'
    for f in (scan_ids_file, dashboard_file, upload_id_file, expire_signal, expired_done):
        f.unlink(missing_ok=True)
    backend_proc = None
    frontend_proc = None
    try:
        with con.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM users')
            if cur.fetchone()[0]:
                print('SKIP: manager already exists; Playwright temporary bootstrap was not used')
                return
        con.commit()
        with con.cursor() as cur:
            baseline = {}
            for table in ('audit_log', 'scan_events', 'qa_log', 'qa_sources', 'feedback', 'upload_log',
                          'problem_reports', 'artifact_catalog', 'conversations', 'settings', 'email_outbox',
                          'curator_tasks'):
                cur.execute(f'SELECT COUNT(*) FROM {table}')
                baseline[table] = cur.fetchone()[0]
        with sqlite3.connect(ROOT / 'data' / 'museum.db') as db:
            baseline_artifacts = db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0]
        con.commit()

        backend_proc, frontend_proc = start_servers(8001, 5174)
        with httpx.Client(base_url='http://127.0.0.1:8001', timeout=20) as client:
            response = client.post('/api/auth/bootstrap', json={'username': manager, 'password': manager_password})
            assert response.status_code == 200, response.status_code
        document = fitz.open()
        page = document.new_page()
        title = 'Browser Study Textile ' + manager
        unique = secrets.token_hex(6)
        page.insert_textbox(fitz.Rect(50, 60, 520, 700), title + '\n'
            'MATERIALS AND TECHNIQUE\npainted brass and glass\nDATE\n1917\n'
            + (f'This museum collection instrument {unique} records a painted brass lunar dial with a glass pointer. '
               'A curator used it in a gallery lesson about astronomy, calibration and engraved orbit marks. ' * 5), fontsize=12)
        fixture.write_bytes(document.tobytes())
        variants['renamed'].write_bytes(fixture.read_bytes())
        edited = fitz.open(stream=fixture.read_bytes(), filetype='pdf')
        edited[0].insert_text((65, 720), 'Additional curator note: the lunar dial remains intact.', fontsize=11)
        variants['edited'].write_bytes(edited.tobytes())
        edited.close()
        variants['corrupt'].write_bytes(b'%PDF-1.7\ncorrupt document body')
        variants['spoofed'].write_bytes(b'This is plain text, not a PDF.')
        blank = fitz.open(); blank.new_page(); variants['empty'].write_bytes(blank.tobytes()); blank.close()
        encrypted = fitz.open(stream=fixture.read_bytes(), filetype='pdf')
        variants['encrypted'].write_bytes(encrypted.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw=secrets.token_urlsafe(24), user_pw=secrets.token_urlsafe(24)))
        encrypted.close()
        from backend.app import config
        variants['oversize'].write_bytes(b'%PDF-1.7\n' + b'X' * (config.UPLOAD_MAX_MB * 1024 * 1024 + 1))
        document.close()

        environment = os.environ.copy()
        environment.update(
            BASE_URL='http://127.0.0.1:5174',
            TEST_MANAGER_USER=manager, TEST_MANAGER_PASS=manager_password,
            TEST_CURATOR_USER=curator, TEST_CURATOR_PASS=curator_password,
            TEST_CURATOR_RESET_PASS=curator_reset_password, TEST_CURATOR_NEW_PASS=new_password,
            TEST_PDF=str(fixture), TEST_QR=str(ROOT / 'data' / 'qrs' / 'CMA-101358.png'),
            TEST_VARIANTS=json.dumps({name: str(path) for name, path in variants.items()}),
            TEST_SCAN_IDS_FILE=str(scan_ids_file), TEST_DASHBOARD_FILE=str(dashboard_file),
            TEST_UPLOAD_ID_FILE=str(upload_id_file),
            TEST_SETTINGS_EMPTY='1' if baseline['settings'] == 0 else '0',
            NODE_PATH=str(ROOT / 'frontend' / 'node_modules'),
        )
        node = shutil.which('node')
        with (ROOT / 'logs' / 'access_browser_playwright.log').open('w', encoding='utf8') as log:
            completed = subprocess.run([node, str(ROOT / 'scripts' / 'e2e_access_roles.cjs')],
                cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=600)
        if completed.returncode:
            raise RuntimeError('Playwright flow failed; see ignored logs/access_browser_playwright.log')
        uploaded_id = upload_id_file.read_text(encoding='utf8').strip()
        assert re.fullmatch(r'UPL-\d+', uploaded_id)
        with sqlite3.connect(ROOT / 'data' / 'museum.db') as db:
            row = db.execute('SELECT pdf,publication FROM artifacts WHERE id=?', (uploaded_id,)).fetchone()
        assert row and row[1] == 'published', 'Live manager approval did not publish the artifact'
        with fitz.open(ROOT / 'data' / 'documents' / row[0]) as stamped:
            assert len(stamped) >= 2 and 'MUSEUM-GUIDE-UPLOAD-QR' in stamped[-1].get_text(), 'QR is not on the last PDF page'
            assert all('MUSEUM-GUIDE-UPLOAD-QR' not in page.get_text() for page in list(stamped)[:-1])

        con.commit()
        summary = json.loads(dashboard_file.read_text(encoding='utf8'))
        start = date.fromisoformat(summary['date_range']['from'])
        end = date.fromisoformat(summary['date_range']['to']) + timedelta(days=1)
        with con.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM scan_events WHERE created_at >= %s AND created_at < %s', (start, end))
            assert summary['scan_count'] == cur.fetchone()[0], 'Dashboard scan count differs from SQL'
            cur.execute('SELECT DATE(created_at), COUNT(DISTINCT session_hash), COUNT(*) FROM scan_events '
                        'WHERE created_at >= %s AND created_at < %s GROUP BY DATE(created_at)', (start, end))
            sql_days = {str(day): (visitors, scans) for day, visitors, scans in cur.fetchall()}
            assert {str(row['day']): (row['visitors'], row['scans']) for row in summary['visitors_per_day']} == sql_days
            cur.execute('SELECT answer_status, COUNT(*) FROM qa_log WHERE created_at >= %s AND created_at < %s '
                        'GROUP BY answer_status', (start, end))
            sql_answers = dict(cur.fetchall())
            assert summary['chatbot']['total'] == sum(sql_answers.values()), 'Dashboard Q&A count differs from SQL'
            for status, key in (('answered', 'answered'), ('refused', 'refused'), ('error', 'errors')):
                assert summary['chatbot'][key] == sql_answers.get(status, 0), f'Dashboard {key} differs from SQL'
            cur.execute('SELECT COUNT(*) FROM problem_reports WHERE created_at >= %s AND created_at < %s', (start, end))
            assert summary['problem_reports'] == cur.fetchone()[0], 'Dashboard report count differs from SQL'
        con.commit()

        # C3 & F1: Restart backend + frontend, verify uploaded artifact QR scan/chat in fresh guest browser & 401 session expiry
        stop_servers(backend_proc, frontend_proc)
        backend_proc, frontend_proc = start_servers(8001, 5174)
        post_env = {
            **environment,
            'TEST_UPLOAD_ID': uploaded_id,
            'TEST_UPLOAD_QR': str(ROOT / 'data' / 'qrs' / f'{uploaded_id}.png'),
            'TEST_EXPIRE_SIGNAL': str(expire_signal),
            'TEST_EXPIRED_DONE': str(expired_done),
        }
        with (ROOT / 'logs' / 'access_browser_playwright.log').open('a', encoding='utf8') as log:
            post_proc = subprocess.Popen([node, str(ROOT / 'scripts' / 'e2e_access_roles.cjs'), '--post-restart'],
                                         cwd=ROOT, env=post_env, stdout=log, stderr=subprocess.STDOUT)
            sig_deadline = time.monotonic() + 180
            while post_proc.poll() is None and not expire_signal.exists() and time.monotonic() < sig_deadline:
                time.sleep(0.2)
            if expire_signal.exists():
                con.commit()
                with con.cursor() as cur:
                    cur.execute('DELETE FROM user_sessions WHERE user_id=(SELECT id FROM users WHERE username=%s)', (manager,))
                con.commit()
                expired_done.write_text('done', encoding='utf8')
            assert post_proc.wait(timeout=60) == 0, 'Post-restart / session-expiry Playwright flow failed'

        con.commit()
        with con.cursor() as cur:
            for table in baseline:
                cur.execute(f'SELECT COUNT(*) FROM {table}')
                assert cur.fetchone()[0] >= baseline[table], f'{table} did not retain baseline rows'
            # E1 full audit check
            cur.execute('SELECT action, result FROM audit_log WHERE target IN (%s,%s) OR user_id IN '
                        '(SELECT id FROM users WHERE username IN (%s,%s))', (manager, curator, manager, curator))
            actions = cur.fetchall()
            action_names = {a for a, _ in actions}
            for req_action in ('login', 'logout', 'user_create', 'user_change', 'dashboard_question',
                               'question_review', 'curator_task_create', 'report_update', 'upload'):
                assert req_action in action_names, f'Missing audit_log action {req_action}: {actions}'
            assert ('login', 'denied') in actions and ('login', 'ok') in actions, 'Missing denied/ok login audit rows'
            if baseline['settings'] == 0:
                cur.execute('SELECT id FROM users WHERE username=%s', (manager,))
                manager_id = cur.fetchone()[0]
                cur.execute('SELECT COUNT(*) FROM settings WHERE updated_by=%s', (manager_id,))
                assert cur.fetchone()[0] >= 6, 'Manager settings were not saved'
                cur.execute("SELECT COUNT(*) FROM audit_log WHERE user_id=%s AND action='settings_change'", (manager_id,))
                assert cur.fetchone()[0] >= 2, 'Settings changes were not audited'
            cur.execute('SELECT COUNT(*) FROM upload_log WHERE user_id=(SELECT id FROM users WHERE username=%s)', (curator,))
            assert cur.fetchone()[0] > 0, 'Curator upload row missing'
            cur.execute('SELECT status, resolution_note FROM problem_reports WHERE message=%s', ('Museum browser role check ' + manager,))
            rep_row = cur.fetchone()
            assert rep_row == ('resolved', 'Verified and resolved'), f'Problem report update mismatch: {rep_row}'
            cur.execute('SELECT role,COUNT(*) FROM qa_log WHERE question=%s GROUP BY role',
                        ('What material is this object made from? Verification ' + manager,))
            roles = dict(cur.fetchall())
            assert roles == {'AUDIENCE': 1, 'CURATOR': 1, 'MANAGER': 1}, f'Role Q&A attribution differs: {roles}'
            narrative_q = 'What appears behind Shah Jahan\u2019s nape? Verification ' + manager
            cur.execute('SELECT id, answer, crag_band, faithfulness, est_accuracy, hallucination_flag, retrieval_ms, ttft_ms, total_ms '
                        'FROM qa_log WHERE question=%s', (narrative_q,))
            nrow = cur.fetchone()
            assert nrow and nrow[1] and nrow[2] and nrow[3] is not None and nrow[5] and nrow[6] is not None and nrow[7] is not None and nrow[8] > 0, f'Narrative QA fields incomplete: {nrow}'
            cur.execute('SELECT COUNT(*) FROM qa_sources WHERE qa_id=%s', (nrow[0],))
            assert cur.fetchone()[0] >= 1, 'Narrative qa_sources missing'
            cur.execute('SELECT COUNT(*) FROM qa_log WHERE question=%s AND reviewed_at IS NOT NULL',
                        ('Who won the cricket world cup? Verification ' + manager,))
            assert cur.fetchone()[0] >= 1, 'Manager review was not saved'
            cur.execute('SELECT COUNT(*) FROM curator_tasks WHERE qa_id IN '
                        '(SELECT id FROM qa_log WHERE question=%s)',
                        ('Who won the cricket world cup? Verification ' + manager,))
            assert cur.fetchone()[0] == 1, 'Curator task was not saved'
            cur.execute('SELECT COUNT(*) FROM feedback f JOIN qa_log q ON q.id=f.qa_id '
                        'WHERE q.question=%s AND f.rating=1',
                        ('What material is this object made from? Verification ' + manager,))
            assert cur.fetchone()[0] == 1, 'Guest thumbs-up row missing'
        con.commit()
        print('OK: live dashboard counts equal direct SQL; E1 full audit, C3 restart & F1 401 expiry verified')
    finally:
        stop_servers(backend_proc, frontend_proc)
        con.rollback()
        with con.cursor() as cur:
            if scan_ids_file.is_file():
                scan_ids = json.loads(scan_ids_file.read_text(encoding='utf8'))
                for scan_id in scan_ids:
                    if re.fullmatch(r'[0-9a-f]{32}', str(scan_id)):
                        cur.execute('DELETE FROM scan_events WHERE id=%s', (scan_id,))
            cur.execute('SELECT id FROM users WHERE username IN (%s,%s)', (manager, curator))
            ids = [item[0] for item in cur.fetchall()]
            artifacts = []
            if ids:
                marks = ','.join(['%s'] * len(ids))
                cur.execute(f"SELECT artifact_id FROM upload_log WHERE user_id IN ({marks}) AND status='UNIQUE'", ids)
                artifacts = [row[0] for row in cur.fetchall() if row[0]]
                cur.execute(f'DELETE FROM user_sessions WHERE user_id IN ({marks})', ids)
                cur.execute(f'DELETE FROM scan_events WHERE user_id IN ({marks})', ids)
                cur.execute(f'DELETE FROM audit_log WHERE user_id IN ({marks})', ids)
                if 'baseline' in locals() and baseline.get('settings') == 0:
                    cur.execute(f'DELETE FROM settings WHERE updated_by IN ({marks})', ids)
                cur.execute(f'DELETE FROM users WHERE id IN ({marks})', ids)
        con.commit()
        from ingest.manage import manage_artifact
        for ident in artifacts:
            manage_artifact(ident, 'delete', ROOT / 'data')
        disposable = cleanup_browser_artifacts(ROOT / 'data', manager)
        report_messages = ('Museum browser role check ' + manager,
                           'The museum guide browser access flow is being checked.')
        with con.cursor() as cur:
            questions = ('What material is this object made from? Verification ' + manager,
                         'What appears behind Shah Jahan\u2019s nape? Verification ' + manager,
                         'Who won the cricket world cup? Verification ' + manager,
                         'What materials are recorded? Verification upload ' + manager)
            if disposable:
                marks = ','.join(['%s'] * len(disposable))
                cur.execute(f'SELECT id,conversation_id FROM qa_log WHERE question IN (%s,%s,%s,%s) OR artifact_id IN ({marks})',
                            (*questions, *disposable))
            else:
                cur.execute('SELECT id,conversation_id FROM qa_log WHERE question IN (%s,%s,%s,%s)', questions)
            qa_rows = cur.fetchall()
            for qa_id, conversation_id in qa_rows:
                cur.execute('DELETE FROM curator_tasks WHERE qa_id=%s', (qa_id,))
                cur.execute('DELETE FROM qa_sources WHERE qa_id=%s', (qa_id,))
                cur.execute('DELETE FROM feedback WHERE qa_id=%s', (qa_id,))
                cur.execute('DELETE FROM qa_log WHERE id=%s', (qa_id,))
                cur.execute('DELETE FROM conversations WHERE id=%s AND NOT EXISTS '
                            '(SELECT 1 FROM qa_log WHERE conversation_id=%s)', (conversation_id, conversation_id))
            cur.execute('DELETE FROM audit_log WHERE target IN (%s,%s)', (manager, curator))
            if disposable:
                marks = ','.join(['%s'] * len(disposable))
                cur.execute(f'DELETE FROM upload_log WHERE artifact_id IN ({marks})', disposable)
                cur.execute(f'DELETE FROM scan_events WHERE artifact_id IN ({marks})', disposable)
                cur.execute(f'DELETE FROM artifact_catalog WHERE id IN ({marks})', disposable)
            if ids:
                marks = ','.join(['%s'] * len(ids))
                cur.execute(f'DELETE FROM upload_log WHERE user_id IN ({marks})', ids)
            cur.execute('SELECT session_hash FROM problem_reports WHERE message IN (%s,%s)', report_messages)
            sessions = [row[0] for row in cur.fetchall()]
            if sessions:
                marks = ','.join(['%s'] * len(sessions))
                cur.execute(f'DELETE FROM scan_events WHERE session_hash IN ({marks})', sessions)
            cur.execute('DELETE FROM email_outbox WHERE report_id IN '
                        '(SELECT id FROM problem_reports WHERE message IN (%s,%s))', report_messages)
            cur.execute('DELETE FROM problem_reports WHERE message IN (%s,%s)', report_messages)
        con.commit()
        if 'baseline' in locals():
            with con.cursor() as cur:
                for table, count in baseline.items():
                    cur.execute(f'SELECT COUNT(*) FROM {table}')
                    assert cur.fetchone()[0] == count, f'Test cleanup changed {table} count'
            with sqlite3.connect(ROOT / 'data' / 'museum.db') as db:
                assert db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0] == baseline_artifacts
            print('OK: temporary MySQL/SQLite row counts returned to baseline')
        con.close()
        fixture.unlink(missing_ok=True)
        for path in variants.values():
            path.unlink(missing_ok=True)
        for f in (scan_ids_file, dashboard_file, upload_id_file, expire_signal, expired_done):
            f.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
