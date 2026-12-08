"""Incremental, serialized PDF ingestion for the API, watcher and CLI."""
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import pymupdf as fitz
import qrcode
from PIL import Image

from backend.app import config
from backend.app.db.sqlite_util import atomic_write_json, atomic_write_text, connect_db
from backend.app.db.catalog import ARTIFACT_COLUMNS, bm25_document, migrate_catalog
from backend.app.qr.util import normalize
from backend.app.rag.spans import materialize_spans
from .document import page_chunks, parse_profile

_LOCAL_LOCK = threading.Lock()
log = logging.getLogger('museum.uploads')
_SAFE_NAME = re.compile(r'[^a-zA-Z0-9._-]+')
_INJECTION = re.compile(r'ignore (?:all )?(?:previous|prior|above) instructions|reveal (?:your|the) (?:system|secret) prompt|<\s*/?\s*(?:system|assistant|instruction)', re.I)


def folders(data=None):
    root = config.UPLOAD_DIR if data is None or Path(data).resolve() == config.DATA.resolve() else Path(data) / 'uploads'
    for name in ('incoming', 'processing', 'processed', 'rejected'):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def safe_name(name):
    value = _SAFE_NAME.sub('_', str(name).replace('\\', '/').split('/')[-1]).strip('._')
    stem = value[:-4] if value.lower().endswith('.pdf') else value
    if stem.upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}:
        stem = 'document_' + stem
    return (stem[:96].rstrip('._') or 'document') + '.pdf'


def normalized_text(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def fresh_id(ids):
    numbers = [int(x[4:]) for x in ids if re.fullmatch(r'UPL-\d{6,}', x)]
    return f'UPL-{max(numbers, default=0) + 1:06d}'


def init_uploads(db, data=None):
    migrate_catalog(db)
    recover_upload_orphans(db, data)
    # Backfill the original bytes, not only the artifact hash (which may include a QR override).
    source = Path(os.getenv('DATASET_DIR', ''))
    for ident, filename, digest, title in db.execute('SELECT id,pdf,hash,title FROM artifacts'):
        if db.execute("SELECT 1 FROM uploads WHERE artifact_id=? AND status IN ('base','added')", (ident,)).fetchone():
            continue
        candidate = source / filename if source.is_dir() else None
        original_hash = hashlib.sha256(candidate.read_bytes()).hexdigest() if candidate and candidate.is_file() else digest
        db.execute('INSERT INTO uploads (sha256,artifact_id,status,title,filename,created_at) VALUES (?,?,?,?,?,?)',
                   (original_hash, ident, 'base', title, filename, time.time()))
        db.execute("UPDATE artifacts SET original_sha256=? WHERE id=? AND source='original'", (original_hash, ident))
    db.commit()


def recover_upload_orphans(db, data=None):
    """Remove UPL files published before a process kill but never committed in SQLite.

    Called under the upload writer lock. Existing (including unpublished) rows keep
    their assets. Only strictly named UPL files outside that set are considered.
    """
    data = Path(data or config.DATA)
    root = folders(data)
    known = {row[0] for row in db.execute("SELECT id FROM artifacts WHERE source='uploaded'")}
    locations = ((root / 'processed', '.pdf'), (data / 'documents', '.pdf'),
                 (data / 'images', '.webp'), (data / 'qrs', '.png'),
                 (data / 'vectors', '.faiss'), (data / 'vectors', '.bm25.json'))
    for folder, suffix in locations:
        if not folder.is_dir():
            continue
        for path in folder.glob('UPL-*' + suffix):
            match = re.match(r'^(UPL-\d{6,})(?:_|\.)', path.name)
            if match and match[1] not in known and path.is_file() and path.parent.resolve() == folder.resolve():
                path.unlink(missing_ok=True)
    manifest_path = data / 'vectors' / 'manifest.json'
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding='utf8'))
        stale = [ident for ident in manifest if re.fullmatch(r'UPL-\d{6,}', ident) and ident not in known]
        if stale:
            for ident in stale:
                del manifest[ident]
            atomic_write_json(manifest_path, manifest)


