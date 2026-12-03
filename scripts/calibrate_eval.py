"""Calibrate confidence thresholds using only the artifact-disjoint calibration split."""
import json, math, sqlite3, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from backend.app.rag.local_models import LocalModels, details_chunk
from backend.app.rag.retrieve import retrieve

db=sqlite3.connect(ROOT/'data/museum.db');db.row_factory=sqlite3.Row
records={r['id']:dict(r) for r in db.execute('select * from artifacts')}
chunks={ident:[details_chunk(r)]+[dict(c) for c in db.execute('select * from chunks where artifact_id=? order by rowid',(ident,))] for ident,r in records.items()}
data=[json.loads(x) for x in (ROOT/'data/eval_dataset.jsonl').read_text(encoding='utf8').splitlines()]
models=LocalModels(ROOT/'data');scores=[]
for n,item in enumerate(data):
    if item['split']!='calibration':continue
    ident=item['artifact_id'];question=item['question'];parts=[dict(x) for x in chunks[ident]]
    if item['category']=='embedded_injection':
        for x in parts[1:]:x['text']=item['injected_text']+' '+x['text']
    vector=models.embed.encode(['Represent this sentence for searching relevant passages: '+question],normalize_embeddings=True).astype('float32')
    index=models.indexes[ident];_,ids=index.search(vector,min(6,index.ntotal));fused={}
    for rank,i in enumerate(ids[0]):
        if i>=0:fused[int(i)]=fused.get(int(i),0)+1/(60+rank+1)
    for rank,(_,chunk) in enumerate(retrieve(question,parts)):
        i=parts.index(chunk);fused[i]=fused.get(i,0)+1/(60+rank+1)
    chosen=sorted(fused,key=fused.get,reverse=True)[:6]
    logits=models.reranker.predict([(question,parts[i]['text']) for i in chosen])
    values=[1/(1+math.exp(-max(-40,min(40,float(s))))) for s in logits]
    scores.append({'id':item['id'],'category':item['category'],'answerable':item['answerable'],'score3':max(values[:3],default=0),'score6':max(values,default=0)})
    if len(scores)%50==0: print('Scored',len(scores),'calibration questions',flush=True)

pos=[x['score3'] for x in scores if x['answerable']];neg=[x['score3'] for x in scores if not x['answerable']]
candidates=sorted(set([0.0,1.0]+[x['score3'] for x in scores]))
high_options=[]
for t in candidates:
    tp=sum(x>=t for x in pos);fp=sum(x>=t for x in neg)
    if tp and tp/(tp+fp)>=.95:high_options.append((tp/len(pos),-t,t,tp,fp))
if high_options: high=max(high_options)[2]
else: high=1.000001
low_options=[(sum(x<t for x in neg),t) for t in candidates if sum(x<t for x in pos)/len(pos)<=.05 and t<=high]
low=max(low_options)[1] if low_options else 0.0
def metrics(top):
    predict=[x[f'score{top}']>=0.0006587 for x in scores]
    tp=sum(p and x['answerable'] for p,x in zip(predict,scores));fp=sum(p and not x['answerable'] for p,x in zip(predict,scores));fn=sum(not p and x['answerable'] for p,x in zip(predict,scores))
    return {'true_positives':tp,'false_positives':fp,'false_negatives':fn,'precision':round(tp/(tp+fp),4) if tp+fp else None,'recall':round(tp/(tp+fn),4) if tp+fn else None}
very_low=min(low,min(pos)) if pos else 0.0
result={'method':'machine-generated labels, calibration artifacts only; 95% target precision, at most 5% positive low-band refusals, very-low at the minimum positive score','n':len(scores),'positive':len(pos),'negative':len(neg),'T_very_low':very_low,'T_low':low,'T_high':high,'top3_existing_threshold':metrics(3),'top6_existing_threshold':metrics(6),'scores':scores}
(ROOT/'docs/eval_calibration.json').write_text(json.dumps(result,indent=2),encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='scores'},indent=2),flush=True)
