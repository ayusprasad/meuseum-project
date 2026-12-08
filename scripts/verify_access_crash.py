"""Isolated mid-persist kill and MySQL JSONL replay proof."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path

from backend.app.qa_logging import QALogger, configured_connection

ROOT = Path(__file__).resolve().parents[1]
CHILD = r'''
import hashlib, json, os, sys, time
from pathlib import Path
import numpy as np
import pymupdf as fitz
from backend.app import config
import ingest.runtime as runtime
data = Path(sys.argv[1]); marker = data / 'first_file_moved.marker'
config.DATA = data; config.UPLOAD_DIR = data / 'uploads'; config.UPLOAD_REQUIRE_ADMIN_APPROVAL = False
os.environ['DATASET_DIR'] = str(data)
class Embed:
    def encode(self, texts, **kw):
        rows=[]
        for text in texts:
            seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], 'little')
            value=np.random.default_rng(seed).normal(size=384)
            rows.append(value/np.linalg.norm(value))
        return np.asarray(rows,dtype='float32')
doc=fitz.open(); page=doc.new_page()
page.insert_textbox(fitz.Rect(50,60,520,700),
 'Crash Probe Museum Artifact. This collection document records an original indigo textile study. '
 + ('A unique zigzag thread and amber loop are noted in the museum archive for classroom interpretation. '*6),fontsize=12)
incoming=data/'uploads'/'incoming'; incoming.mkdir(parents=True,exist_ok=True)
source=incoming/'crash-probe.pdf'; source.write_bytes(doc.tobytes()); doc.close()
real_replace=runtime.os.replace
def interrupted(source,target):
    real_replace(source,target)
    if str(target).endswith('.pdf') and 'processed' in str(target) and 'UPL-' in str(target):
        marker.write_text('moved')
        time.sleep(60)
runtime.os.replace=interrupted
runtime.ingest_new_document(source,data=data,embed=Embed(),override_near=True)
'''


def replay_mysql(scratch):
    available = {'value': False}
    def connect():
        if not available['value']:
            raise OSError('simulated outage')
        return configured_connection()
    logger = QALogger(data_dir=scratch, connection_factory=connect, retry_seconds=.2)
    logger.start()
    artifact = 'CMA-101358'
    session = uuid.uuid4().hex
    assert logger.enqueue_scan(artifact, session, 'link', session_salt='s'*64)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not logger.buffer_path.exists():
        time.sleep(.05)
    assert logger.buffer_path.exists(), 'Outage event was not buffered'
    available['value'] = True
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and (logger.buffer_path.exists() or logger.replay_path.exists()):
        time.sleep(.05)
    logger.stop(timeout=2)
    assert not logger.buffer_path.exists() and not logger.replay_path.exists(), 'Buffer did not replay'
    con = configured_connection()
    try:
        with con.cursor() as cur:
            cur.execute('SELECT id FROM scan_events WHERE session_hash=%s',
                        (__import__('backend.app.qa_logging', fromlist=['session_hash']).session_hash(session, 's'*64),))
            row = cur.fetchone()
            assert row, 'Replayed row not in MySQL'
            cur.execute('DELETE FROM scan_events WHERE id=%s', (row[0],))
        con.commit()
    finally:
        con.close()
    return True


def main():
    logs = (ROOT / 'logs').resolve()
    scratch = Path(tempfile.mkdtemp(prefix='museum-crash-', dir=logs))
    assert scratch.resolve().is_relative_to(logs) and not scratch.is_symlink()
    try:
        shutil.copy2(ROOT / 'data' / 'museum.db', scratch / 'museum.db')
        (scratch / 'vectors').mkdir()
        shutil.copy2(ROOT / 'data' / 'vectors' / 'manifest.json', scratch / 'vectors' / 'manifest.json')
        for name in ('images','qrs'):
            (scratch / name).mkdir()
        with closing(sqlite3.connect(scratch / 'museum.db')) as db:
            original = db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0]
        child = subprocess.Popen([sys.executable, '-c', CHILD, str(scratch)], cwd=ROOT,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        marker = scratch / 'first_file_moved.marker'
        deadline = time.monotonic() + 45
        while not marker.exists() and time.monotonic() < deadline and child.poll() is None:
            time.sleep(.1)
        reached = marker.exists()
        child.kill()
        child.wait(timeout=10)
        with closing(sqlite3.connect(scratch / 'museum.db')) as db:
            integrity = db.execute('PRAGMA integrity_check').fetchone()[0]
            current = db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0]
            half_rows = db.execute("SELECT COUNT(*) FROM artifacts WHERE title LIKE 'Crash Probe%'").fetchone()[0]
        orphans = len(list((scratch / 'uploads' / 'processed').glob('UPL-*.pdf')))
        from ingest.runtime import init_uploads
        with closing(sqlite3.connect(scratch / 'museum.db')) as db:
            init_uploads(db, scratch)
        orphans_after_recovery = len(list((scratch / 'uploads' / 'processed').glob('UPL-*.pdf')))
        replayed = replay_mysql(scratch)
        result = {'kill_reached_first_file_move': reached, 'sqlite_integrity': integrity,
                  'artifact_count_unchanged': current == original, 'half_written_artifact_rows': half_rows,
                  'unreferenced_processed_pdfs_before_recovery': orphans,
                  'unreferenced_processed_pdfs_after_recovery': orphans_after_recovery,
                  'mysql_buffer_replayed': replayed}
        (ROOT / 'docs' / 'access_carryover_crash.json').write_text(json.dumps(result, indent=2), encoding='utf8')
        print(json.dumps(result))
        assert reached and integrity == 'ok' and current == original and half_rows == 0 and orphans_after_recovery == 0 and replayed
    finally:
        assert scratch.resolve().is_relative_to(logs) and not scratch.is_symlink()
        for attempt in range(20):
            try:
                shutil.rmtree(scratch)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(.25)


if __name__ == '__main__':
    main()
