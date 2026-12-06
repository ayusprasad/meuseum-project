"""SQLite WAL/busy_timeout helpers and atomic file writes."""
import json
import os
import sqlite3
import threading
import time
from pathlib import Path


def connect_db(path, readonly=False, timeout=5.0):
    db_path = Path(path)
    if readonly:
        db = sqlite3.connect(f'{db_path.as_uri()}?mode=ro', uri=True, timeout=timeout, check_same_thread=False)
        db.execute('PRAGMA busy_timeout = 5000')
        return db
    db = sqlite3.connect(str(db_path), timeout=timeout, check_same_thread=False)
    db.execute('PRAGMA busy_timeout = 5000')
    try:
        db.execute('PRAGMA journal_mode = WAL')
        db.execute('PRAGMA synchronous = NORMAL')
    except sqlite3.OperationalError:
        pass
    return db


def with_db_retry(fn, retries=3, delay=0.05):
    for attempt in range(retries):
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if ('locked' in msg or 'busy' in msg) and attempt + 1 < retries:
                time.sleep(delay * (attempt + 1))
                continue
            raise


def atomic_write_text(path, content):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f'.{target.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    try:
        with tmp.open('w', encoding='utf8') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_json(path, obj):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + '\n')
