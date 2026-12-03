"""Check an Ollama model locally and print measured cold/warm streaming timings."""
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]
settings = {}
env_file = root / '.env'
if env_file.exists():
    for line in env_file.read_text(encoding='utf-8-sig').splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            settings[key.strip()] = value.strip().strip('"').strip("'")

model = os.getenv('LLM_MODEL') or settings.get('LLM_MODEL') or 'qwen2.5:1.5b-instruct-q4_K_M'
base = os.getenv('OLLAMA_URL', 'http://127.0.0.1:11434').rstrip('/')

def request_json(path):
    with urllib.request.urlopen(base + path, timeout=10) as response:
        return json.load(response)

def generate(label):
    body = {'model': model, 'messages': [{'role':'user', 'content':'In one short sentence, what can a museum visitor learn from an object label?'}],
            'stream': True, 'keep_alive': '24h', 'options': {'num_ctx':2048, 'num_predict':64, 'temperature':0.1}}
    request = urllib.request.Request(base+'/api/chat', data=json.dumps(body).encode(), headers={'Content-Type':'application/json'})
    started=time.perf_counter(); first=None; chunks=[]; final={}
    with urllib.request.urlopen(request, timeout=180) as response:
        for line in response:
            event=json.loads(line)
            if event.get('error'): raise RuntimeError(event['error'])
            piece=event.get('message',{}).get('content','')
            if piece:
                if first is None: first=time.perf_counter()-started
                chunks.append(piece)
            if event.get('done'): final=event
    elapsed=time.perf_counter()-started; answer=''.join(chunks)
    if not answer or first is None: raise RuntimeError('Empty model response')
    tokens=final.get('eval_count',0); duration=final.get('eval_duration',0)/1e9
    speed=tokens/duration if duration else 0
    print(f'{label}: TTFT={first:.2f}s, total={elapsed:.2f}s, output_tokens={tokens}, tokens_per_second={speed:.2f}, thinking_tags={"<think" in answer.lower()}',flush=True)
    print('Answer:',answer,flush=True)
    return {'ttft_s':first,'total_s':elapsed,'tokens':tokens,'tokens_per_second':speed,'thinking_tags':'<think' in answer.lower()}

if __name__=='__main__':
    try:
        models=request_json('/api/tags').get('models',[])
        names=[x.get('name') for x in models]
        if model not in names: raise RuntimeError(f'Model {model} is not present. Installed: {names}')
        print('Model:',model,flush=True)
        generate('cold-or-resident')
        result=generate('warm')
        if result['thinking_tags'] or result['ttft_s']>5 or result['tokens_per_second']<5:
            raise RuntimeError('Warm model did not meet the requested usability conditions')
    except (OSError,ValueError,RuntimeError,urllib.error.URLError) as exc:
        print('Local model check failed:',exc,flush=True)
        raise SystemExit(1)
