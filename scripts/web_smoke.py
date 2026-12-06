"""Real SSE smoke checks; default runs five off-topic checks without a provider.

Use --online only after configuring and verifying a working search provider.
"""
import argparse,json,re,time
from pathlib import Path
import httpx
ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'docs'/'web_samples.jsonl'
OFF_TOPIC=['What is the weather today?','Write a Python program for me.','What is the football score?','Tell me a joke.','What is the bitcoin price?']
ARTIFACTS=['CMA-159840','CMA-128067','CMA-128073','CMA-128391','CMA-124128']
ONLINE=['What later artistic movements were influenced by this artifact or its style?','What major museum exhibitions have featured works in this artifact\'s tradition?']

def ask(client,ident,question):
 start=time.perf_counter();first=None;kind=None;events={};answer=[]
 with client.stream('POST','http://127.0.0.1:5173/api/chat',json={'artifact_id':ident,'question':question,'allow_web':True,'session_id':'web-smoke'}) as response:
  response.raise_for_status()
  for line in response.iter_lines():
   if line.startswith('event: '):kind=line[7:]
   elif line.startswith('data: ') and kind:
    value=json.loads(line[6:]);events.setdefault(kind,[]).append(value)
    if kind=='token':
     if first is None:first=round((time.perf_counter()-start)*1000,2)
     answer.append(value)
 done=events['done'][0];scores=events['scores'][0];pipe=done['pipeline']
 return {'artifact_id':ident,'question':question,'answer':''.join(answer),'urls':pipe['web']['urls'],'path':pipe['path'],'integrity':pipe['integrity'],'faithfulness':scores.get('faithfulness'),'refusal':scores.get('refusal'),'llm_used':pipe['llm']['used'],'web_used':pipe['web']['used'],'search_status_sent':any(s.get('branch')=='searching_web' for s in events.get('status',[])),'ttft_ms':first,'total_ms':round((time.perf_counter()-start)*1000,2)}

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--online',action='store_true');args=parser.parse_args()
 old=[json.loads(line) for line in OUTPUT.read_text(encoding='utf8').splitlines()] if OUTPUT.exists() else []
 done={(x['case'],x['artifact_id'],x['question']) for x in old}
 with httpx.Client(trust_env=False,timeout=120) as client:
  with OUTPUT.open('a',encoding='utf8') as f:
   for ident,question in zip(ARTIFACTS,OFF_TOPIC):
    if ('off_topic',ident,question) in done:continue
    row=ask(client,ident,question);row['case']='off_topic'
    assert not row['llm_used'] and not row['web_used'] and not row['search_status_sent'] and row['refusal']['reason_code']=='off_topic'
    f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush();print('PASS off-topic',ident,flush=True)
   if args.online:
    for ident in ARTIFACTS:
     for question in ONLINE:
      if ('online',ident,question) in done:continue
      row=ask(client,ident,question);row['case']='online'
      f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush()
      assert row['path']=='corrective_rag_web' and row['urls'] and row['integrity']['passed'] and re.search(r'\[W\d+\]',row['answer']) and row['faithfulness'] is not None
      print('PASS web',ident,flush=True)
if __name__=='__main__':main()
