"""Derive diagnostic reranker thresholds from simple synthetic field questions."""
import json, os, sqlite3, sys
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from backend.app.rag.local_models import LocalModels, details_chunk
from backend.app.rag.crag import plan

db=sqlite3.connect(root/'data/museum.db');db.row_factory=sqlite3.Row
models=LocalModels(root/'data'); examples=[]
for r in db.execute('select * from artifacts order by id limit 10'):
    chunks=[details_chunk(r)]+[dict(x) for x in db.execute('select * from chunks where artifact_id=? order by rowid',(r['id'],))]
    for question,label in [('What materials were used?',True),('When was it made?',True),('Where was it made?',True),('What is the weather on Mars right now?',False)]:
        result=plan(question,chunks,models,r['id']);examples.append({'id':r['id'],'question':question,'answerable':label,'score':result['score']})
    print('Scored',r['id'],flush=True)
positive=sorted(x['score'] for x in examples if x['answerable']);negative=sorted(x['score'] for x in examples if not x['answerable'])
low=negative[int((len(negative)-1)*.95)]; high=positive[int((len(positive)-1)*.05)]
result={'method':'Synthetic field-question diagnostic, 10 records; not a general validation set','negative_p95':low,'positive_p05':high,'separable':low<high,'examples':examples}
(root/'docs/calibration.json').write_text(json.dumps(result,indent=2),encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='examples'},indent=2))
