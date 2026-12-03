"""Summarize benchmark JSONL; comparisons are observational, not causal."""
import json,math,sqlite3,statistics
from collections import defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
rows=[json.loads(x) for x in (ROOT/'docs/latency_results.jsonl').read_text(encoding='utf8').splitlines()]
db=sqlite3.connect(ROOT/'data/museum.db')
details={i:json.loads(d) for i,d in db.execute('select id,details from artifacts')}
def quantile(values,p):return sorted(values)[math.ceil(p*len(values))-1] if values else None
def summary(items):
    values=[x['trace'].get('ttft_ms') for x in items if x['trace'].get('ttft_ms') is not None]
    statuses=[x['trace'].get('status_ms') for x in items if x['trace'].get('status_ms') is not None]
    totals=[x['elapsed_ms'] for x in items]
    prompts=[(x['trace'].get('ollama_timing') or {}).get('prompt_eval_count') for x in items]
    prompts=[x for x in prompts if x is not None]
    return {'n':len(items),'ttft_p50_ms':round(statistics.median(values),1) if values else None,'ttft_p95_ms':quantile(values,.95),'total_p50_ms':round(statistics.median(totals),1) if totals else None,'total_p95_ms':quantile(totals,.95),'status_p95_ms':quantile(statuses,.95),'prompt_tokens_p50':statistics.median(prompts) if prompts else None,'llm_calls':dict((str(n),sum(x['trace'].get('llm_calls')==n for x in items)) for n in (0,1,2,3))}
groups={}
for name in ('field','narrative','off_topic'):
    items=[x for x in rows if x['kind']==name];groups[name]=summary(items)
    for warm in (False,True):groups[f'{name}_warm_{warm}']=summary([x for x in items if x['warm_prefix']==warm])
    for budget in (250,350,500):groups[f'{name}_budget_{budget}']=summary([x for x in items if x['budget']==budget])
pairs=defaultdict(dict)
for x in rows:pairs[(x['artifact_id'],x['kind'])][x['rerank_top_n']]=x
comparable=[v for v in pairs.values() if 2 in v and 3 in v and v[2]['kind']!='field']
agree=sum(p[2]['trace'].get('initial_branch')==p[3]['trace'].get('initial_branch') for p in comparable)
field=[x for x in rows if x['kind']=='field'];exact=sum(details[x['artifact_id']]['Materials and technique'].casefold() in x['answer'].casefold() for x in field)
result={'completed':len(rows),'groups':groups,'field_exact':{'correct':exact,'n':len(field)},'candidate_comparison':{'pairs':len(comparable),'same_label':agree,'agreement':agree/len(comparable) if comparable else None,'answer_accuracy':'not independently graded; no quality-equivalence conclusion'}}
(ROOT/'docs/latency_analysis.json').write_text(json.dumps(result,indent=2),encoding='utf8')
print(json.dumps(result,indent=2))
