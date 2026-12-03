"""Measure in-process server response and retrieval latency; does not claim network LLM TTFT."""
import json, sqlite3, statistics, time, sys
from collections import defaultdict
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from fastapi.testclient import TestClient
from backend.app.main import app, limits, state
from backend.app.rag.crag import plan

db=sqlite3.connect(root/'data/museum.db'); db.row_factory=sqlite3.Row
rows=list(db.execute('select * from artifacts')); chunks=defaultdict(list)
for row in db.execute('select * from chunks'): chunks[row['artifact_id']].append(dict(row))
samples=defaultdict(list)
with TestClient(app) as client:
    for r in rows[:20 if state['models'] else 100]:
        limits.clear()
        for label,func in [('match',lambda:client.post('/api/match',json={'payload':r['payload']})),('artifact',lambda:client.get('/api/artifacts/'+r['id']))]:
            start=time.perf_counter(); response=func(); assert response.status_code==200; samples[label].append((time.perf_counter()-start)*1000)
        for q in ['What materials were used?', 'When was it made?', 'quantum physics on Mars']:
            details={'page':1,'text':r['title']+'. '+' '.join(f'{k}: {v}.' for k,v in json.loads(r['details']).items()),'section':'details'}
            start=time.perf_counter(); result=plan(q,[details]+chunks[r['id']],state['models'],r['id']); samples['retrieval '+result['branch']].append((time.perf_counter()-start)*1000)
for name,values in samples.items():
    values.sort(); print(f'{name}: n={len(values)} p50={statistics.median(values):.2f}ms p95={values[int((len(values)-1)*.95)]:.2f}ms')
print('Provider TTFT not measured; requires configured and reachable LLM.')
