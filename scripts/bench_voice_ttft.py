"""Compare real local answer TTFT before and after lazy Whisper loading."""
import argparse,json,statistics,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from fastapi.testclient import TestClient
import backend.app.main as app
from backend.app.voice import stt

OUT=ROOT/'docs/voice_ttft_results.jsonl';ident='CMA-159840';q='What does the museum record say about this work?'
def events(text):
 out={}
 for block in text.split('\n\n'):
  lines=block.splitlines()
  if len(lines)>1 and lines[0].startswith('event: ') and lines[1].startswith('data: '):out.setdefault(lines[0][7:],[]).append(json.loads(lines[1][6:]))
 return out
def main():
 app.config.DEBUG_TRACE=True;app.config.ENABLE_ANSWER_CACHE=False;app.config.ENABLE_WEB_FALLBACK=False;app.config.STT_BACKEND='server';app.config.STT_MODEL='tiny.en';stt._model=None;stt._model_name=None
 parser=argparse.ArgumentParser();parser.add_argument('fixture',type=Path);parser.add_argument('--resume',action='store_true');args=parser.parse_args()
 old=[json.loads(x) for x in OUT.read_text(encoding='utf8').splitlines()] if args.resume and OUT.exists() else [];done={(x['phase'],x.get('sample')) for x in old}
 if not args.resume:OUT.write_text('',encoding='utf8')
 if any(x['phase']=='after' for x in old) and sum(x['phase']=='before' for x in old)<4:raise RuntimeError('Cannot resume an incomplete before phase after model load')
 fixture=args.fixture.read_bytes()
 with TestClient(app.app) as client:
  assert stt._model is None
  for phase in ('before','after'):
   if phase=='after':
    app.stt_limits.clear();start=time.perf_counter();res=client.post('/api/stt',content=fixture,headers={'Content-Type':'audio/wav'});elapsed=round((time.perf_counter()-start)*1000,2);res.raise_for_status();assert stt._model is not None
    if ('load',None) not in done:
     with OUT.open('a',encoding='utf8') as f:f.write(json.dumps({'phase':'load','load_and_transcribe_ms':elapsed,'model':res.json()['model']})+'\n')
   for n in range(4):
    if (phase,n) in done:continue
    app.limits.clear();app.state['last_warmed']=None
    response=client.post(f'/api/artifacts/{ident}/warm');response.raise_for_status()
    for _ in range(1000):
     task=app.state.get('warm_task')
     if task and task.done():break
     time.sleep(.025)
    started=time.perf_counter();response=client.post('/api/chat',json={'artifact_id':ident,'question':q,'allow_web':False,'session_id':phase+str(n)});response.raise_for_status();ev=events(response.text)
    if ev.get('error'):raise RuntimeError('chat error')
    trace=ev['trace'][0];row={'phase':phase,'sample':n,'ttft_ms':trace['ttft_ms'],'path':ev['done'][0]['pipeline']['path'],'retrieval_ms':trace['retrieval_ms'],'total_ms':round((time.perf_counter()-started)*1000,2)}
    with OUT.open('a',encoding='utf8') as f:f.write(json.dumps(row)+'\n');f.flush()
    print(phase,n,row['path'],row['ttft_ms'],flush=True)
 rows=[json.loads(x) for x in OUT.read_text(encoding='utf8').splitlines()]
 for phase in ('before','after'):
  values=[x['ttft_ms'] for x in rows if x['phase']==phase]
  print(phase,'median_ms',round(statistics.median(values),2),'samples',len(values),flush=True)
if __name__=='__main__':main()
