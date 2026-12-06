"""Run five synthetic narrative questions through live STT and chat."""
import json,sys,time
from pathlib import Path
import httpx
ROOT=Path(__file__).resolve().parents[1];FIXTURES=Path(sys.argv[1]);OUT=ROOT/'docs/voice_narrative_samples.jsonl'
manifest=json.loads((FIXTURES/'manifest.json').read_text(encoding='utf-8-sig'))
ids=['CMA-159840','CMA-101358','CMA-128067','CMA-159840','CMA-101358']
old=[json.loads(x) for x in OUT.read_text(encoding='utf8').splitlines()] if OUT.exists() else []
done={x['fixture_id'] for x in old}
with httpx.Client(trust_env=False,timeout=120) as client:
 with OUT.open('a',encoding='utf8') as f:
  for item,ident in zip(manifest[5:10],ids):
   if item['id'] in done:continue
   start=time.perf_counter();response=client.post('http://127.0.0.1:5173/api/stt',content=(FIXTURES/item['filename']).read_bytes(),headers={'Content-Type':'audio/wav'});response.raise_for_status();trans=response.json();stt_ms=round((time.perf_counter()-start)*1000,2)
   started=time.perf_counter();response=client.post('http://127.0.0.1:5173/api/chat',json={'artifact_id':ident,'question':trans['text'],'session_id':'voice-narrative-'+str(item['id']),'allow_web':False});response.raise_for_status();ev={}
   for block in response.text.split('\n\n'):
    lines=block.splitlines()
    if len(lines)>1 and lines[0].startswith('event: ') and lines[1].startswith('data: '):ev.setdefault(lines[0][7:],[]).append(json.loads(lines[1][6:]))
   assert not ev.get('error') and ev.get('token') and ev.get('done') and ev.get('scores')
   row={'fixture_id':item['id'],'artifact_id':ident,'voice':item['voice'],'reference':item['question'],'transcript':trans['text'],'confidence':trans['confidence'],'stt_model':trans['model'],'stt_ms':stt_ms,'answer':''.join(ev['token']),'path':ev['done'][0]['pipeline']['path'],'integrity':ev['done'][0]['pipeline']['integrity']['passed'],'scores_status':ev['scores'][0]['status'],'chat_total_ms':round((time.perf_counter()-started)*1000,2)}
   f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush();print('PASS narrative fixture',item['id'],'path',row['path'],'scores',row['scores_status'],flush=True)
