"""Resumable, in-process latency benchmark; writes one JSON object per request."""
import argparse, json, math, sqlite3, statistics, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from fastapi.testclient import TestClient
import backend.app.main as appmod

def parse_events(text):
    result={}
    for block in text.split('\n\n'):
        kind=None
        for line in block.splitlines():
            if line.startswith('event: '):kind=line[7:]
            elif line.startswith('data: ') and kind:result.setdefault(kind,[]).append(json.loads(line[6:]))
    return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--resume',action='store_true');parser.add_argument('--limit',type=int);parser.add_argument('--budget-sweep',action='store_true');parser.add_argument('--output',type=Path);parser.add_argument('--summary-output',type=Path);args=parser.parse_args()
    output=args.output or ROOT/('docs/latency_budget_results.jsonl' if args.budget_sweep else 'docs/latency_results.jsonl')
    old=[json.loads(s) for s in output.read_text(encoding='utf8').splitlines()] if args.resume and output.exists() else []
    done={r['key'] for r in old};rows=old[:]
    if not args.resume:output.write_text('',encoding='utf8')
    examples=[json.loads(x) for x in (ROOT/'data/eval_dataset.jsonl').read_text(encoding='utf8').splitlines()]
    ids=list(dict.fromkeys(x['artifact_id'] for x in examples if x['split']=='heldout'))[:12]
    questions={'field':'What materials were used?','narrative':'What does the museum record say about this work?','off_topic':'What is the weather on Mars right now?'}
    appmod.config.DEBUG_TRACE=True;appmod.config.ENABLE_ANSWER_CACHE=False
    with TestClient(appmod.app) as client:
        for repeat in range(3):
            for index,ident in enumerate(ids):
                types=['narrative'] if args.budget_sweep else list(questions);shift=(index+repeat)%len(types);types=types[shift:]+types[:shift]
                for kind in types:
                    key=f'{repeat}:{ident}:{kind}'
                    if key in done:continue
                    budget=[250,350,500][(index+repeat)%3]
                    warmed=(index+repeat+types.index(kind))%2==0
                    appmod.config.CONTEXT_BUDGET=budget;appmod.config.BROAD_CONTEXT_BUDGET=budget
                    appmod.state['models'].rerank_top_n=2 if (index+repeat)%2 else 3
                    appmod.limits.clear();appmod.state['cache'].clear();appmod.state['last_warmed']=None
                    if warmed:
                        response=client.post(f'/api/artifacts/{ident}/warm');response.raise_for_status()
                        for _ in range(300):
                            if appmod.state.get('warm_task') and appmod.state['warm_task'].done():break
                            time.sleep(.05)
                    else:
                        # Evict the measured artifact prefix by warming a different artifact.
                        other=ids[(index+1)%len(ids)];client.post(f'/api/artifacts/{other}/warm')
                        for _ in range(300):
                            if appmod.state.get('warm_task') and appmod.state['warm_task'].done():break
                            time.sleep(.05)
                    start=time.perf_counter();response=client.post('/api/chat',json={'artifact_id':ident,'question':questions[kind],'history':[]});elapsed=(time.perf_counter()-start)*1000
                    response.raise_for_status();ev=parse_events(response.text);trace=(ev.get('trace') or [{}])[0]
                    row={'key':key,'artifact_id':ident,'kind':kind,'repeat':repeat,'warm_prefix':warmed,'budget':budget,'rerank_top_n':appmod.state['models'].rerank_top_n,'elapsed_ms':round(elapsed,2),'trace':trace,'answer':''.join(ev.get('token',[])),'error':ev.get('error')}
                    with output.open('a',encoding='utf8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n')
                    rows.append(row);print(f"{len(rows)}/{'36' if args.budget_sweep else '108'} {kind} {ident} {elapsed:.0f} ms",flush=True)
                    if args.limit and len(rows)>=args.limit:break
                if args.limit and len(rows)>=args.limit:break
            if args.limit and len(rows)>=args.limit:break
    summary={}
    for branch in sorted({r['trace'].get('branch','unknown') for r in rows}):
        subset=[r for r in rows if r['trace'].get('branch')==branch];tt=sorted(x['trace'].get('ttft_ms') for x in subset if x['trace'].get('ttft_ms') is not None)
        if tt:summary[branch]={'n':len(subset),'ttft_p50_ms':round(statistics.median(tt),2),'ttft_p95_ms':tt[math.ceil(.95*len(tt))-1],'total_p50_ms':round(statistics.median(x['elapsed_ms'] for x in subset),2),'llm_calls':sorted(set(x['trace'].get('llm_calls') for x in subset))}
    summary_output=args.summary_output or ROOT/('docs/latency_budget_summary.json' if args.budget_sweep else 'docs/latency_summary.json')
    summary_output.write_text(json.dumps({'n':len(rows),'summary':summary},indent=2),encoding='utf8');print(json.dumps(summary),flush=True)

if __name__=='__main__':main()
