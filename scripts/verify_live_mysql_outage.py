"""Verify live FastAPI public endpoints survive a real MySQL TCP outage and replay JSONL buffer."""
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.qa_logging import configured_connection


class TcpRelay:
    def __init__(self, target_host='127.0.0.1', target_port=3306):
        self.target_host = target_host
        self.target_port = target_port
        self.sock = None
        self.port = None
        self.running = False
        self.conns = []
        self.thread = None

    def start(self, port=0):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', port))
        self.sock.listen(16)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.running = True
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()
        return self.port

    def _pipe(self, src, dst):
        try:
            while self.running:
                data = src.recv(4096)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.close()
                except OSError:
                    pass

    def _accept_loop(self):
        while self.running:
            try:
                client, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                upstream = socket.create_connection((self.target_host, self.target_port), timeout=2)
            except OSError:
                client.close()
                continue
            self.conns.extend([client, upstream])
            threading.Thread(target=self._pipe, args=(client, upstream), daemon=True).start()
            threading.Thread(target=self._pipe, args=(upstream, client), daemon=True).start()

    def stop(self):
        self.running = False
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        for s in self.conns:
            try:
                s.close()
            except OSError:
                pass
        self.conns.clear()
        if self.thread:
            self.thread.join(timeout=2)


def main():
    relay = TcpRelay()
    proxy_port = relay.start()
    backend_port = 8002
    marker = 'outage_probe_' + secrets.token_hex(5)
    report_msg = f'Live MySQL outage verification {marker}'
    env = os.environ.copy()
    env.update({
        'MYSQL_PORT': str(proxy_port),
        'ENABLE_LOCAL_MODELS': 'false',
        'LLM_BASE_URL': '',
        'LLM_MODEL': '',
        'UPLOAD_ENABLED': 'false',
    })
    proc = subprocess.Popen(
        [sys.executable, '-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', str(backend_port)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    buffer_file = ROOT / 'logs' / 'qa_buffer.jsonl'
    replay_file = ROOT / 'logs' / 'qa_buffer.replay.jsonl'
    try:
        base = f'http://127.0.0.1:{backend_port}'
        deadline = time.monotonic() + 30
        with httpx.Client(base_url=base, timeout=10) as client:
            while time.monotonic() < deadline:
                try:
                    r = client.get('/api/health')
                    if r.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.2)
            else:
                raise RuntimeError('Outage test backend failed to start')

            # Drop the MySQL connection completely
            relay.stop()
            time.sleep(0.3)

            m = client.post('/api/match', json={'payload': 'CMA-101358', 'source': 'camera'})
            assert m.status_code == 200, m.text
            a = client.get('/api/artifacts/CMA-101358')
            assert a.status_code == 200, a.text
            c = client.post('/api/chat', json={
                'artifact_id': 'CMA-101358',
                'question': f'What materials were used? {marker}',
                'session_id': marker,
            })
            assert c.status_code == 200 and 'event: done' in c.text and 'event: scores' in c.text
            rep = client.post('/api/reports', data={
                'category': 'other',
                'message': report_msg,
                'page_url': 'http://127.0.0.1:5174/artifact/CMA-101358',
            })
            assert rep.status_code == 202, rep.text

            buf_deadline = time.monotonic() + 8
            while time.monotonic() < buf_deadline and not buffer_file.exists():
                time.sleep(0.1)
            assert buffer_file.exists(), 'Expected logs/qa_buffer.jsonl to buffer events during MySQL outage'
            buffered_text = buffer_file.read_text(encoding='utf8')
            assert marker in buffered_text

            # Restore MySQL connectivity on the same port
            relay.start(port=proxy_port)
            rep_deadline = time.monotonic() + 12
            while time.monotonic() < rep_deadline and (buffer_file.exists() or replay_file.exists()):
                time.sleep(0.1)
            assert not buffer_file.exists() and not replay_file.exists(), 'Buffer did not replay after MySQL returned'

        time.sleep(0.5)
        con = configured_connection()
        try:
            with con.cursor() as cur:
                cur.execute('SELECT id, conversation_id FROM qa_log WHERE question LIKE %s', ('%' + marker,))
                qa_rows = cur.fetchall()
                assert len(qa_rows) == 1, f'Expected 1 replayed qa_log row, got {len(qa_rows)}'
                cur.execute('SELECT id, session_hash FROM problem_reports WHERE message=%s', (report_msg,))
                rep_rows = cur.fetchall()
                assert len(rep_rows) == 1, f'Expected 1 replayed problem_reports row, got {len(rep_rows)}'
            print('OK: live MySQL outage survived (match/artifact/chat/report 200/202), JSONL buffered & replayed into MySQL')
        finally:
            con.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        relay.stop()
        con = configured_connection()
        try:
            with con.cursor() as cur:
                cur.execute('SELECT id, conversation_id FROM qa_log WHERE question LIKE %s', ('%' + marker,))
                for qa_id, conv_id in cur.fetchall():
                    cur.execute('DELETE FROM qa_sources WHERE qa_id=%s', (qa_id,))
                    cur.execute('DELETE FROM qa_log WHERE id=%s', (qa_id,))
                    cur.execute('DELETE FROM conversations WHERE id=%s AND NOT EXISTS (SELECT 1 FROM qa_log WHERE conversation_id=%s)', (conv_id, conv_id))
                cur.execute('SELECT session_hash FROM problem_reports WHERE message=%s', (report_msg,))
                sessions = [r[0] for r in cur.fetchall()]
                if sessions:
                    cur.execute('DELETE FROM scan_events WHERE session_hash IN (' + ','.join(['%s'] * len(sessions)) + ')', sessions)
                from backend.app.qa_logging import session_hash
                from backend.app import config
                sh = session_hash(marker, config.MYSQL_SESSION_SALT)
                cur.execute('DELETE FROM scan_events WHERE session_hash=%s', (sh,))
                cur.execute('DELETE FROM problem_reports WHERE message=%s', (report_msg,))
            con.commit()
        finally:
            con.close()


if __name__ == '__main__':
    main()
