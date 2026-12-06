"""Fast lexical/entity support proxy; this is not semantic entailment."""
import json
import math
import re
import sqlite3
from pathlib import Path
from ..db.sqlite_util import connect_db, with_db_retry
from ..rag.integrity import text_hash
from ..rag.retrieve import terms

METHOD='lexical_entity_v1'
THRESHOLD=0.72
_CAL_PATH=Path(__file__).resolve().with_name('calibration.json')
_CALIBRATION=json.loads(_CAL_PATH.read_text(encoding='utf8')) if _CAL_PATH.exists() else None
STOP=set('the a an this that these those it its they their he she his her museum record records says lists according page pages artwork object work is was were are be been being and or but of in on at to for from by with as about into also has have had which who what where when how only not no found unavailable know please try asking i can cannot'.split())
IGNORE_NAMES={'The','This','That','These','Those','It','Its','According','Museum','Record','Records','Page','Pages','A','An','In','On','Of','For','From','With','By','And','But','However','Although','There','Here','As','He','She','They','His','Her','Their','I','Please','Note','Made','Created','Found','Materials','Date','Dimensions','Accession','Culture','Maker'}

def normalize(s):return ' '.join(re.findall(r'\w+',s.casefold()))

def sentences(answer):
    answer=re.sub(r'\[(?:p(?:age)?\.?\s*\d+(?:\s*[,–-]\s*\d+)*|W\d+)\]|\(\s*p(?:age)?\.?\s*\d+\s*\)', '',answer,flags=re.I)
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+(?=[A-Z0-9“"\'])|\n+',answer) if s.strip()]

def entities(text):
    nums=re.findall(r'(?<!\w)\d+(?:[.,:/-]\d+)*(?:\s*(?:cm|mm|m|kg|g|inches|feet|ft|centimeters|centimetres))?\b',text,re.I)
    names=re.findall(r'\b[A-Z][a-z]+(?:[’\'-][A-Z]?[a-z]+)*(?:\s+[A-Z][a-z]+(?:[’\'-][A-Z]?[a-z]+)*)*\b',text)
    return list(dict.fromkeys(nums+[x for x in names if x not in IGNORE_NAMES]))

def support(sentence,context,threshold=THRESHOLD):
    source=' '+normalize(context)+' '
    missing=[e for e in entities(sentence) if ' '+normalize(e)+' ' not in source]
    words=[w for w in terms(sentence) if w not in STOP and not w.isdigit()]
    available=set(terms(context))
    coverage=round(sum(w in available for w in words)/len(words),3) if words else 1.0
    pieces=sentences(context)
    best=max(pieces,key=lambda s:len(set(words)&set(terms(s))),default='')
    negation=lambda s:bool(re.search(r'\b(?:not|never|neither|nor|no)\b',s,re.I))
    negation_mismatch=negation(sentence)!=negation(best)
    ok=not missing and not negation_mismatch and coverage>=threshold
    return {'sentence':sentence,'supported':ok,'lexical_overlap':round(coverage,3),'missing_entities':missing,'negation_mismatch':negation_mismatch}

def context_from_trace(db_path,artifact_id,trace,record_prefix,structured_context):
    if trace['path']=='structured_fast_path': return structured_context
    source=trace.get('original_provenance',trace) if trace['path']=='cache_hit' else trace
    web=source.get('web',{}).get('passages',[])
    if web:
        with connect_db(db_path, readonly=True) as db:
            pieces=[]
            for item in web:
                row=db.execute('SELECT artifact_id,url,text,text_sha256 FROM web_documents WHERE id=?',(item['id'],)).fetchone()
                if not row or row[0]!=artifact_id or row[1]!=item['url'] or row[3]!=item['text_sha256'] or text_hash(row[2])!=row[3]:raise ValueError('Web evidence changed')
                pieces.append(row[2])
            local_ids=source.get('generation',{}).get('chunk_ids',[])
            evidence=source.get('generation',{}).get('evidence',[])
            if [x['id'] for x in evidence]!=local_ids:raise ValueError('Museum evidence unavailable')
            for item in evidence:
                row=db.execute('SELECT artifact_id,text,text_sha256 FROM evidence_spans WHERE id=?',(item['id'],)).fetchone()
                if not row or row[0]!=artifact_id or row[2]!=item['text_sha256'] or text_hash(row[1])!=row[2]:raise ValueError('Museum evidence changed')
                pieces.append(row[1])
        return record_prefix+'\n'+'\n'.join(pieces)
    evidence=source.get('generation',{}).get('evidence',[])
    ids=source.get('generation',{}).get('chunk_ids',[])
    if not ids or [x['id'] for x in evidence]!=ids: raise ValueError('Prompt evidence is unavailable')
    with connect_db(db_path, readonly=True) as db:
        placeholders=','.join('?' for _ in ids)
        rows=db.execute('SELECT id,artifact_id,text,text_sha256 FROM evidence_spans WHERE id IN ('+placeholders+')',ids).fetchall()
    indexed={row[0]:row for row in rows};parts=[]
    for item in evidence:
        row=indexed.get(item['id'])
        if not row or row[1]!=artifact_id or row[3]!=item['text_sha256'] or text_hash(row[2])!=row[3]:raise ValueError('Prompt evidence changed')
        parts.append(row[2])
    return record_prefix+'\n'+'\n'.join(parts)

def score_answer(db_path,artifact_id,question,answer,trace,record_prefix,structured_context,reason=None,reranker=None):
    path=trace['path'];refused=path in ('refusal_no_llm','refusal_with_llm')
    source=trace.get('original_provenance',trace) if path=='cache_hit' else trace
    sources={'museum': sorted({x['page'] for x in source.get('generation',{}).get('evidence',[])}) if path in ('corrective_rag_local','corrective_rag_web','cache_hit') else [],
             'web':trace.get('web',{}).get('urls',[]),'structured':path=='structured_fast_path'}
    if refused:
        return {'status':'ready','method':METHOD,'calibrated':False,'faithfulness':100,'estimated_accuracy':None,
                'refusal':{'refused':True,'reason_code':reason or 'not_in_records'},'unsupported_claims':[],
                'sentence_support':[],'sources':sources,'note':'No factual claims scored for this refusal.'}
    context=context_from_trace(db_path,artifact_id,trace,record_prefix,structured_context)
    if path=='corrective_rag_web':answer=re.sub(r"^This isn't in the museum's records; based on web sources:\s*",'',answer,flags=re.I)
    items=[support(s,context) for s in sentences(answer)]
    if not items:raise ValueError('Answer has no scoreable sentences')
    faith=round(100*sum(x['supported'] for x in items)/len(items))
    # Explicitly provisional proxy; relevance is lexical until Part 5 calibration.
    qw=set(terms(question));aw=set(terms(answer));cw=set(terms(context))
    relevance=len(qw & aw)/len(qw) if qw else 0
    relevance_method='lexical'
    if reranker is not None:
        try:
            raw=float(reranker.predict([(question,answer)])[0])
            relevance=1/(1+math.exp(-max(-40,min(40,raw))))
            relevance_method='cross_encoder_onnx_int8'
        except Exception:
            pass
    key_entities=entities(question)
    coverage=(sum(' '+normalize(e)+' ' in ' '+normalize(context)+' ' for e in key_entities)/len(key_entities)) if key_entities else (len(qw & cw)/len(qw) if qw else 0)
    source=trace.get('original_provenance',trace) if path=='cache_hit' else trace
    used_parents={x.get('parent_id',x['id']) for x in source.get('generation',{}).get('evidence',[])}
    rerank=max([x['score'] for x in source.get('reranker_scores',[]) if x['chunk_id'] in used_parents]+[x.get('reranker_score',0) for x in source.get('web',{}).get('passages',[])],default=0)
    label=source.get('crag_label');label_value={'CORRECT':1,'AMBIGUOUS':0.5,'INCORRECT':0}.get(label,1 if path=='structured_fast_path' else 0.5)
    path_value=1 if path=='structured_fast_path' else .75
    raw_prob=max(0.0,min(1.0,.50*faith/100+.15*rerank+.10*relevance+.10*coverage+.10*label_value+.05*path_value))
    calibrated=False
    prob=raw_prob
    if _CALIBRATION and _CALIBRATION.get('calibrated'):
        if _CALIBRATION.get('method')=='isotonic_pav' and _CALIBRATION.get('isotonic_blocks'):
            blocks=_CALIBRATION['isotonic_blocks']
            prob=next((b['prob'] for b in blocks if raw_prob<=b['x_max']),blocks[-1]['prob'])
            calibrated=True
        elif _CALIBRATION.get('weights'):
            feats=[faith/100,rerank,relevance,coverage,label_value,path_value]
            z=sum(w*x for w,x in zip(_CALIBRATION['weights'],feats))+_CALIBRATION.get('bias',0.0)
            prob=1/(1+math.exp(-max(-40,min(40,z))))
            calibrated=True
    accuracy=round(max(0,min(100,100*prob)))
    return {'status':'ready','method':METHOD,'calibrated':calibrated,'faithfulness':faith,'estimated_accuracy':accuracy,
            'refusal':{'refused':False,'reason_code':None},'unsupported_claims':[x['sentence'] for x in items if not x['supported']],
            'sentence_support':items,'sources':sources,'accuracy_features':{'reranker':rerank,'question_answer_relevance':round(relevance,3),'relevance_method':relevance_method,'question_context_coverage':round(coverage,3),'crag_label':label,'path':path}}
