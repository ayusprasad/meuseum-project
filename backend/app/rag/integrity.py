"""Primitives for validating provenance before a generation request.

The caller must populate vector observations at the retrieval stage; a lack of
observations is a failure, not evidence that a vector search happened.
"""
import hashlib
import sqlite3


def text_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def chunk_id(artifact_id, page, section, text):
    fields = (artifact_id, str(page), section or '', text)
    return text_hash('\0'.join(fields))


def chunk_reference(artifact_id, chunk):
    return {
        'id': chunk_id(artifact_id, chunk['page'], chunk.get('section'), chunk['text']),
        'artifact_id': artifact_id,
        'page': chunk['page'],
        'section': chunk.get('section') or '',
        'text': chunk['text'],
        'text_sha256': text_hash(chunk['text']),
    }


def pre_generation_gate(db_path, artifact_id, vector, prompt, chunks):
    """Validate full prompt chunks against fresh SQLite reads; fail closed.

    This deliberately does not accept a snippet merely because it resembles a
    database row.  Web evidence and generated/structured record text require
    separate validation and are not implemented here.
    """
    checks = []

    def check(name, ok):
        checks.append({'name': name, 'ok': bool(ok)})

    check('vector_store_queried', vector.get('queried') is True)
    check('vector_artifact_filter', vector.get('artifact_id') == artifact_id)
    check('vector_hits_nonempty', bool(vector.get('hits')))
    check('context_nonempty', bool(chunks) and bool(prompt.strip()))
    database_ok = hashes_ok = prompt_ok = True
    try:
        # Opening the database read-only prevents a typo from creating an empty DB.
        with sqlite3.connect(f'{db_path.as_uri()}?mode=ro', uri=True) as db:
            for item in chunks:
                text = item.get('text', '')
                hashes_ok &= (item.get('artifact_id') == artifact_id and
                              item.get('text_sha256') == text_hash(text) and
                              item.get('id') == chunk_id(artifact_id, item.get('page'), item.get('section'), text))
                row = db.execute(
                    'SELECT text FROM chunks WHERE artifact_id=? AND page=? AND section=? AND text=? LIMIT 1',
                    (artifact_id, item.get('page'), item.get('section'), text),
                ).fetchone()
                database_ok &= row is not None and text_hash(row[0]) == item.get('text_sha256')
                prompt_ok &= bool(text) and text in prompt
    except (sqlite3.Error, OSError, ValueError, TypeError):
        database_ok = False
    check('chunk_database_match', database_ok)
    check('chunk_hashes_match', hashes_ok)
    check('chunk_text_in_prompt', prompt_ok)
    return {'passed': all(item['ok'] for item in checks), 'checks': checks}
