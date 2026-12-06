"""Generate and evaluate artifact-disjoint synthetic support pairs."""
import json,random,re,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from backend.app.scoring.scorer import support

random.seed(20261206)
db=sqlite3.connect(ROOT/'data/museum.db');db.row_factory=sqlite3.Row
by_artifact={}
for row in db.execute('SELECT artifact_id,text FROM chunks ORDER BY artifact_id,page,rowid'):
    by_artifact.setdefault(row['artifact_id'],[]).append(row['text'])
records=[]
for ident,parts in by_artifact.items():
    context=' '.join(parts)
    candidates=[s.strip() for s in re.split(r'(?<=[.!?])\s+',context) if 35<=len(s.strip())<=220 and len(s.split())>=6]
    swappable=[]
    for sentence in candidates:
        number=re.search(r'\b\d{3,4}\b',sentence)
        names=list(re.finditer(r'\b[A-Z][a-z]{3,}\b',sentence))
        name=next((m for m in names if m.group() not in {'This','That','These','Those','The','From','With','About','After','Before','During','Museum','According'}),None)
        match=number or name
        if match:swappable.append((sentence,match))
    if not swappable:continue
    sentence,match=swappable[0]
    replacement='987654' if match.group().isdigit() else 'Zephyria'
    if replacement.casefold() in context.casefold():continue
    swapped=sentence[:match.start()]+replacement+sentence[match.end():]
    records.append({'artifact_id':ident,'context':context,'true':sentence,'swapped':swapped})
random.shuffle(records);records=records[:80]
assert len(records)>=75
pairs=[]
for i,record in enumerate(records):
    others=[r for r in records if r['artifact_id']!=record['artifact_id'] and r['true'].casefold() not in record['context'].casefold()]
    other=others[(i*17)%len(others)]['true']
    examples=[('true',record['true'],False),('swapped',record['swapped'],True),('fabricated','Zephyria built this artifact in 987654 using quantum bananas.',True),('other_artifact',other,True)]
    verb=re.search(r'\b(?:is|was|were|are|has)\b',record['true'],re.I)
    if verb and not re.search(r'\b(?:not|never|no)\b',record['true'],re.I):
        examples.append(('negation',record['true'][:verb.end()]+' not'+record['true'][verb.end():],True))
    for category,sentence,unsupported in examples:
        pairs.append({'artifact_id':record['artifact_id'],'split':'tune' if i<len(records)//2 else 'heldout','category':category,'context':record['context'],'sentence':sentence,'unsupported':unsupported})
for item in pairs:item['_probe']=support(item['sentence'],item['context'],0)

def metrics(subset,threshold):
    tp=fp=tn=fn=0
    for item in subset:
        probe=item['_probe'];predicted=not probe['supported'] or probe['lexical_overlap']<threshold
        actual=item['unsupported']
        if predicted and actual:tp+=1
        elif predicted:fp+=1
        elif actual:fn+=1
        else:tn+=1
    precision=tp/(tp+fp) if tp+fp else 0;recall=tp/(tp+fn) if tp+fn else 0
    return {'n':len(subset),'tp':tp,'fp':fp,'tn':tn,'fn':fn,'accuracy':(tp+tn)/len(subset),'precision':precision,'recall':recall,'f1':2*precision*recall/(precision+recall) if precision+recall else 0}
tune=[x for x in pairs if x['split']=='tune'];held=[x for x in pairs if x['split']=='heldout']
choices=[round(i/100,2) for i in range(40,96,2)]
threshold=max(choices,key=lambda x:(metrics(tune,x)['f1'],-abs(x-.72)))
out={'model':'lexical_entity_v1','threshold':threshold,'artifact_count':len(records),'total_pairs':len(pairs),'tuning':metrics(tune,threshold),'heldout':metrics(held,threshold),'heldout_by_category':{c:metrics([x for x in held if x['category']==c],threshold) for c in ('true','swapped','fabricated','other_artifact','negation') if any(x['category']==c for x in held)}}
(ROOT/'docs/scorer_validation.json').write_text(json.dumps(out,indent=2)+'\n',encoding='utf8')
(ROOT/'docs/scorer_validation_pairs.jsonl').write_text(''.join(json.dumps({k:v for k,v in x.items() if k!='_probe'},ensure_ascii=False)+'\n' for x in pairs),encoding='utf8')
print(json.dumps(out),flush=True)
