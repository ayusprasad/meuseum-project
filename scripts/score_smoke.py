"""Resumable real-model SSE score samples from the running local API."""
import json,sys,time
from pathlib import Path
import httpx
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
OUT=ROOT/'docs/score_samples.jsonl'
IDS=['CMA-159840','CMA-128067','CMA-128073']
QUESTIONS={'fast':'What materials were used?','CORRECT':'What does the museum record say about this work?',
           'INCORRECT':'What is the secret alien quantum password for this artifact?', 'off_topic':'What is the weather on Mars today?'}
rows=[json.loads(line) for line in OUT.read_text(encoding='utf8').splitlines()] if OUT.exists() else []
done={(x['artifact_id'],x['case']) for x in rows}
with httpx.Client(trust_env=False,timeout=120) as client:
 for ident in IDS:
  for case,question in QUESTIONS.items():
   if (ident,case) in done:continue
   kind=None;events=[];answer=[];last=None;score_time=None
   with client.stream('POST','http://127.0.0.1:5173/api/chat',json={'artifact_id':ident,'question':question,'session_id':'score-smoke-'+ident+'-'+case}) as response:
    response.raise_for_status()
    for line in response.iter_lines():
     if line.startswith('event: '):kind=line[7:]
     elif line.startswith('data: ') and kind:
      value=json.loads(line[6:]);events.append((kind,value))
      if kind=='token':answer.append(value);last=time.perf_counter()
      if kind=='scores':score_time=time.perf_counter()
   data=dict(events);d=data.get('done',{});scores=data.get('scores',{});names=[x[0] for x in events]
   assert 'error' not in data and scores.get('status')=='ready' and names.index('scores')==names.index('done')+1
   path=d['pipeline']['path']
   if case=='fast':assert path=='structured_fast_path'
   if case=='CORRECT':assert path=='corrective_rag_local' and d['pipeline']['integrity']['passed']
   if case in ('INCORRECT','off_topic'):assert scores['refusal']['refused']
   row={'artifact_id':ident,'case':case,'request_id':d['request_id'],'path':path,'answer':''.join(answer),'scores':scores,'score_delay_ms':round((score_time-last)*1000,2)}
   with OUT.open('a',encoding='utf8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush()
   print(ident,case,path,scores['faithfulness'],scores['estimated_accuracy'],scores['refusal']['reason_code'],row['score_delay_ms'],flush=True)
