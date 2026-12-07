"""Idempotent catalog migration and permanent artifact storage."""
import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from .sqlite_util import atomic_write_json

PUBLIC_SQL = "deleted_at IS NULL AND publication='published' AND ingest_status='ready'"
ARTIFACT_COLUMNS = 'id,pdf,hash,payload,normalized,title,details,summary,questions,confidence,issue'


def migrate_catalog(db):
    columns = {r[1] for r in db.execute('PRAGMA table_info(artifacts)')}
    additions = {'source': "TEXT NOT NULL DEFAULT 'original'", 'uploaded_at': 'REAL',
                 'deleted_at': 'REAL', 'publication': "TEXT NOT NULL DEFAULT 'published'",
                 'original_sha256': 'TEXT', 'ingest_status': "TEXT NOT NULL DEFAULT 'ready'"}
    for name, definition in additions.items():
        if name not in columns:
            db.execute(f'ALTER TABLE artifacts ADD COLUMN {name} {definition}')
    db.execute('''CREATE TABLE IF NOT EXISTS uploads (
        id INTEGER PRIMARY KEY AUTOINCREMENT, sha256 TEXT, artifact_id TEXT,
        status TEXT NOT NULL, text_hash TEXT, title TEXT, filename TEXT,
        created_at REAL NOT NULL, reason TEXT, qr_url TEXT)''')
    if 'qr_url' not in {r[1] for r in db.execute('PRAGMA table_info(uploads)')}:
        db.execute('ALTER TABLE uploads ADD COLUMN qr_url TEXT')
    db.execute("UPDATE artifacts SET source='uploaded' WHERE id GLOB 'UPL-[0-9]*'")
    db.execute("UPDATE artifacts SET uploaded_at=COALESCE((SELECT MIN(created_at) FROM uploads WHERE artifact_id=artifacts.id AND status='added'),?) WHERE source='uploaded' AND uploaded_at IS NULL", (time.time(),))
    db.execute("UPDATE artifacts SET original_sha256=COALESCE((SELECT sha256 FROM uploads WHERE artifact_id=artifacts.id AND status IN ('base','added') ORDER BY id LIMIT 1),hash) WHERE original_sha256 IS NULL")
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS artifacts_original_sha256 ON artifacts(original_sha256) WHERE original_sha256 IS NOT NULL')
    db.execute('CREATE INDEX IF NOT EXISTS uploads_sha ON uploads(sha256,status)')
    db.execute('UPDATE uploads SET qr_url=(SELECT payload FROM artifacts WHERE id=uploads.artifact_id) WHERE artifact_id IS NOT NULL AND qr_url IS NULL')
    db.commit()


def bm25_document(chunks):
    from ..rag.retrieve import terms
    return {'version': 1, 'hashes': [hashlib.sha256(c['text'].encode()).hexdigest() for c in chunks],
            'tokens': [terms(c['text']) for c in chunks]}


def ensure_footprint(db, data, upload_dir=None):
    """Copy legacy sources into the common store; preserve every original byte."""
    data = Path(data)
    documents = data / 'documents'
    documents.mkdir(parents=True, exist_ok=True)
    source = Path(os.getenv('DATASET_DIR', ''))
    uploads = Path(upload_dir or data / 'uploads')
    cursor = db.execute('SELECT id,pdf,title,details,source FROM artifacts')
    for ident, filename, title, details, origin in cursor.fetchall():
        # Never allow stored filenames to escape the document directory.
        if not filename or Path(filename).name != filename or '\\' in filename:
            continue
        target = documents / filename
        candidate = uploads / 'processed' / filename if origin == 'uploaded' else source / filename
        if not target.exists() and candidate.is_file():
            temporary = documents / ('.' + uuid.uuid4().hex + '.tmp')
            try:
                shutil.copyfile(candidate, temporary)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        lexical = data / 'vectors' / f'{ident}.bm25.json'
        if not lexical.exists():
            from ..rag.records import details_chunk
            chunks = [details_chunk({'title': title, 'details': details})]
            chunks.extend({'page': r[0], 'section': r[1], 'text': r[2]} for r in db.execute('SELECT page,section,text FROM chunks WHERE artifact_id=? ORDER BY rowid', (ident,)))
            atomic_write_json(lexical, bm25_document(chunks))


def published(record):
    return bool(record and record.get('deleted_at') is None and record.get('publication', 'published') == 'published' and record.get('ingest_status', 'ready') == 'ready')