@contextmanager
def writer_lock(root):
    import msvcrt
    with _LOCAL_LOCK:
        with (root / '.upload.lock').open('a+b') as handle:
            handle.seek(0)
            handle.write(b'0')
            handle.flush()
            handle.seek(0)
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(.1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _reject(db, root, path, filename, digest, status, reason, artifact_id=None, *, outcome=None, similarity=None):
    # Keep rejection paths short; Windows sandbox/temp roots can be very deep.
    destination = root / 'rejected' / f'{uuid.uuid4().hex[:12]}.pdf'
    os.replace(path, destination)
    atomic_write_json(destination.with_name(destination.name + '.reason.json'),
                      {'filename': filename, 'status': status, 'reason': reason, 'sha256': digest})
    db.execute('INSERT INTO uploads (sha256,status,filename,created_at,reason,artifact_id,qr_url) VALUES (?,?,?,?,?,?,(SELECT payload FROM artifacts WHERE id=?))',
               (digest, status, filename, time.time(), reason, artifact_id, artifact_id))
    db.commit()
    result = {'filename': filename, 'status': status, 'artifact_id': artifact_id, 'reason': reason,
              'outcome': outcome or ('NEAR_DUPLICATE' if status == 'duplicate' else 'REJECTED'),
              'similarity': similarity, 'sha256': digest}
    if artifact_id:
        row = db.execute('SELECT pdf,publication,deleted_at FROM artifacts WHERE id=?', (artifact_id,)).fetchone()
        result.update(artifact_url=f'/artifact/{artifact_id}', pdf_url=f'/media/documents/{row[0]}',
                      publication='unpublished' if row[2] else row[1])
    return result


def _parse(raw, name):
    if not raw.startswith(b'%PDF-'):
        raise ValueError('Not a PDF (missing PDF signature)')
    if len(raw) > config.UPLOAD_MAX_MB * 1024 * 1024:
        raise ValueError(f'PDF exceeds {config.UPLOAD_MAX_MB} MB')
    try:
        doc = fitz.open(stream=raw, filetype='pdf')
        if doc.is_encrypted or not 1 <= len(doc) <= config.UPLOAD_MAX_PAGES:
            raise ValueError('Encrypted, empty, or too many pages')
        pages = [page.get_text('text') for page in doc]
        if 'MUSEUM-GUIDE-UPLOAD-QR' in pages[-1]:
            pages = pages[:-1]
        if not pages:
            raise ValueError('No museum content before the QR page')
        text = '\n'.join(pages)
        if len(text.split()) < config.UPLOAD_MIN_WORDS:
            raise ValueError(f'PDF has too little extractable text (minimum {config.UPLOAD_MIN_WORDS} words)')
        relevance = re.compile(r'\b(?:' + '|'.join(re.escape(term) for term in config.UPLOAD_RELEVANCE_TERMS) + r')\b', re.I)
        if not relevance.search(text):
            raise ValueError('PDF does not appear to describe a museum object')
        if _INJECTION.search(text):
            raise ValueError('PDF contains instructions that cannot be used as museum evidence')
        title, details = parse_profile(pages[0], '')
        title = title or (doc.metadata.get('title') or '').strip() or next((line.strip() for line in pages[0].splitlines() if len(line.strip()) > 6), name)
        details = details or {'Object type': 'Museum document'}
        return doc, pages, title[:160], details
    except (fitz.FileDataError, fitz.EmptyFileError) as exc:
        if 'doc' in locals():
            doc.close()
        raise ValueError('PDF is corrupt or unreadable') from exc
    except Exception:
        if 'doc' in locals():
            doc.close()
        raise


def _near_duplicate(db, text, embed, data=None, metrics=None):
    digest = hashlib.sha256(normalized_text(text).encode()).hexdigest()
    existing = db.execute("SELECT artifact_id FROM uploads WHERE text_hash=? AND status IN ('base','added')", (digest,)).fetchone()
    if existing:
        if metrics is not None: metrics['similarity'] = 1.0
        return digest, 'Same normalized PDF text already exists', existing[0]
    if embed is None:
        raise RuntimeError('Local embedding model unavailable; PDF cannot be checked safely')
    previous = list(db.execute('SELECT a.id,c.text FROM chunks c JOIN artifacts a ON a.id=c.artifact_id WHERE c.rowid=(SELECT MIN(rowid) FROM chunks WHERE artifact_id=a.id)'))
    if previous:
        import numpy as np
        query = np.asarray(embed.encode([' '.join(text.split()[:220])], normalize_embeddings=True, show_progress_bar=False)[0])
        fallback = []
        if data is not None:
            import faiss
            for ident, passage in previous:
                path = Path(data) / 'vectors' / f'{ident}.faiss'
                if not path.is_file():
                    fallback.append(passage)
                    continue
                try:
                    index = faiss.read_index(str(path))
                    reference = index.reconstruct(1 if index.ntotal > 1 else 0)
                    similarity = float(np.asarray(reference) @ query)
                    if similarity >= config.DUP_SIM_THRESHOLD:
                        if metrics is not None: metrics['similarity'] = similarity
                        return digest, 'Very similar museum document already exists', ident
                except (OSError, RuntimeError):
                    fallback.append(passage)
        else:
            fallback = [passage for _, passage in previous]
        if fallback:
            vectors = embed.encode(fallback, normalize_embeddings=True, show_progress_bar=False)
            scores = np.asarray(vectors) @ query
            if float(scores.max()) >= config.DUP_SIM_THRESHOLD:
                passage = fallback[int(scores.argmax())]
                ident = next(ident for ident, text in previous if text == passage)
                if metrics is not None: metrics['similarity'] = float(scores.max())
                return digest, 'Very similar museum document already exists', ident
    # Compare normalized word shingles across the complete persisted chunk sets.
    def shingles(value):
        words = normalized_text(value).split()
        return {' '.join(words[i:i+8]) for i in range(max(0, len(words)-7))}
    query_set = shingles(text)
    if query_set:
        by_artifact = {}
        for ident, passage in db.execute("SELECT artifact_id,text FROM chunks WHERE section!='details' ORDER BY artifact_id,rowid"):
            by_artifact.setdefault(ident, []).append(passage)
        for ident, passages in by_artifact.items():
            other = shingles(' '.join(passages))
            similarity = len(query_set & other) / len(query_set | other) if other else 0.0
            if similarity >= config.DUP_CHUNK_OVERLAP:
                if metrics is not None: metrics['similarity'] = similarity
                return digest, 'Overlapping museum document chunks already exist', ident
    return digest, None, None


def ingest_new_document(path, *, data=None, embed=None, original_name=None, progress=None, override_near=False):
    """Claim a PDF, validate and publish one artifact; return its status and record.

    The caller updates the live in-memory index only after this function returns.
    """
    data = Path(data or config.DATA)
    root = folders(data)
    filename = safe_name(original_name or Path(path).name)
    source = Path(path).resolve()
    if source.parent not in ((root / 'incoming').resolve(), (root / 'processing').resolve()):
        raise ValueError('Upload must be in the incoming or processing directory')
    with writer_lock(root):
        emit = progress or (lambda phase, ident=None: None)
        emit('validating')
        if not source.is_file():
            raise FileNotFoundError(source)
        claimed = root / 'processing' / f'{uuid.uuid4().hex}_{filename}'
        os.replace(source, claimed)
        db = connect_db(data / 'museum.db')
        try:
            init_uploads(db, data)
            if claimed.stat().st_size > config.UPLOAD_MAX_MB * 1024 * 1024:
                with claimed.open('rb') as handle:
                    digest = hashlib.file_digest(handle, 'sha256').hexdigest()
                return _reject(db, root, claimed, filename, digest, 'rejected', f'PDF exceeds {config.UPLOAD_MAX_MB} MB')
            raw = claimed.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            emit('checking_duplicates')
            found = db.execute('SELECT id FROM artifacts WHERE original_sha256=?', (digest,)).fetchone()
            if found:
                return _reject(db, root, claimed, filename, digest, 'duplicate', 'Exact PDF already exists', found[0], outcome='EXACT_DUPLICATE', similarity=1.0)
            try:
                doc, pages, title, details = _parse(raw, filename)
                accession = details.get('Accession number')
                duplicate_metrics = {}
                text_hash, near, near_id = _near_duplicate(db, '\n'.join(pages), embed, data, duplicate_metrics)
                if near and not override_near:
                    return _reject(db, root, claimed, filename, digest, 'duplicate', near, near_id,
                                   outcome='NEAR_DUPLICATE', similarity=duplicate_metrics.get('similarity'))
                for existing_id, existing_title, existing_details in db.execute('SELECT id,title,details FROM artifacts'):
                    existing_accession = json.loads(existing_details or '{}').get('Accession number')
                    if not override_near and (title.strip().casefold() == existing_title.strip().casefold() or
                            accession and existing_accession and accession.strip().casefold() == existing_accession.strip().casefold()):
                        return _reject(db, root, claimed, filename, digest, 'rejected',
                                       'Title or accession number conflicts with an existing artifact', existing_id,
                                       outcome='CONFLICT')
                if len(doc) != len(pages):
                    raise ValueError('QR-stamped PDF does not match an existing artifact')
                ident = fresh_id(r[0] for r in db.execute('SELECT id FROM artifacts'))
                emit('indexing', ident)
                payload = f'{config.UPLOAD_QR_BASE_URL}/artifact/{ident}'
                chunks = list(page_chunks(pages, ident))
                if not chunks:
                    raise ValueError('No searchable text chunks found')
                summary = f'{title} is an object in the museum collection. ' + ('The record dates it to ' + details['Date'] + '.' if details.get('Date') else 'Explore its catalogue record below.')
                questions = ['What does this document say about the object?', 'What material is the object made from?']
                if os.getenv('ENRICH_WITH_LLM', 'false').lower() == 'true':
                    from .enrich import enrich_one
                    details, summary, questions = enrich_one('\n'.join(pages), details, summary, questions)
                slug = _SAFE_NAME.sub('-', Path(filename).stem).strip('-')[:60] or 'document'
                emit('registering', ident)
                output_name = f'{ident}_{slug}.pdf'
                qr_buffer = io.BytesIO()
                qrcode.make(payload).save(qr_buffer, format='PNG')
                qr_bytes = qr_buffer.getvalue()
                last = doc.new_page(width=595, height=842)
                last.insert_text((72, 72), 'MUSEUM-GUIDE-UPLOAD-QR', fontsize=9)
                last.insert_text((72, 110), ident, fontsize=18)
                last.insert_textbox(fitz.Rect(72, 130, 520, 205), title, fontsize=13)
                last.insert_image(fitz.Rect(165, 260, 430, 525), stream=qr_bytes)
                record = (ident, output_name, digest, payload, normalize(payload), title,
                          json.dumps(details, ensure_ascii=False), summary, json.dumps(questions), 'high', '')
                with tempfile.TemporaryDirectory(dir=root / 'processing') as temp:
                    temp = Path(temp)
                    pdf_tmp = temp / output_name
                    pdf_tmp.write_bytes(doc.tobytes(garbage=4, deflate=True))
                    img_tmp = temp / f'{ident}.webp'
                    first = doc[0]
                    images = first.get_image_info(xrefs=True)
                    if images and images[0]['xref']:
                        picture = Image.open(io.BytesIO(doc.extract_image(images[0]['xref'])['image'])).convert('RGB')
                    else:
                        picture = Image.open(io.BytesIO(first.get_pixmap(matrix=fitz.Matrix(1,1)).tobytes('png'))).convert('RGB')
                    picture.thumbnail((1200,1200))
                    picture.save(img_tmp, 'WEBP', quality=85)
                    qr_tmp = temp / f'{ident}.png'
                    qr_tmp.write_bytes(qr_bytes)
                    import faiss
                    import numpy as np
                    from backend.app.rag.records import details_chunk
                    texts = [details_chunk({'title': title, 'details': record[6]})['text']] + [c['text'] for c in chunks]
                    vectors = embed.encode(texts, normalize_embeddings=True, show_progress_bar=False).astype('float32')
                    index = faiss.IndexFlatIP(vectors.shape[1])
                    index.add(vectors)
                    vec_tmp = temp / f'{ident}.faiss'
                    faiss.write_index(index, str(vec_tmp))
                    bm25_tmp = temp / f'{ident}.bm25.json'
                    atomic_write_json(bm25_tmp, bm25_document([{'text': text} for text in texts]))
                    documents = data / 'documents'
                    documents.mkdir(exist_ok=True)
                    canonical_tmp = temp / 'canonical.pdf'
                    canonical_tmp.write_bytes(pdf_tmp.read_bytes())
                    manifest_path = data / 'vectors' / 'manifest.json'
                    manifest_bytes = manifest_path.read_text(encoding='utf8')
                    manifest = json.loads(manifest_bytes)
                    manifest[ident] = {'hash': digest, 'details_hash': hashlib.sha256(record[6].encode()).hexdigest(), 'chunks': len(texts)}
                    destinations = [(pdf_tmp, root / 'processed' / output_name), (img_tmp, data / 'images' / img_tmp.name),
                                    (qr_tmp, data / 'qrs' / qr_tmp.name), (vec_tmp, data / 'vectors' / vec_tmp.name),
                                    (canonical_tmp, documents / output_name), (bm25_tmp, data / 'vectors' / bm25_tmp.name)]
                    moved = []
                    try:
                        emit('persisting', ident)
                        db.execute('BEGIN IMMEDIATE')
                        publication = 'pending' if config.UPLOAD_REQUIRE_ADMIN_APPROVAL else 'published'
                        uploaded_at = time.time()
                        db.execute(f'INSERT INTO artifacts ({ARTIFACT_COLUMNS},source,uploaded_at,original_sha256,publication) VALUES (?,?,?,?,?,?,?,?,?,?,?,\'uploaded\',?,?,?)', (*record, uploaded_at, digest, publication))
                        db.executemany('INSERT INTO chunks VALUES (?,?,?,?)',
                                       [(c['artifact_id'],c['page'],c['section'],c['text']) for c in chunks])
                        materialize_spans(db, {ident: chunks}, commit=False)
                        db.execute('INSERT INTO uploads (sha256,artifact_id,status,text_hash,title,filename,created_at,qr_url) VALUES (?,?,?,?,?,?,?,?)',
                                   (digest, ident, 'added', text_hash, title, filename, uploaded_at, payload))
                        for temporary, final in destinations:
                            os.replace(temporary, final)
                            moved.append(final)
                        atomic_write_json(manifest_path, manifest)
                        db.commit()
                    except Exception:
                        db.rollback()
                        atomic_write_text(manifest_path, manifest_bytes)
                        for final in moved:
                            final.unlink(missing_ok=True)
                        raise
                try:
                    claimed.unlink(missing_ok=True)
                except OSError:
                    log.warning('Committed upload could not remove its processing copy')
                result = {'filename': filename, 'status': 'added', 'outcome': 'UNIQUE', 'artifact_id': ident, 'reason': None,
                          'sha256': digest,
                          'pdf_url': f'/media/documents/{output_name}', 'artifact_url': f'/artifact/{ident}', 'publication': publication}
                emit('ready' if publication == 'published' else 'pending_approval', ident)
                return result
            except ValueError as exc:
                return _reject(db, root, claimed, filename, digest, 'rejected', str(exc))
            except Exception as exc:
                log.exception('Document ingestion failed (%s)', type(exc).__name__)
                return _reject(db, root, claimed, filename, digest, 'rejected', f'Processing failed ({type(exc).__name__}); check server logs')
            finally:
                if 'doc' in locals(): doc.close()
        finally:
            db.close()
