"""Compare local Whisper models through POST /api/stt on synthetic WAVs."""
import argparse,json,math,re,statistics,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from fastapi.testclient import TestClient
import backend.app.main as main
from backend.app.voice import stt

def norm(s):return re.findall(r"[a-z0-9]+",s.casefold())
def distance(a,b):
 row=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  nxt=[i]
  for j,y in enumerate(b,1):nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
  row=nxt
 return row[-1]
def main_run():
 parser=argparse.ArgumentParser();parser.add_argument('--fixtures',type=Path,required=True);parser.add_argument('--resume',action='store_true');args=parser.parse_args()
 out=ROOT/'docs/stt_fixture_results.jsonl';old=[json.loads(x) for x in out.read_text(encoding='utf8').splitlines()] if args.resume and out.exists() else []
 if not args.resume:out.write_text('',encoding='utf8')
 done={(x['model'],x['id']) for x in old}
 if (args.fixtures/'manifest.json').exists():manifest=json.loads((args.fixtures/'manifest.json').read_text(encoding='utf-8-sig'))
 else:manifest=[{'id':i+1,'filename':line.split('|',1)[0].strip(),'question':line.split('|',1)[1].strip(),'voice':'human'} for i,line in enumerate((args.fixtures/'questions.txt').read_text(encoding='utf-8-sig').splitlines()) if '|' in line]
 main.config.ENABLE_LOCAL_MODELS=False;main.config.LLM_BASE_URL='';main.config.LLM_MODEL='';main.config.STT_BACKEND='server'
 with TestClient(main.app) as client:
  for model in ('tiny.en','base.en'):
   main.config.STT_MODEL=model;stt._model=None;stt._model_name=None
   for item in manifest:
    if (model,item['id']) in done:continue
    main.stt_limits.clear();main.limits.clear();data=(args.fixtures/item['filename']).read_bytes();started=time.perf_counter()
    response=client.post('/api/stt',content=data,headers={'Content-Type':'audio/wav'});elapsed=round((time.perf_counter()-started)*1000,2)
    result=response.json();reference=norm(item['question']);words=norm(result.get('text',''));errors=distance(reference,words)
    row={'id':item['id'],'voice':item['voice'],'model':model,'reference':item['question'],'transcript':result.get('text',''),'status_code':response.status_code,'confidence':result.get('confidence'),'word_errors':errors,'reference_words':len(reference),'latency_ms':elapsed}
    with out.open('a',encoding='utf8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush()
    print(model,item['id'],'status',response.status_code,'errors',errors,'ms',elapsed,flush=True)
 rows=[json.loads(x) for x in out.read_text(encoding='utf8').splitlines()]
 for model in ('tiny.en','base.en'):
  subset=[x for x in rows if x['model']==model];vals=sorted(x['latency_ms'] for x in subset)
  if subset:print(model,'n',len(subset),'ok',sum(x['status_code']==200 for x in subset),'WER',round(sum(x['word_errors'] for x in subset)/sum(x['reference_words'] for x in subset),4),'p50_ms',round(statistics.median(vals),2),'p95_ms',vals[math.ceil(.95*len(vals))-1],flush=True)
if __name__=='__main__':main_run()
