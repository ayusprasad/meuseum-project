"""Run synthetic speech through the live STT endpoint and the existing chat."""
import argparse,json,time
from pathlib import Path
import httpx
ROOT=Path(__file__).resolve().parents[1];parser=argparse.ArgumentParser();parser.add_argument('fixtures',type=Path);parser.add_argument('--resume',action='store_true');args=parser.parse_args();FIXTURES=args.fixtures;OUT=ROOT/'docs/voice_answer_samples.jsonl'
old=[json.loads(x) for x in OUT.read_text(encoding='utf8').splitlines()] if args.resume and OUT.exists() else [];done={x['fixture_id'] for x in old}
manifest=json.loads((FIXTURES/'manifest.json').read_text(encoding='utf-8-sig'))
cases=manifest[:5]
if (FIXTURES/'india-voice.wav').exists():cases.append({'id':'en-IN','question':'What materials were used?','filename':'india-voice.wav','voice':'Microsoft Ravi'})
else:print('English India fixture not present; skipping it.',flush=True)
with httpx.Client(trust_env=False,timeout=120) as client:
 with OUT.open('a' if args.resume else 'w',encoding='utf8') as f:
  for item in cases:
   if item['id'] in done:continue
   start=time.perf_counter();response=client.post('http://127.0.0.1:5173/api/stt',content=(FIXTURES/item['filename']).read_bytes(),headers={'Content-Type':'audio/wav'});response.raise_for_status();trans=response.json();stt_ms=round((time.perf_counter()-start)*1000,2)
   started=time.perf_counter();response=client.post('http://127.0.0.1:5173/api/chat',json={'artifact_id':'CMA-101358','question':trans['text'],'session_id':'voice-fixture-'+str(item['id']),'allow_web':False});response.raise_for_status()
   ev={}
   for block in response.text.split('\n\n'):
    lines=block.splitlines()
    if len(lines)>1 and lines[0].startswith('event: ') and lines[1].startswith('data: '):ev.setdefault(lines[0][7:],[]).append(json.loads(lines[1][6:]))
   assert not ev.get('error') and ev.get('token') and ev.get('done') and ev.get('scores')
   row={'fixture_id':item['id'],'voice':item['voice'],'reference':item['question'],'transcript':trans['text'],'confidence':trans['confidence'],'stt_model':trans['model'],'stt_ms':stt_ms,'answer':''.join(ev['token']),'path':ev['done'][0]['pipeline']['path'],'integrity':ev['done'][0]['pipeline']['integrity']['passed'],'scores_status':ev['scores'][0]['status'],'chat_total_ms':round((time.perf_counter()-started)*1000,2)}
   f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush();print('PASS fixture',item['id'],'path',row['path'],'scores',row['scores_status'],flush=True)
