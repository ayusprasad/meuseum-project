"""Build local FAISS indexes. Invoked by ingestion when ENABLE_LOCAL_MODELS=true."""
import json, os, sqlite3, hashlib
from pathlib import Path
os.environ.setdefault('HF_HOME',str(Path(__file__).resolve().parents[1]/'data'/'models'))
import faiss
from sentence_transformers import SentenceTransformer, CrossEncoder
from backend.app.rag.local_models import EMBED_MODEL, RERANK_MODEL, details_chunk
from backend.app.db.catalog import bm25_document
from backend.app.db.sqlite_util import atomic_write_json

def build(data:Path):
    os.environ.setdefault('HF_HOME',str(data/'models'))
    folder=data/'vectors';folder.mkdir(exist_ok=True)
    db=sqlite3.connect(data/'museum.db');db.row_factory=sqlite3.Row
    records=list(db.execute('SELECT * FROM artifacts'));manifest={}
    manifest_file=folder/'manifest.json'
    previous=json.loads(manifest_file.read_text(encoding='utf8')) if manifest_file.exists() else {}
    model=None; updated=0
    for r in records:
        chunks=[details_chunk(r)]+[dict(x) for x in db.execute('SELECT * FROM chunks WHERE artifact_id=? ORDER BY rowid',(r['id'],))]
        entry={'hash':r['hash'],'details_hash':hashlib.sha256(r['details'].encode()).hexdigest(),'chunks':len(chunks)}
        if previous.get(r['id'])==entry and (folder/f"{r['id']}.faiss").exists():
            manifest[r['id']]=entry;continue
        if dict(r).get('source')=='uploaded':
            if r['id'] not in previous or not (folder/f"{r['id']}.faiss").is_file():
                raise RuntimeError('Uploaded artifact index is missing; restore its backup')
            manifest[r['id']]=previous[r['id']]
            continue
        if model is None: model=SentenceTransformer(EMBED_MODEL)
        vectors=model.encode([c['text'] for c in chunks],normalize_embeddings=True,show_progress_bar=False).astype('float32')
        index=faiss.IndexFlatIP(vectors.shape[1]);index.add(vectors)
        faiss.write_index(index,str(folder/f"{r['id']}.faiss"));manifest[r['id']]=entry;updated+=1
        atomic_write_json(folder/f"{r['id']}.bm25.json",bm25_document(chunks))
    atomic_write_json(manifest_file,manifest)
    # Populate the reranker cache here so API startup can be strictly offline.
    CrossEncoder(RERANK_MODEL)
    print(f'Built {updated} changed FAISS indexes; {len(manifest)} total')
