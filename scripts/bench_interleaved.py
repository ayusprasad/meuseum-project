"""Interleave real SSE requests against the baseline worktree and current code.

Each run writes complete pairs immediately; --resume continues without replacing
earlier pairs. No production flag can disable the integrity gate.
"""
import argparse,json,math,os,statistics,subprocess,sys,time
from pathlib import Path
import httpx
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from backend.app import config  # loads this project's existing environment without copying .env

IDS=['CMA-159840','CMA-128067','CMA-128073','CMA-128391','CMA-124128','CMA-117487','CMA-122338']
QUESTION='What does the museum record say about this work?'
OUT=ROOT/'docs/part2_interleaved.jsonl'

def server(root,port,logdir):
    env=os.environ.copy();env.update(ENABLE_LOCAL_MODELS='true',ENABLE_ANSWER_CACHE='false',DEBUG_TRACE='true',HF_HOME=str(config.DATA/'models'),MUSEUM_BENCH_DATA=str(config.DATA),MUSEUM_BENCH_PORT=str(port))
    env['PYTHONPATH']=str(ROOT/'vendor')+os.pathsep+str(root)
    code="import os;from pathlib import Path;import backend.app.config as c;c.DATA=Path(os.environ['MUSEUM_BENCH_DATA']);import uvicorn;uvicorn.run('backend.app.main:app',host='127.0.0.1',port=int(os.environ['MUSEUM_BENCH_PORT']),log_level='warning')"
    f=open(logdir/f'bench-server-{port}.log','w',encoding='utf8')
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    return subprocess.Popen([sys.executable,'-c',code],cwd=root,env=env,stdout=f,stderr=subprocess.STDOUT,creationflags=flags),f

def warm(client,base,ident):
    r=client.post(f'{base}/api/artifacts/{ident}/warm');r.raise_for_status()
    if r.json()['status'] not in ('scheduled','already warm'):raise RuntimeError('Warm-up not scheduled: '+str(r.json()))
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        h=client.get(base+'/api/health').json()
        if not h.get('warm_in_flight'):return
        time.sleep(.05)
    raise TimeoutError('warm-up timeout')

def ask(client,base,ident,key):
    warm(client,base,ident)
    started=time.perf_counter();first=None;events={};kind=None
    with client.stream('POST',base+'/api/chat',json={'artifact_id':ident,'question':QUESTION,'history':[],'session_id':'bench-'+key},timeout=120) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith('event: '):kind=line[7:]
            elif line.startswith('data: ') and kind:
                value=json.loads(line[6:]);events.setdefault(kind,[]).append(value)
                if kind=='token' and first is None:first=round((time.perf_counter()-started)*1000,2)
    trace=(events.get('trace') or [{}])[0];done=(events.get('done') or [{}])[0]
    if events.get('error') or first is None:raise RuntimeError('SSE error or missing first token')
    timing=trace.get('ollama_timing') or {}
    return {'ttft_ms':first,'branch':trace.get('initial_branch'), 'path':(done.get('pipeline') or {}).get('path'),
            'llm_calls':trace.get('llm_calls'),'retrieval_ms':trace.get('retrieval_ms'),'gate_ms':trace.get('gate_ms'),
            'prompt_tokens':timing.get('prompt_eval_count'),'prefill_ms':(timing.get('prompt_eval_duration') or 0)/1e6,
            'generation_ms':(timing.get('eval_duration') or 0)/1e6,'output_tokens':timing.get('eval_count'),
            'score_status':(events.get('scores') or [{}])[0].get('status')}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--baseline',type=Path,required=True);parser.add_argument('--resume',action='store_true');parser.add_argument('--pairs',type=int,default=30);args=parser.parse_args()
    old=[json.loads(x) for x in OUT.read_text(encoding='utf8').splitlines()] if args.resume and OUT.exists() else []
    if not args.resume:OUT.write_text('',encoding='utf8')
    work=Path(os.environ.get('MUSEUM_BENCH_LOGDIR',str(ROOT/'data')));work.mkdir(parents=True,exist_ok=True)
    processes=[]
    try:
        for root,port in [(args.baseline,8011),(ROOT,8012)]:processes.append(server(root,port,work))
        with httpx.Client(trust_env=False,timeout=120) as client:
            for port in (8011,8012):
                deadline=time.monotonic()+180
                while time.monotonic()<deadline:
                    try:
                        if client.get(f'http://127.0.0.1:{port}/api/health',timeout=2).json().get('llm_state')=='warm':break
                    except httpx.HTTPError:pass
                    time.sleep(.5)
                else:raise RuntimeError(f'Backend {port} did not become ready')
            for n in range(len(old),args.pairs):
                ident=IDS[n%len(IDS)];order=['baseline','current'] if n%2==0 else ['current','baseline'];result={}
                for version in order:
                    result[version]=ask(client,'http://127.0.0.1:'+('8011' if version=='baseline' else '8012'),ident,str(n)+'-'+version)
                row={'pair':n,'artifact_id':ident,'order':order,**result}
                with OUT.open('a',encoding='utf8') as f:f.write(json.dumps(row)+'\n');f.flush()
                print(f"pair {n+1}/{args.pairs}: {ident} {result['baseline']['ttft_ms']}/{result['current']['ttft_ms']} ms",flush=True)
    finally:
        for proc,handle in processes:
            proc.terminate()
            try:proc.wait(timeout=10)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
            handle.close()
    rows=[json.loads(x) for x in OUT.read_text(encoding='utf8').splitlines()]
    both=[r for r in rows if r['baseline']['branch']=='CORRECT' and r['current']['path']=='corrective_rag_local']
    def summary(items,key):
        values=sorted(r[key]['ttft_ms'] for r in items)
        return {'n':len(values),'p50_ms':round(statistics.median(values),2),'p95_ms':values[math.ceil(.95*len(values))-1]} if values else {'n':0}
    print(json.dumps({'pairs':len(rows),'both_generated':len(both),'baseline':summary(both,'baseline'),'current':summary(both,'current')}),flush=True)

if __name__=='__main__':main()
