"""Profile each actual warm retrieval stage on at least 200 CORRECT queries."""
import argparse, json, math, sqlite3, statistics, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from backend.app import config
from backend.app.rag.local_models import LocalModels, details_chunk
from backend.app.rag.retrieve import retrieve
from backend.app.rag.refine import refine

def measure(fn):
    start=time.perf_counter();value=fn();return value,(time.perf_counter()-start)*1000

def profile(models, ident, chunks, question):
    times={}
    q,times['normalize']=measure(lambda:' '.join(question.split()))
    vector,times['embed']=measure(lambda:models.embed.encode(['Represent this sentence for searching relevant passages: '+q],normalize_embeddings=True).astype('float32'))
    lexical,times['bm25']=measure(lambda:retrieve(q,chunks))
    index=models.indexes[ident]
    dense,times['dense']=measure(lambda:index.search(vector,min(6,index.ntotal)))
    def fuse():
        fused={}
        for rank,i in enumerate(dense[1][0]):
            if i>=0:fused[int(i)]=fused.get(int(i),0)+1/(60+rank+1)
        for rank,(_,chunk) in enumerate(lexical):
            i=chunks.index(chunk);fused[i]=fused.get(i,0)+1/(60+rank+1)
        return sorted(fused,key=fused.get,reverse=True)[:models.rerank_top_n]
    chosen,times['fusion']=measure(fuse)
    if not chosen:return None
    logits,times['rerank']=measure(lambda:models.reranker.predict([(q,chunks[i]['text']) for i in chosen]))
    ranked=sorted([(1/(1+math.exp(-max(-40,min(40,float(s))))),chunks[i]) for i,s in zip(chosen,logits)],key=lambda x:x[0],reverse=True)
    _,times['refine']=measure(lambda:refine(q,ranked))
    times['total']=sum(times.values())
    return times,ranked[0][0]

def percentile(v,p): return sorted(v)[math.ceil(len(v)*p)-1]

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--count',type=int,default=200);parser.add_argument('--output',default='docs/retrieval_profile_before.json');parser.add_argument('--queries',help='Reuse queries from a prior profile');args=parser.parse_args()
    db=sqlite3.connect(ROOT/'data/museum.db');db.row_factory=sqlite3.Row
    records=list(db.execute('select * from artifacts order by id'))
    rows={r['id']:[details_chunk(r)]+[dict(x) for x in db.execute('select * from chunks where artifact_id=? order by rowid',(r['id'],))] for r in records}
    models=LocalModels(ROOT/'data');results=[];attempted=0
    if args.queries:
        work=[(x['artifact_id'],x['question']) for x in json.loads((ROOT/args.queries).read_text(encoding='utf8'))['queries']]
    else:
        work=[(r['id'],question) for question in ('What materials were used?','When was this object made?','Where was this object made?','What material is this work made from?','What is the date of this work?') for r in records]
    for ident,question in work:
        attempted+=1;item=profile(models,ident,rows[ident],question)
        if item:
            times,score=item
            if args.queries or score>=config.T_HIGH: results.append({'artifact_id':ident,'question':question,'score':score,'ms':times})
        if attempted%50==0:print(f'Profiled {attempted} attempts; {len(results)} retained',flush=True)
        if len(results)>=args.count:break
    if len(results)<args.count:raise RuntimeError(f'Only found {len(results)} eligible queries')
    correct=[r for r in results if r['score']>=config.T_HIGH]
    summary={key:{'p50_ms':round(statistics.median([r['ms'][key] for r in correct]),2),'p95_ms':round(percentile([r['ms'][key] for r in correct],.95),2)} for key in correct[0]['ms']}
    report={'count':len(results),'correct':len(correct),'attempted':attempted,'rerank_top_n':models.rerank_top_n,'threshold_high':config.T_HIGH,'summary':summary,'queries':results}
    (ROOT/args.output).write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(summary,indent=2),flush=True)
