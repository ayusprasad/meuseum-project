"""Measure structured path over 200 records; in-process, no network timing."""
import json,math,sqlite3,statistics,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from fastapi.testclient import TestClient
import backend.app.main as main
db=sqlite3.connect(ROOT/'data/museum.db');records=list(db.execute('select id,details from artifacts order by id'))
main.config.DEBUG_TRACE=True
rows=[]
with TestClient(main.app) as client:
    for ident,details in records:
        main.limits.clear();expected=json.loads(details)['Materials and technique']
        start=time.perf_counter();response=client.post('/api/chat',json={'artifact_id':ident,'question':'What materials were used?'});elapsed=(time.perf_counter()-start)*1000
        trace=None;answer='';kind=None
        for line in response.text.splitlines():
            if line.startswith('event: '):kind=line[7:]
            elif line.startswith('data: '):
                value=json.loads(line[6:])
                if kind=='trace':trace=value
                if kind=='token':answer+=value
        assert trace and trace['branch']=='structured_fast_path' and trace['llm_calls']==0
        rows.append({'id':ident,'ms':elapsed,'status_ms':trace.get('status_ms'),'correct':expected.casefold() in answer.casefold()})
values=sorted(r['ms'] for r in rows)
summary={'n':len(rows),'correct':sum(r['correct'] for r in rows),'p50_ms':statistics.median(values),'p95_ms':values[math.ceil(.95*len(values))-1],'requests':rows}
(ROOT/'docs/fast_path_benchmark.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
print(json.dumps({k:v for k,v in summary.items() if k!='requests'},indent=2))
