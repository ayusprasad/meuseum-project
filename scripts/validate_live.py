"""Exercise real configured SSE chat; print timing, trace and source evidence."""
import json, sqlite3, sys, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx

ROOT=Path(__file__).resolve().parents[1]
DB=sqlite3.connect(ROOT/'data/museum.db');DB.row_factory=sqlite3.Row
ids=['CMA-101358','CMA-102578','CMA-103669','CMA-105967','CMA-105998']
base='http://127.0.0.1:8003'

def run(client,ident,question):
    start=time.perf_counter();first=None;last=None;tokens=[];events=[];trace={};kind=None
    with client.stream('POST',base+'/api/chat',json={'artifact_id':ident,'question':question,'history':[],'session_id':'live-validation'},timeout=180) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith('event: '): kind=line[7:]
            elif line.startswith('data: '):
                data=json.loads(line[6:]);events.append(kind)
                if kind=='token':
                    if first is None:first=time.perf_counter()
                    last=time.perf_counter();tokens.append(data)
                elif kind=='trace':trace=data
                elif kind=='error':raise RuntimeError(f'{ident}: {data}')
    end=time.perf_counter();answer=''.join(tokens);usage=trace.get('usage') or {};count=usage.get('completion_tokens')
    output_seconds=(last-first) if first is not None and last is not None else 0
    speed=(count/output_seconds) if count and output_seconds else None
    result={'id':ident,'question':question,'ttft_s':round(first-start,3) if first else None,'total_s':round(end-start,3),'output_tokens':count,'tokens_per_second':round(speed,2) if speed else None,'events':sorted(set(events)),'trace':trace,'answer':answer}
    print(json.dumps(result,ensure_ascii=False),flush=True)
    if not all(k in events for k in ['token','sources','done','trace']): raise RuntimeError('Missing required SSE event')
    if first is None or not answer.strip():raise RuntimeError('Empty stream')
    if '<think' in answer.lower():raise RuntimeError('Thinking tag in output')
    if result['ttft_s']>5 or (speed is not None and speed<5):raise RuntimeError('Local generation did not meet requested warm usability condition')
    return result

if __name__=='__main__':
    outputs=[]
    with httpx.Client(trust_env=False) as client:
        for ident in ids:
            row=DB.execute('select title,details from artifacts where id=?',(ident,)).fetchone(); details=json.loads(row['details'])
            print(json.dumps({'id':ident,'title':row['title'],'museum_material':details.get('Materials and technique')},ensure_ascii=False),flush=True)
            outputs.append(run(client,ident,'What materials were used?'))
    (ROOT/'docs/live_chat_measurements.json').write_text(json.dumps(outputs,indent=2,ensure_ascii=False),encoding='utf8')
