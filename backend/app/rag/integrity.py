"""Primitives for validating provenance before a generation request.

The caller must populate vector observations at the retrieval stage; a lack of
observations is a failure, not evidence that a vector search happened.
"""
import hashlib
import sqlite3
import time
from ..db.sqlite_util import connect_db, with_db_retry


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


def pre_generation_gate(db_path, artifact_id, vector, prompt, chunks, context=None, web_docs=None, roaming=None):
    """Validate prompt evidence and parent chunks against fresh SQLite reads.

    Sentence spans must have their own persisted ID and hash, and their parent
    must still contain that exact text. Web evidence is not implemented here.
    """
    checks = []

    def check(name, ok):
        checks.append({'name': name, 'ok': bool(ok)})

    check('vector_store_queried', vector.get('queried') is True)
    check('vector_artifact_filter', vector.get('artifact_id') == artifact_id)
    check('vector_hits_nonempty', bool(vector.get('hits')))
    context=prompt if context is None else context
    web_docs=web_docs or []
    roaming = roaming or {}
    cross_artifacts = {item.get('artifact_id') for item in chunks if item.get('artifact_id') != artifact_id}
    observed_hits = {(item.get('artifact_id'), item.get('chunk_id')) for item in roaming.get('hits', [])}
    if cross_artifacts:
        check('roamed_vector_evidence', roaming.get('queried') is True and
              cross_artifacts.issubset(set(roaming.get('queried_artifacts', []))) and
              all((item.get('artifact_id'), item.get('parent_id', item.get('id'))) in observed_hits
                  for item in chunks if item.get('artifact_id') != artifact_id))
    check('context_nonempty', bool(chunks or web_docs) and bool(context.strip()))
    database_ok = hashes_ok = prompt_ok = context_ok = True
    try:
        # Opening the database read-only prevents a typo from creating an empty DB.
        with connect_db(db_path, readonly=True) as db:
            parents={}
            for ident in {artifact_id} | cross_artifacts:
                rows=with_db_retry(lambda ident=ident: db.execute('SELECT page,section,text FROM chunks WHERE artifact_id=?',(ident,)).fetchall())
                parents.update({(ident, chunk_id(ident,page,section,text)): text for page,section,text in rows})
            span_ids=[item.get('id') for item in chunks if item.get('kind')=='span']
            span_rows={}
            if span_ids:
                placeholders=','.join('?' for _ in span_ids)
                result=db.execute('SELECT id,artifact_id,page,section,text,text_sha256,parent_id,parent_sha256,sentence_index FROM evidence_spans WHERE id IN ('+placeholders+')',span_ids)
                span_rows={row[0]:tuple(row[1:]) for row in result}
            for item in chunks:
                text = item.get('text', '')
                ident = item.get('artifact_id')
                hashes_ok &= ident in ({artifact_id} | cross_artifacts) and item.get('text_sha256') == text_hash(text)
                if item.get('kind') == 'span':
                    from .spans import span_id
                    hashes_ok &= item.get('id') == span_id(item.get('parent_id',''),item.get('sentence_index'),text)
                    values=tuple(item.get(k) for k in ('artifact_id','page','section','text','text_sha256','parent_id','parent_sha256','sentence_index'))
                    row=span_rows.get(item.get('id'))
                    database_ok &= row is not None and tuple(row)==values
                    parent_id=item.get('parent_id')
                    parent=parents.get((ident, parent_id))
                    database_ok &= parent is not None and text_hash(parent)==item.get('parent_sha256') and text in parent
                else:
                    hashes_ok &= item.get('id') == chunk_id(ident, item.get('page'), item.get('section'), text)
                    row=parents.get((ident, item.get('id')))
                    database_ok &= row is not None and row==text and text_hash(row)==item.get('text_sha256')
                prompt_ok &= bool(text) and text in prompt
                context_ok &= bool(text) and text in context
    except (sqlite3.Error, OSError, ValueError, TypeError):
        database_ok = False
    web_ok=True
    if web_docs:
        try:
            with connect_db(db_path, readonly=True) as db:
                for item in web_docs:
                    row=db.execute('SELECT artifact_id,url,text,text_sha256,fetched_at,request_id FROM web_documents WHERE id=?',(item.get('id'),)).fetchone()
                    expected=tuple(item.get(k) for k in ('artifact_id','url','text','text_sha256','fetched_at','request_id'))
                    web_ok &= bool(row and tuple(row)==expected and item.get('artifact_id')==artifact_id and text_hash(item.get('text',''))==item.get('text_sha256') and item.get('text','') in prompt and item.get('text','') in context and 0 <= time.time()-item.get('fetched_at',0) <= 86400)
        except (sqlite3.Error,OSError,TypeError):web_ok=False
        check('web_registry_and_prompt_match',web_ok)
    check('chunk_database_match', database_ok)
    check('chunk_hashes_match', hashes_ok)
    check('chunk_text_in_prompt', prompt_ok)
    check('chunk_text_in_context', context_ok)
    return {'passed': all(item['ok'] for item in checks), 'checks': checks}
