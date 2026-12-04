"""Standalone Qwen OpenVINO CPU experiment; no application integration."""
import json,sqlite3,statistics,sys,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'data/ov_deps'))
import openvino_genai as ov
data=[json.loads(x) for x in (ROOT/'data/eval_dataset.jsonl').read_text(encoding='utf8').splitlines()]
db=sqlite3.connect(ROOT/'data/museum.db');db.row_factory=sqlite3.Row
fields=[x for x in data if x['split']=='calibration' and x['category']=='field'][:17]
narr=[x for x in data if x['split']=='calibration' and x['category']=='narrative'][:15]
cases=fields+narr
pipe=ov.LLMPipeline(str(ROOT/'data/ov_model'),'CPU')
pipe.generate('Hello.',max_new_tokens=3)
rows=[]
for idx,item in enumerate(cases):
    ident=item['artifact_id'];record=db.execute('select title,details,summary from artifacts where id=?',(ident,)).fetchone()
    text=' '.join(x[0] for x in db.execute('select text from chunks where artifact_id=? order by page',(ident,)))[:1800]
    # A different early marker prevents cached shared prefixes from inflating
    # Ollama's prompt-token throughput on repeated artifacts.
    prompt=f"Case {idx:04d} {ident}. Answer only from the museum record. Be concise.\nRecord: {record['title']}. {record['details']} {text}\nQuestion: {item['question']}\nAnswer:"
    # Format one identical prompt for both runtimes; raw prevents Ollama from wrapping it again.
    prompt=pipe.get_tokenizer().apply_chat_template([{'role':'user','content':prompt}],True)
    req=urllib.request.Request('http://127.0.0.1:11434/api/generate',data=json.dumps({'model':'museum-guide:1.5b','prompt':prompt,'raw':True,'stream':False,'keep_alive':'24h','options':{'num_ctx':2048,'num_predict':100,'temperature':0}}).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=180) as response:ollama=json.load(response)
    result=pipe.generate([prompt],max_new_tokens=100,do_sample=False)
    metrics=result.perf_metrics;out=result.texts[0]
    facts=item.get('required_facts') or ([item['expected']] if item.get('expected') else [])
    # Simple surface containment is a proxy and cannot establish semantic quality.
    def score(answer):return sum(x.casefold() in answer.casefold() for x in facts)/len(facts) if facts else None
    count=metrics.get_num_input_tokens();ttft=metrics.get_ttft().mean
    ot=ollama.get('prompt_eval_count',0);od=ollama.get('prompt_eval_duration',0)/1e9
    row={'id':ident,'category':item['category'],'openvino_input_tokens':count,'openvino_ttft_ms':ttft,'openvino_approx_prefill_tokens_per_s':count/(ttft/1000) if ttft else None,'openvino_generation_tokens_per_s':metrics.get_throughput().mean,'ollama_prompt_tokens':ot,'ollama_prefill_tokens_per_s':ot/od if od else None,'ollama_generation_tokens_per_s':ollama.get('eval_count',0)/(ollama.get('eval_duration',1)/1e9),'openvino_fact_score':score(out),'ollama_fact_score':score(ollama.get('response','')),'openvino_answer':out,'ollama_answer':ollama.get('response','')}
    rows.append(row)
    with (ROOT/'docs/openvino_spike.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n')
    print(f'{idx+1}/{len(cases)} {ident}',flush=True)
if rows:
    a=statistics.median(x['openvino_approx_prefill_tokens_per_s'] for x in rows if x['openvino_approx_prefill_tokens_per_s']);b=statistics.median(x['ollama_prefill_tokens_per_s'] for x in rows if x['ollama_prefill_tokens_per_s'])
    print(json.dumps({'n':len(rows),'openvino_approx_prefill_tps':a,'ollama_prefill_tps':b,'ratio_approx':a/b,'openvino_fact_score':statistics.mean(x['openvino_fact_score'] for x in rows if x['openvino_fact_score'] is not None),'ollama_fact_score':statistics.mean(x['ollama_fact_score'] for x in rows if x['ollama_fact_score'] is not None)},indent=2))
