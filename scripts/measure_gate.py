"""Measure the actual SQLite gate with real saved vector observations."""
import json, math, sqlite3, statistics, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from backend.app import config
from backend.app.rag.integrity import chunk_reference, pre_generation_gate
from backend.app.rag.context import artifact_prefix, token_count
from backend.app.rag.generate import build_messages

traces=[json.loads(s) for s in (ROOT/'docs/trace_samples.jsonl').read_text(encoding='utf8').splitlines()]
traces=[t for t in traces if t['smoke_case']=='CORRECT']
cases=[]
with sqlite3.connect(config.DATA/'museum.db') as db:
    db.row_factory=sqlite3.Row
    for trace in traces:
        ident=trace['artifact_id']; expected=trace['generation']['chunk_ids']
        rows=[dict(row) for row in db.execute('SELECT * FROM evidence_spans WHERE artifact_id=?',(ident,))]
        refs={row['id']:{'kind':'span',**row} for row in rows}
        selected=[refs[x] for x in expected if x in refs]
        assert len(selected)==len(expected) and selected
        context=' '.join(f"[page {ref['page']}] {ref['text']}" for ref in selected)
        record=dict(db.execute('SELECT * FROM artifacts WHERE id=?',(ident,)).fetchone())
        messages=build_messages('What does the museum record say about this work?',context,artifact_prefix(record),[])
        cases.append((ident,trace['vector_db'],selected,context,messages))
assert len(cases)==3
samples=[]
for i in range(300):
    ident,vector,selected,context,messages=cases[i%len(cases)]
    started=time.perf_counter()
    result=pre_generation_gate(config.DATA/'museum.db',ident,vector,messages[-1]['content'],selected,context=context)
    fits=token_count(messages[0]['content'])+token_count(messages[1]['content'])+200 <= 2048
    samples.append((time.perf_counter()-started)*1000)
    assert result['passed'] and fits
samples.sort()
result={'n':len(samples),'artifacts':len(cases),'p50_ms':round(statistics.median(samples),3),'p95_ms':round(samples[math.ceil(len(samples)*.95)-1],3),'max_ms':round(max(samples),3),'method':'300 in-process SQLite gate and prompt-window checks on the three actual smoke-test prompts; includes database open/read and token counting'}
(ROOT/'docs/part1_gate_measurement.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
print(json.dumps(result),flush=True)
