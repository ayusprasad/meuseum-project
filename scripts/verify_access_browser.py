"""Temporary local accounts and self-managed dev lifecycle for the complete E2E proof."""
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pymupdf as fitz
from sqlalchemy import delete, func, insert, select, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import access, config
from backend.app.db import mysql as mysql_db


def cleanup_browser_artifacts(data: Path, marker: str):
    """Hard-remove only this script's disposable PDF fixtures after the UI check."""
    from ingest.runtime import folders, writer_lock
    data = data.resolve()
    removed = []
    with writer_lock(folders(data)), sqlite3.connect(data / 'museum.db') as db:
        rows = db.execute(
            "SELECT id,pdf FROM artifacts WHERE source='uploaded' AND title LIKE ?",
            ('Browser Study Textile ' + marker + '%',),
        ).fetchall()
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
            for folder, name in (
                ('uploads/processed', filename),
                ('documents', filename),
                ('images', ident + '.webp'),
                ('qrs', ident + '.png'),
                ('vectors', ident + '.faiss'),
                ('vectors', ident + '.bm25.json'),
            ):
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
        if not proc:
            continue
        if os.name == 'nt':
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


def main():
    marker = 'e2e_' + secrets.token_hex(5)
    curator = 'e2ecur_' + secrets.token_hex(4)
    manager_password = secrets.token_urlsafe(32)
    curator_password = '1234'
    curator_reset_password = secrets.token_urlsafe(32)
    new_password = 'x'
    run_started = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=2)

    fixture = ROOT / 'logs' / ('access_browser_' + marker + '.pdf')
    variants = {
        name: ROOT / 'logs' / ('access_browser_' + marker + '_' + name + '.pdf')
        for name in ('renamed', 'edited', 'corrupt', 'spoofed', 'empty', 'encrypted', 'oversize')
    }
    dashboard_file = ROOT / 'logs' / 'access_browser_dashboard.json'
    ask_file = ROOT / 'logs' / 'access_browser_ask.json'
    upload_id_file = ROOT / 'logs' / 'access_browser_uploaded_id.txt'
    expire_signal = ROOT / 'logs' / 'access_browser_expire_ready.txt'
    expired_done = ROOT / 'logs' / 'access_browser_expire_done.txt'
    for f in (dashboard_file, ask_file, upload_id_file, expire_signal, expired_done):
        f.unlink(missing_ok=True)

    backend_proc = None
    frontend_proc = None
    tracked_tables = (
        'audit_log', 'scan_events', 'qa_log', 'qa_sources', 'feedback', 'upload_log',
        'problem_reports', 'artifact_catalog', 'conversations', 'email_outbox', 'curator_tasks',
        'users', 'user_sessions',
    )
    baseline = {}
    with mysql_db.rw_connection() as conn:
        for table in tracked_tables:
            baseline[table] = int(conn.execute(text(f'SELECT COUNT(*) FROM `{table}`')).scalar() or 0)
    with sqlite3.connect(ROOT / 'data' / 'museum.db') as db:
        baseline_artifacts = int(db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0])

    try:
        backend_proc, frontend_proc = start_servers(8001, 5174)
        # Create temporary test manager without touching any existing user accounts
        with mysql_db.rw_connection() as conn:
            conn.execute(
                insert(mysql_db.users).values(
                    username=marker,
                    display_name='Temp E2E Manager',
                    password_hash=access.passwords.hash(manager_password),
                    role='MANAGER',
                    is_active=True,
                    must_change_password=False,
                    created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                )
            )

        document = fitz.open()
        page = document.new_page()
        title = 'Browser Study Textile ' + marker
        unique = secrets.token_hex(6)
        page.insert_textbox(
            fitz.Rect(50, 60, 520, 700),
            title + '\nMATERIALS AND TECHNIQUE\npainted brass and glass\nDATE\n1917\n'
            + (f'This museum collection instrument {unique} records a painted brass lunar dial with a glass pointer. '
               'A curator used it in a gallery lesson about astronomy, calibration and engraved orbit marks. ' * 5),
            fontsize=12,
        )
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
        variants['encrypted'].write_bytes(encrypted.tobytes(
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw=secrets.token_urlsafe(24), user_pw=secrets.token_urlsafe(24),
        ))
        encrypted.close()
        variants['oversize'].write_bytes(b'%PDF-1.7\n' + b'X' * (config.UPLOAD_MAX_MB * 1024 * 1024 + 1))
        document.close()

        environment = os.environ.copy()
        environment.update(
            BASE_URL='http://127.0.0.1:5174',
            TEST_MANAGER_USER=marker, TEST_MANAGER_PASS=manager_password,
            TEST_CURATOR_USER=curator, TEST_CURATOR_PASS=curator_password,
            TEST_CURATOR_RESET_PASS=curator_reset_password, TEST_CURATOR_NEW_PASS=new_password,
            TEST_PDF=str(fixture), TEST_QR=str(ROOT / 'data' / 'qrs' / 'CMA-101358.png'),
            TEST_VARIANTS=json.dumps({name: str(path) for name, path in variants.items()}),
            TEST_DASHBOARD_FILE=str(dashboard_file),
            TEST_ASK_FILE=str(ask_file),
            TEST_UPLOAD_ID_FILE=str(upload_id_file),
            NODE_PATH=str(ROOT / 'frontend' / 'node_modules'),
        )
        node = shutil.which('node')
        with (ROOT / 'logs' / 'access_browser_playwright.log').open('w', encoding='utf8') as log:
            completed = subprocess.run(
                [node, str(ROOT / 'scripts' / 'e2e_access_roles.cjs')],
                cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=600,
            )
        if completed.returncode:
            raise RuntimeError('Playwright flow failed; see ignored logs/access_browser_playwright.log')

        uploaded_id = upload_id_file.read_text(encoding='utf8').strip()
        assert re.fullmatch(r'UPL-\d+', uploaded_id)
        with sqlite3.connect(ROOT / 'data' / 'museum.db') as db:
            row = db.execute('SELECT pdf,publication FROM artifacts WHERE id=?', (uploaded_id,)).fetchone()
        assert row and row[1] == 'published', 'Live manager approval did not publish the artifact'
        with fitz.open(ROOT / 'data' / 'documents' / row[0]) as stamped:
            assert len(stamped) >= 2 and 'MUSEUM-GUIDE-UPLOAD-QR' in stamped[-1].get_text(), 'QR is not on the last PDF page'
            assert all('MUSEUM-GUIDE-UPLOAD-QR' not in p.get_text() for p in list(stamped)[:-1])

        # Assert Dashboard UI summary & Ask-the-dashboard SQL answers equal direct MySQL SQL
        summary = json.loads(dashboard_file.read_text(encoding='utf8'))
        ask_results = json.loads(ask_file.read_text(encoding='utf8'))
        start = date.fromisoformat(summary['date_range']['from'])
        end = date.fromisoformat(summary['date_range']['to']) + timedelta(days=1)

        with mysql_db.rw_connection() as conn:
            se = mysql_db.scan_events
            ql = mysql_db.qa_log
            pr = mysql_db.problem_reports
            assert summary['scan_count'] == int(conn.execute(
                select(func.count(se.c.id)).where(se.c.created_at >= start, se.c.created_at < end)
            ).scalar() or 0)
            sql_days = {
                str(d): (int(v), int(s))
                for d, v, s in conn.execute(
                    select(func.date(se.c.created_at), func.count(func.distinct(se.c.session_hash)), func.count(se.c.id))
                    .where(se.c.created_at >= start, se.c.created_at < end)
                    .group_by(func.date(se.c.created_at))
                ).all()
            }
            assert {str(r['day']): (int(r['visitors']), int(r['scans'])) for r in summary['visitors_per_day']} == sql_days
            sql_answers = dict(conn.execute(
                select(ql.c.answer_status, func.count(ql.c.id))
                .where(ql.c.created_at >= start, ql.c.created_at < end)
                .group_by(ql.c.answer_status)
            ).all())
            assert summary['chatbot']['total'] == sum(int(v) for v in sql_answers.values())
            for status, key in (('answered', 'answered'), ('refused', 'refused'), ('error', 'errors')):
                assert summary['chatbot'][key] == int(sql_answers.get(status, 0))
            assert summary['problem_reports'] == int(conn.execute(
                select(func.count(pr.c.id)).where(pr.c.created_at >= start, pr.c.created_at < end)
            ).scalar() or 0)

            # Verify Ask the dashboard results vs direct MySQL SQL
            today = datetime.now(timezone.utc).date()
            today_start = datetime.combine(today, datetime.min.time())
            today_end = datetime.combine(today + timedelta(days=1), datetime.min.time())
            direct_scans_today = int(conn.execute(
                select(func.count(se.c.id)).where(se.c.created_at >= today_start, se.c.created_at < today_end)
            ).scalar() or 0)
            assert int(ask_results['how many scans today?']['rows'][0]['scans']) == direct_scans_today

            direct_least = [
                (r[0], int(r[1])) for r in conn.execute(text(
                    'SELECT a.id, COUNT(s.id) AS scans FROM artifact_catalog a '
                    'LEFT JOIN scan_events s ON s.artifact_id=a.id GROUP BY a.id, a.title ORDER BY scans ASC, a.title ASC LIMIT 10'
                )).all()
            ]
            ask_least = [(r['id'], int(r['scans'])) for r in ask_results['what is the least visited artifact?']['rows'][:10]]
            assert ask_least == direct_least, f'Least visited mismatch: {ask_least} != {direct_least}'

            direct_top_q = conn.execute(text(
                'SELECT LOWER(TRIM(question)), COUNT(*) AS c FROM qa_log GROUP BY LOWER(TRIM(question)) ORDER BY c DESC LIMIT 1'
            )).first()
            assert ask_results['what were the most asked questions?']['rows'][0]['asked_count'] == int(direct_top_q[1])

        # Post-restart QR scan/chat + 401 session expiry UI recovery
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
            post_proc = subprocess.Popen(
                [node, str(ROOT / 'scripts' / 'e2e_access_roles.cjs'), '--post-restart'],
                cwd=ROOT, env=post_env, stdout=log, stderr=subprocess.STDOUT,
            )
            sig_deadline = time.monotonic() + 180
            while post_proc.poll() is None and not expire_signal.exists() and time.monotonic() < sig_deadline:
                time.sleep(0.2)
            if expire_signal.exists():
                with mysql_db.rw_connection() as conn:
                    sub = select(mysql_db.users.c.id).where(mysql_db.users.c.username == marker)
                    conn.execute(delete(mysql_db.user_sessions).where(mysql_db.user_sessions.c.user_id.in_(sub)))
                expired_done.write_text('done', encoding='utf8')
            assert post_proc.wait(timeout=60) == 0, 'Post-restart / session-expiry Playwright flow failed'

        print('OK: E2E proof, live Q&A + scan SSE, Ask the dashboard exact SQL, restart & 401 expiry verified')
    finally:
        stop_servers(backend_proc, frontend_proc)
        with mysql_db.rw_connection() as conn:
            u = mysql_db.users
            temp_ids = [r[0] for r in conn.execute(select(u.c.id).where(u.c.username.in_([marker, curator]))).all()]
            artifacts = []
            if temp_ids:
                ul = mysql_db.upload_log
                artifacts = [
                    r[0] for r in conn.execute(select(ul.c.artifact_id).where(ul.c.user_id.in_(temp_ids), ul.c.status == 'UNIQUE')).all()
                    if r[0]
                ]
                conn.execute(delete(mysql_db.user_sessions).where(mysql_db.user_sessions.c.user_id.in_(temp_ids)))
                conn.execute(delete(u).where(u.c.id.in_(temp_ids)))

        from ingest.manage import manage_artifact
        for ident in artifacts:
            manage_artifact(ident, 'delete', ROOT / 'data')
        disposable = cleanup_browser_artifacts(ROOT / 'data', marker)

        with mysql_db.rw_connection() as conn:
            # Remove only temporary telemetry created during this run, restoring clean zero dashboard state
            qa_ids = [r[0] for r in conn.execute(select(mysql_db.qa_log.c.id).where(mysql_db.qa_log.c.created_at >= run_started)).all()]
            if qa_ids:
                conn.execute(delete(mysql_db.curator_tasks).where(mysql_db.curator_tasks.c.qa_id.in_(qa_ids)))
                conn.execute(delete(mysql_db.qa_sources).where(mysql_db.qa_sources.c.qa_id.in_(qa_ids)))
                conn.execute(delete(mysql_db.feedback).where(mysql_db.feedback.c.qa_id.in_(qa_ids)))
                conn.execute(delete(mysql_db.qa_log).where(mysql_db.qa_log.c.id.in_(qa_ids)))
            conn.execute(delete(mysql_db.conversations).where(mysql_db.conversations.c.started_at >= run_started))
            conn.execute(delete(mysql_db.scan_events).where(mysql_db.scan_events.c.created_at >= run_started))
            conn.execute(delete(mysql_db.upload_log).where(mysql_db.upload_log.c.created_at >= run_started))
            rep_shots = [
                r[0] for r in conn.execute(select(mysql_db.problem_reports.c.screenshot_path).where(mysql_db.problem_reports.c.created_at >= run_started)).all()
                if r[0]
            ]
            for name in rep_shots:
                if re.fullmatch(r'[0-9a-f]{32}\.jpg', name):
                    (ROOT / 'data' / 'report_screenshots' / name).unlink(missing_ok=True)
            rep_ids = [r[0] for r in conn.execute(select(mysql_db.problem_reports.c.id).where(mysql_db.problem_reports.c.created_at >= run_started)).all()]
            if rep_ids:
                conn.execute(delete(mysql_db.email_outbox).where(mysql_db.email_outbox.c.report_id.in_(rep_ids)))
                conn.execute(delete(mysql_db.problem_reports).where(mysql_db.problem_reports.c.id.in_(rep_ids)))
            conn.execute(delete(mysql_db.audit_log).where(mysql_db.audit_log.c.created_at >= run_started))
            conn.execute(delete(mysql_db.curator_tasks).where(mysql_db.curator_tasks.c.created_at >= run_started))
            if disposable:
                conn.execute(delete(mysql_db.artifact_catalog).where(mysql_db.artifact_catalog.c.id.in_(disposable)))

        for path in (fixture, *variants.values(), dashboard_file, ask_file, upload_id_file, expire_signal, expired_done):
            path.unlink(missing_ok=True)
        for p in (ROOT / 'logs').glob(f'{marker}*'):
            p.unlink(missing_ok=True)
        for p in (ROOT / 'logs').glob('UPL-*_qr.png'):
            p.unlink(missing_ok=True)

        with mysql_db.rw_connection() as conn:
            after = {table: int(conn.execute(text(f'SELECT COUNT(*) FROM `{table}`')).scalar() or 0) for table in tracked_tables}
            assert after == baseline, f'MySQL counts changed after cleanup: before={baseline} after={after}'
        with sqlite3.connect(ROOT / 'data' / 'museum.db') as db:
            assert int(db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0]) == baseline_artifacts
        print('OK: all temporary test users, uploads and telemetry cleaned; counts restored:', after)


if __name__ == '__main__':
    main()
