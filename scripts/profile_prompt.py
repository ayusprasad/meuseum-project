"""Measure five factual and five narrative questions through real SSE chat."""
import json, sys, time
from pathlib import Path
import httpx
ROOT=Path(__file__).resolve().parents[1]
ids=['CMA-159840','CMA-101358','CMA-102578','CMA-103669','CMA-105998']
base='http://127.0.0.1:8003'
out=[]
with httpx.Client(trust_env=False,timeout=180) as client:
    before=client.get('http://127.0.0.1:11434/api/ps').json()
    for category,q in [('factual','What materials were used?'),('narrative','What does the museum record say about this work?')]:
        for ident in ids:
            t=time.perf_counter();kind=None;trace={};answer='';first=None
            with client.stream('POST',base+'/api/chat',json={'artifact_id':ident,'question':q,'history':[],'session_id':'profile-a1'}) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if line.startswith('event: '):kind=line[7:]
                    elif line.startswith('data: '):
                        value=json.loads(line[6:])
                        if kind=='token':
                            if first is None:first=time.perf_counter()-t
                            answer+=value
                        elif kind=='trace':trace=value
                        elif kind=='error':raise RuntimeError(value)
            timing=trace.get('ollama_timing') or {}
            row={'category':category,'id':ident,'question':q,'ttft_ms':round(first*1000,1) if first is not None else None,'total_ms':round((time.perf_counter()-t)*1000,1),'retrieval_ms':trace.get('retrieval_ms'),'llm_calls':trace.get('llm_calls'),'ollama_timing':timing,'fast_timings':trace.get('fast_timings',[]),'answer':answer}
            out.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
    after=client.get('http://127.0.0.1:11434/api/ps').json()
(ROOT/'docs/prompt_profile_before.json').write_text(json.dumps({'before_ps':before,'after_ps':after,'requests':out},indent=2,ensure_ascii=False),encoding='utf8')
