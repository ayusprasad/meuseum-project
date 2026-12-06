"""Compare next-question TTFT during preceding scoring versus after idle."""
import json,math,os,statistics,sys,threading,time
from pathlib import Path
import httpx
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from bench_interleaved import server,warm,IDS,QUESTION

def stream(client,base,ident,question,session,done_event=None,times=None):
    start=time.perf_counter();first=None;kind=None;trace=None
    with client.stream('POST',base+'/api/chat',json={'artifact_id':ident,'question':question,'session_id':session},timeout=120) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith('event: '):kind=line[7:]
            elif line.startswith('data: ') and kind:
                value=json.loads(line[6:]);now=time.perf_counter()
                if kind=='token' and first is None:first=(now-start)*1000
                if kind=='done' and done_event is not None:times['done']=now;done_event.set()
                if kind=='scores' and times is not None:times['scores']=now;times['score_status']=value.get('status')
                if kind=='trace':trace=value
                if kind=='error':raise RuntimeError('chat error')
    return {'ttft_ms':round(first,2),'trace':trace}

def main():
    out=ROOT/'docs/part2_score_impact.jsonl';out.write_text('',encoding='utf8')
    work=Path(os.environ.get('MUSEUM_BENCH_LOGDIR',str(ROOT/'data')));proc,handle=server(ROOT,8012,work)
    try:
        base='http://127.0.0.1:8012'
        with httpx.Client(trust_env=False,timeout=120) as client:
            deadline=time.monotonic()+180
            while time.monotonic()<deadline:
                try:
                    if client.get(base+'/api/health',timeout=2).json().get('llm_state')=='warm':break
                except httpx.HTTPError:pass
                time.sleep(.5)
            else:raise RuntimeError('score impact server unavailable')
            for i,ident in enumerate(IDS[:4]):
                row={'artifact_id':ident};order=['immediate','idle'] if i%2==0 else ['idle','immediate']
                for mode in order:
                    warm(client,base,ident)
                    if mode=='immediate':
                        ready=threading.Event();times={};errors=[]
                        def previous():
                            try:stream(client,base,ident,'What materials were used?','previous-'+str(i),ready,times)
                            except Exception as exc:errors.append(type(exc).__name__);ready.set()
                        thread=threading.Thread(target=previous);thread.start()
                        if not ready.wait(30) or errors:raise RuntimeError('previous score request failed')
                        next_start=time.perf_counter()
                        row[mode]=stream(client,base,ident,QUESTION,'next-'+str(i))
                        thread.join(10)
                        if thread.is_alive() or errors or 'scores' not in times:raise RuntimeError('previous score did not finish')
                        row['previous_score_ms']=round((times['scores']-times['done'])*1000,2)
                        row['previous_score_status']=times['score_status']
                        row['score_running_at_next_start']=times['scores']>next_start
                    else:
                        time.sleep(2)
                        row[mode]=stream(client,base,ident,QUESTION,'idle-'+str(i))
                with out.open('a',encoding='utf8') as f:f.write(json.dumps(row)+'\n');f.flush()
                print(ident,'immediate/idle',row['immediate']['ttft_ms'],row['idle']['ttft_ms'],flush=True)
    finally:
        proc.terminate()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
        handle.close()
    rows=[json.loads(x) for x in out.read_text(encoding='utf8').splitlines()]
    for mode in ('immediate','idle'):
        v=sorted(x[mode]['ttft_ms'] for x in rows)
        print(mode,'n',len(v),'p50',round(statistics.median(v),2),'p95',v[math.ceil(.95*len(v))-1],flush=True)

if __name__=='__main__':main()
