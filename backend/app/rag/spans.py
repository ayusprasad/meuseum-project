"""Persist sentence-sized evidence with an immutable link to its source chunk."""
import re
from collections import defaultdict
from .integrity import chunk_reference, text_hash


def span_id(parent_id, index, text):
    return text_hash('span\0'+parent_id+'\0'+str(index)+'\0'+text)


def materialize_spans(db, chunks, commit=True):
    db.execute('''CREATE TABLE IF NOT EXISTS evidence_spans (
        id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL, page INTEGER NOT NULL,
        section TEXT NOT NULL, text TEXT NOT NULL, text_sha256 TEXT NOT NULL,
        parent_id TEXT NOT NULL, parent_sha256 TEXT NOT NULL, sentence_index INTEGER NOT NULL)''')
    lookup=defaultdict(list); rows=[]
    for ident,group in chunks.items():
        for chunk in group:
            parent=chunk_reference(ident,chunk)
            for index,sentence in enumerate(re.split(r'(?<=[.!?])\s+',chunk['text'])):
                sentence=sentence.strip()
                if len(sentence)<18:continue
                ref={'kind':'span','id':span_id(parent['id'],index,sentence),'artifact_id':ident,
                     'page':chunk['page'],'section':chunk.get('section') or '', 'text':sentence,
                     'text_sha256':text_hash(sentence),'parent_id':parent['id'],
                     'parent_sha256':parent['text_sha256'],'sentence_index':index}
                lookup[parent['id']].append(ref)
                rows.append(tuple(ref[k] for k in ('id','artifact_id','page','section','text','text_sha256','parent_id','parent_sha256','sentence_index')))
    db.executemany('INSERT OR IGNORE INTO evidence_spans VALUES (?,?,?,?,?,?,?,?,?)',rows)
    if commit: db.commit()
    return dict(lookup)
