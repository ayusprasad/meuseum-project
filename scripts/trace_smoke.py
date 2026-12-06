"""Resumable real-model smoke samples; does not persist visitor prompts."""
import json
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from fastapi.testclient import TestClient
import backend.app.main as main

OUTPUT=ROOT/'docs'/'trace_samples.jsonl'
IDS=['CMA-159840','CMA-128067','CMA-128073']
QUESTIONS={
    'structured_fast_path':'What materials were used?',
    'CORRECT':'What does the museum record say about this work?',
    'INCORRECT':'What is the secret alien quantum password for this artifact?',
    'off_topic':'What is the weather on Mars today?',
}

def parse(text):
    result={}
    for block in text.split('\n\n'):
        lines=block.splitlines()
        if len(lines)>1 and lines[0].startswith('event: ') and lines[1].startswith('data: '):
            result.setdefault(lines[0][7:],[]).append(json.loads(lines[1][6:]))
    return result

def run():
    old=[json.loads(line) for line in OUTPUT.read_text(encoding='utf8').splitlines()] if OUTPUT.exists() else []
    done={(r['artifact_id'],r['smoke_case']) for r in old}
    main.config.DEBUG=True;main.config.DEBUG_TRACE=True;main.config.ENABLE_ANSWER_CACHE=False
    if not main.config.ENABLE_LOCAL_MODELS:raise RuntimeError('ENABLE_LOCAL_MODELS must be true')
    with TestClient(main.app) as client:
        for ident in IDS:
            for case,question in QUESTIONS.items():
                if (ident,case) in done:continue
                main.limits.clear()
                response=client.post('/api/chat',json={'artifact_id':ident,'question':question})
                response.raise_for_status();ev=parse(response.text)
                if ev.get('error') or not ev.get('done'):raise RuntimeError(f'{ident} {case}: error or missing done')
                summary=ev['done'][0];pipe=summary['pipeline']
                response=client.get('/api/trace/'+summary['request_id']);response.raise_for_status();trace=response.json()
                if case=='structured_fast_path' and pipe['path']!='structured_fast_path':raise RuntimeError(f'{ident}: fast path not selected')
                if case=='CORRECT' and (trace['crag_label']!='CORRECT' or pipe['path']!='corrective_rag_local' or pipe['integrity']['passed'] is not True):
                    raise RuntimeError(f'{ident}: expected verified CORRECT generation, got {trace["crag_label"]} / {pipe["path"]}')
                if case=='INCORRECT' and trace['crag_label']!='INCORRECT':raise RuntimeError(f'{ident}: expected INCORRECT, got {trace["crag_label"]}')
                if case=='off_topic' and (pipe['path']!='refusal_no_llm' or pipe['llm']['used']):raise RuntimeError(f'{ident}: off-topic not refused without LLM')
                trace['smoke_case']=case
                with OUTPUT.open('a',encoding='utf8') as handle:handle.write(json.dumps(trace,ensure_ascii=False)+'\n')
                print(f'{ident} {case}: {pipe["path"]}, integrity={pipe["integrity"]["passed"]}',flush=True)
    print('Completed',len(done)+len(IDS)*len(QUESTIONS)-len(done),'samples',flush=True)

if __name__=='__main__':run()
