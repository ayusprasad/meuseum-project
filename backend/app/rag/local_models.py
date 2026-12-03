"""Optional local FAISS retrieval and cross-encoder grading.

Indexes are per artifact, so vector searches cannot cross an artifact boundary.
"""
import json, math, os
from pathlib import Path
os.environ.setdefault('HF_HOME',str(Path(__file__).resolve().parents[3]/'data'/'models'))
import numpy as np
import faiss
import torch
from sentence_transformers import SentenceTransformer, CrossEncoder
from .retrieve import retrieve

EMBED_MODEL='BAAI/bge-small-en-v1.5'
RERANK_MODEL='cross-encoder/ms-marco-MiniLM-L-6-v2'

def details_chunk(record):
    details=json.loads(record['details'])
    return {'page':1,'text':record['title']+'. '+' '.join(f'{k}: {v}.' for k,v in details.items()),'section':'details'}

class LocalModels:
    def __init__(self, data):
        os.environ.setdefault('HF_HOME',str(data/'models'))
        threads=int(os.getenv('MODEL_CPU_THREADS','0'))
        if threads>0: torch.set_num_threads(threads)
        self.embed=SentenceTransformer(EMBED_MODEL,local_files_only=True)
        self.reranker=CrossEncoder(RERANK_MODEL,local_files_only=True)
        manifest=json.loads((data/'vectors'/'manifest.json').read_text(encoding='utf8'))
        self.manifest=manifest
        self.rerank_top_n=max(1,min(6,int(os.getenv('RERANK_TOP_N','6'))))
        self.indexes={ident:faiss.read_index(str(data/'vectors'/f'{ident}.faiss')) for ident in manifest}
        self.embed.encode(['museum artifact'],normalize_embeddings=True)
        self.reranker.predict([('museum artifact','museum artifact')])

    def ranked(self, ident, question, chunks):
        index=self.indexes[ident]
        vector=self.embed.encode(['Represent this sentence for searching relevant passages: '+question],normalize_embeddings=True).astype('float32')
        _,ids=index.search(vector,min(6,index.ntotal))
        fused={}
        for rank,i in enumerate(ids[0]):
            if i>=0: fused[int(i)]=fused.get(int(i),0)+1/(60+rank+1)
        for rank,(_,chunk) in enumerate(retrieve(question,chunks)):
            i=chunks.index(chunk);fused[i]=fused.get(i,0)+1/(60+rank+1)
        chosen=sorted(fused,key=fused.get,reverse=True)[:self.rerank_top_n]
        if not chosen:return []
        scores=self.reranker.predict([(question,chunks[i]['text']) for i in chosen])
        # The model emits logits. Convert to a 0..1 relevance scale.
        results=[(1/(1+math.exp(-max(-40,min(40,float(s))))),chunks[i]) for i,s in zip(chosen,scores)]
        return sorted(results,key=lambda pair:pair[0],reverse=True)
