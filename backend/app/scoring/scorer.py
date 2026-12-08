"""Evidence-based answer scoring; this is a conservative support check, not a fact oracle."""
import json
import math
import re
import time
from pathlib import Path

from .. import config
from ..db.sqlite_util import connect_db
from ..rag.integrity import text_hash
from ..rag.retrieve import terms

METHOD='evidence_support_v2'
THRESHOLD=0.68
_CAL_PATH=config.DATA/'scoring_calibration.json'
_CALIBRATION=json.loads(_CAL_PATH.read_text(encoding='utf8')) if _CAL_PATH.exists() else None
STOP=set(('the a an this that these those it its they their he she his her museum museums record records says lists listed according page pages '
          'artwork object work is was were are be been being and or but of in on at to for from by with as about into also has have had '
          'which who what where when how only found unavailable know please try asking i can cannot does do did describe tell me '
          'include includes including indicates states mentions gives provides show shows shown depicts depicted made material materials date dated '
          'technique techniques name title artifact artefact sculpture painting work collection one two').split())
IGNORE_NAMES=set('the this that these those it its according museum record records page pages a an in on of for from with by and but however although there here as he she they his her i please note made created found materials date dimensions accession culture maker art'.split())
NUMBER_RE=re.compile(r'(?<!\w)\d[\d,]*(?:\.\d+)?(?:\s*[–—-]\s*\d[\d,]*(?:\.\d+)?)*(?:\s*(?:cm|mm|m|kg|g|inches|inch|feet|ft|centimeters|centimetres|BCE|CE|AH|AD|s))?(?!\w)',re.I)
ABBREVIATIONS=('e.g.','i.e.','mr.','mrs.','ms.','dr.','st.','vs.','etc.','c.','no.','fig.','vol.','p.','pp.')
RELATIONS=('sold to','donated to','gifted to','transferred to','owned by','created by','made by','purchased from','acquired from','bought from')

def normalize(s):
    return ' '.join(re.findall(r'\w+',str(s).casefold()))

def _clean_sentence(text):
    text=re.sub(r'\[(?:p(?:age)?\.?\s*\d+(?:\s*[,–-]\s*\d+)*|W\d+)\]|\(\s*p(?:age)?\.?\s*\d+\s*\)', '', text, flags=re.I)
    text=re.sub(r'https?://\S+', '', text, flags=re.I)
    text=re.sub(r'[*_`#~]', '', text)
    text=re.sub(r'^\s*(?:[-*•]+\s*|\d+[.)]\s*)', '', text)
    text=re.sub(r'\s+([.,!?;:])',r'\1',text)
    return ' '.join(text.split()).strip(' \t-*•')

def _is_nonclaim(text):
    s=text.casefold().strip(' .!?,:;')
    return (not s or re.fullmatch(r'(?:hello|hi|thanks|thank you|you are welcome|ok|okay)',s) is not None
            or re.match(r"^(?:i (?:don['’]?t|do not) know|i can(?:not|['’]t) (?:find|verify|answer)|the records? (?:do not|does not|don['’]?t|doesn['’]?t) (?:say|state|cover)|please (?:scan|try|ask)|source[s]?:?)\b",s) is not None)

def _split_raw(answer):
    text=str(answer or '').replace('\r\n','\n').replace('\r','\n')
    text=re.sub(r'^\s*(?:source|sources)\s*:\s*.*$', '', text, flags=re.I|re.M)
    # Protect common abbreviations/initials and decimals before splitting.
    for index,abbr in enumerate(ABBREVIATIONS):
        text=re.sub(re.escape(abbr),lambda m:m.group(0).replace('.',f'\ue000{index}\ue001'),text,flags=re.I)
    text=re.sub(r'(?<=\d)\.(?=\d)', '\ue100', text)
    parts=re.split(r'(?<=[.!?])\s+(?=[A-Z0-9“"\'(-])|\n+|(?<=:)\s*\n',text)
    result=[]
    for raw in parts:
        restored=raw
        for index in range(len(ABBREVIATIONS)):
            restored=restored.replace(f'\ue000{index}\ue001','.')
        restored=restored.replace('\ue100','.')
        cleaned=_clean_sentence(restored)
        if cleaned and not _is_nonclaim(cleaned):
            result.append((restored.strip(),cleaned))
    return result

def sentences(answer):
    """Return claim sentences only; citations, markdown and non-claim text are ignored."""
    return [cleaned for _,cleaned in _split_raw(answer)]

def _words(text):
    return [x.casefold() for x in re.findall(r"[\w]+(?:['’][\w]+)?",str(text))]

def _canonical_word(word):
    word=word.casefold().replace('’',"'")
    aliases={'dated':'date','materials':'material','depicts':'depict','depicted':'depict','listed':'list','includes':'include','including':'include','painted':'paint','woven':'weave','exhibited':'exhibit','exhibiting':'exhibit'}
    if word in aliases:return aliases[word]
    if len(word)>5 and word.endswith('ies'): return word[:-3]+'y'
    if len(word)>4 and word.endswith('ed'):
        base=word[:-2]
        return base+'e' if base[-1:] not in 'aeiou' else base
    if len(word)>5 and word.endswith('ing'):
        base=word[:-3]
        return base[:-1] if len(base)>3 and base[-1:]==base[-2:-1] else base
    if len(word)>4 and word.endswith('s') and not word.endswith(('ss','us','is')): return word[:-1]
    return word

def _number_key(value):
    value=value.casefold().replace(',','').replace('—','-').replace('–','-')
    value=re.sub(r'\s+','',value)
    return value.replace('centimeters','cm').replace('centimetres','cm').replace('inches','in').replace('inch','in').replace('feet','ft')

def _name_phrases(text):
    found=re.findall(r"\b[A-Z][a-z]+(?:[’'\-][A-Z]?[a-z]+)*(?:\s+[A-Z][a-z]+(?:[’'\-][A-Z]?[a-z]+)*)*\b",text)
    out=[]
    for phrase in found:
        tokens=[w for w in _words(phrase) if w not in IGNORE_NAMES]
        if tokens: out.append((phrase,tokens))
    return out

def _relation_mismatch(sentence,context):
    """Catch direct subject/object reversals for common provenance relations."""
    def frames(text,relation):
        verb,prep=relation.split(' ',1)
        pattern=re.compile(rf"\b{re.escape(verb)}\b[^.;!?\n]{{0,120}}?\b{re.escape(prep)}\b",re.I)
        result=[]
        for match in pattern.finditer(text):
            left_start=max(text.rfind('.',0,match.start()),text.rfind(';',0,match.start()),text.rfind('\n',0,match.start()))+1
            left=text[left_start:match.start()]
            right_end=min([x for x in (text.find('.',match.end()),text.find(';',match.end()),text.find('\n',match.end())) if x>=0] or [len(text)])
            right=text[match.end():right_end]
            left_phrases=_name_phrases(left);right_phrases=_name_phrases(right)
            if left_phrases and right_phrases:
                result.append(({_canonical_word(x) for x in left_phrases[-1][1]}, {_canonical_word(x) for x in right_phrases[0][1]}))
        return result
    for relation in RELATIONS:
        answer_frames=frames(sentence,relation)
        evidence_frames=frames(context,relation)
        for left,right in answer_frames:
            if not left or not right:continue
            for evidence_left,evidence_right in evidence_frames:
                swapped=(left & evidence_right) and (right & evidence_left)
                same=(left & evidence_left) and (right & evidence_right)
                if swapped and not same:return True
    return False

def support(sentence,context,threshold=THRESHOLD,embedder=None,cross_encoder=None):
    """Score one claim against the complete evidence supplied to generation.

    Exact entities/numbers and relation conflicts are hard guards. Normalized lexical
    support is primary; BGE + the existing MiniLM relevance model are conservative
    tie-breakers only and cannot override a contradiction.
    """
    sentence=_clean_sentence(sentence)
    context=str(context or '')
    source=' '+normalize(context)+' '
    missing=[]
    number_keys={_number_key(x) for x in NUMBER_RE.findall(context)}
    for value in NUMBER_RE.findall(sentence):
        key=_number_key(value)
        if key not in number_keys:
            missing.append(value)
    source_words={_canonical_word(w) for w in _words(context)}
    for phrase,tokens in _name_phrases(sentence):
        absent=[w for w in tokens if _canonical_word(w) not in source_words]
        if absent: missing.append(phrase)
    answer_words=[_canonical_word(w) for w in terms(sentence) if w not in STOP and not w.isdigit()]
    answer_set=set(answer_words)
    pieces=[x for _,x in _split_raw(context)] or [context]
    scored=[]
    for piece in pieces:
        available={_canonical_word(w) for w in terms(piece) if w not in STOP and not w.isdigit()}
        coverage=len(answer_set&available)/len(answer_set) if answer_set else 1.0
        scored.append((coverage,piece))
    best_coverage,best=max(scored,key=lambda x:x[0],default=(0.0,''))
    all_available=source_words
    coverage=len(answer_set&all_available)/len(answer_set) if answer_set else 1.0
    negation=lambda s:bool(re.search(r'\b(?:not|never|neither|nor|no|without)\b',s,re.I))
    negation_mismatch=bool(best) and negation(sentence)!=negation(best)
    relation_mismatch=_relation_mismatch(sentence,context)
    normalized=normalize(sentence)
    exact=bool(normalized and (' '+normalized+' ' in source or normalized in source.strip()))
    conflict=bool(missing or negation_mismatch or relation_mismatch)
    embedding_similarity=None;cross_score=None;semantic_pass=False
    if not conflict and not exact and coverage < threshold and embedder is not None and best:
        try:
            vectors=embedder.encode(['Represent this sentence for searching relevant passages: '+sentence,
                                     'Represent this sentence for searching relevant passages: '+best],normalize_embeddings=True)
            embedding_similarity=float((vectors[0]*vectors[1]).sum())
        except Exception:
            embedding_similarity=None
        if embedding_similarity is not None and embedding_similarity>=0.88 and cross_encoder is not None:
            try:
                raw=float(cross_encoder.predict([(sentence,best)])[0])
                cross_score=1/(1+math.exp(-max(-40,min(40,raw))))
                semantic_pass=cross_score>=0.70
            except Exception:
                cross_score=None
    lexical_pass=coverage>=threshold
    ok=not conflict and (exact or lexical_pass or semantic_pass)
    return {'sentence':sentence,'supported':ok,'lexical_overlap':round(coverage,3),
            'best_span_overlap':round(best_coverage,3),'missing_entities':missing,
            'negation_mismatch':negation_mismatch,'number_mismatch':bool([x for x in missing if NUMBER_RE.fullmatch(x)]),
            'relation_mismatch':relation_mismatch,'embedding_similarity':round(embedding_similarity,4) if embedding_similarity is not None else None,
            'cross_encoder_score':round(cross_score,4) if cross_score is not None else None,
            'support_method':'exact' if exact and not conflict else 'lexical' if lexical_pass and not conflict else 'semantic_tiebreaker' if semantic_pass else 'unsupported'}

def retain_supported_sentences(answer,score):
    """Remove unsupported claims while retaining original citations and markdown."""
    by_text={normalize(x.get('sentence','')):bool(x.get('supported')) for x in score.get('sentence_support',[])}
    kept=[]
    for raw,cleaned in _split_raw(answer):
        verdict=by_text.get(normalize(cleaned))
        if verdict is True or verdict is None and _is_nonclaim(cleaned): kept.append(raw.strip())
    return ' '.join(x for x in kept if x).strip()

def context_from_trace(db_path,artifact_id,trace,record_prefix,structured_context):
    if trace['path']=='structured_fast_path': return structured_context
    source=trace.get('original_provenance',trace) if trace['path']=='cache_hit' else trace
    web=source.get('web',{}).get('passages',[])
    if web:
        with connect_db(db_path,readonly=True) as db:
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
    roaming=source.get('roaming',{})
    roamed_titles={item['artifact_id']:item['title'] for item in roaming.get('sources',[]) if item.get('artifact_id') and item.get('title')}
    allowed={artifact_id}|(set(roamed_titles) if roaming.get('used') else set())
    with connect_db(db_path,readonly=True) as db:
        placeholders=','.join('?' for _ in ids)
        rows=db.execute('SELECT id,artifact_id,text,text_sha256 FROM evidence_spans WHERE id IN ('+placeholders+')',ids).fetchall()
    indexed={row[0]:row for row in rows};parts=[]
    for item in evidence:
        row=indexed.get(item['id'])
        if not row or row[1] not in allowed or row[1]!=item.get('artifact_id') or row[3]!=item['text_sha256'] or text_hash(row[2])!=row[3]:raise ValueError('Prompt evidence changed')
        parts.append((roamed_titles.get(row[1], '')+' ') + row[2])
    return record_prefix+'\n'+'\n'.join(parts)

def _crag_value(label,path):
    if label=='CORRECT':return 1.0
    if label=='AMBIGUOUS':return 0.5
    if label=='INCORRECT':return 0.0
    return None

def _calibrate(raw,path=None):
    if not _CALIBRATION or _CALIBRATION.get('method')!='isotonic_pav':return None
    by_path=_CALIBRATION.get('isotonic_by_path')
    blocks=(by_path or {}).get(path,[]) if by_path is not None else (_CALIBRATION.get('isotonic_blocks') or [])
    if not blocks:return None
    # The current local path has only 19 labelled calibration examples. Do not
    # extrapolate its last 54% bucket to every higher-scoring live answer.
    sample_sizes = [int(block['n']) for block in blocks if 'n' in block]
    if (sample_sizes and sum(sample_sizes) < 30) or raw > blocks[-1]['x_max']:
        return None
    for block in blocks:
        if raw<=block['x_max']:return float(block['prob'])
    return float(blocks[-1]['prob'])

def estimate_accuracy(faithfulness,supported_ratio,reranker,crag_band,answerable_proxy,path=None):
    """Return the held-out isotonic estimate, or N/A when required observations are absent."""
    values=(faithfulness,supported_ratio,reranker,crag_band,answerable_proxy)
    if any(not isinstance(x,(int,float)) or not math.isfinite(x) for x in values):return None,None
    raw=max(0.0,min(1.0,.35*(faithfulness/100)+.15*supported_ratio+.20*reranker+.15*crag_band+.15*answerable_proxy))
    prob=_calibrate(raw,path)
    return (round(prob*100) if prob is not None else None),raw

def _score_answer(db_path,artifact_id,question,answer,trace,record_prefix,structured_context,reason=None,reranker=None,embedder=None):
    path=trace['path'];refused=path in ('refusal_no_llm','refusal_with_llm')
    source=trace.get('original_provenance',trace) if path=='cache_hit' else trace
    roamed=source.get('roaming',{})
    sources={'museum': sorted({x['page'] for x in source.get('generation',{}).get('evidence',[]) if x.get('artifact_id')==artifact_id}) if path in ('corrective_rag_local','cache_hit') else [],
             'roamed':roamed.get('sources',[]) if roamed.get('used') else [],
             'web':trace.get('web',{}).get('urls',[]),'structured':path=='structured_fast_path'}
    if refused:
        return {'status':'ready','method':METHOD,'calibrated':False,'faithfulness':None,'estimated_accuracy':None,
                'refusal':{'refused':True,'reason_code':reason or 'not_in_records'},'unsupported_claims':[],
                'sentence_support':[],'supported_count':0,'unsupported_count':0,'scored_sentence_count':0,
                'hallucination_check':'N/A','sources':sources,'note':'No factual claims scored for this refusal.'}
    context=context_from_trace(db_path,artifact_id,trace,record_prefix,structured_context)
    if path=='corrective_rag_web':answer=re.sub(r"^This isn't in the museum's records; based on web sources:\s*",'',answer,flags=re.I)
    claim_sentences=sentences(answer)
    if not claim_sentences:
        return {'status':'ready','method':METHOD,'calibrated':False,'faithfulness':None,'estimated_accuracy':None,
                'refusal':{'refused':False,'reason_code':None},'unsupported_claims':[],'sentence_support':[],
                'supported_count':0,'unsupported_count':0,'scored_sentence_count':0,'hallucination_check':'N/A','sources':sources}
    items=[support(s,context,embedder=embedder,cross_encoder=reranker) for s in claim_sentences]
    supported=sum(x['supported'] for x in items);total=len(items)
    ratio=supported/total;faith=round(100*ratio)
    used_parents={x.get('parent_id',x['id']) for x in source.get('generation',{}).get('evidence',[])}
    rerank_values=[x['score'] for x in source.get('reranker_scores',[]) if x.get('chunk_id') in used_parents]
    rerank_values += [x['score'] for x in roamed.get('hits',[]) if x.get('chunk_id') in used_parents]
    rerank_values += [x.get('reranker_score') for x in source.get('web',{}).get('passages',[]) if isinstance(x.get('reranker_score'),(int,float))]
    rerank=max(rerank_values) if rerank_values else None
    label=source.get('crag_label');crag=_crag_value(label,path)
    answerable=1.0 if crag==1.0 and context.strip() else 0.5 if crag==0.5 and context.strip() else 0.0 if crag==0.0 else None
    calibration_path=source.get('path',path) if path=='cache_hit' else path
    accuracy,raw=estimate_accuracy(faith,ratio,rerank,crag,answerable,calibration_path)
    unsupported=[x['sentence'] for x in items if not x['supported']]
    if not unsupported and faith>=config.HALLUC_PASS:hallucination='Passed'
    elif faith<config.HALLUC_REVIEW:hallucination='Likely unsupported'
    else:hallucination='Review needed'
    return {'status':'ready','method':METHOD,'calibrated':accuracy is not None,'faithfulness':faith,'estimated_accuracy':accuracy,
            'refusal':{'refused':False,'reason_code':None},'unsupported_claims':unsupported,
            'sentence_support':items,'supported_count':supported,'unsupported_count':total-supported,'scored_sentence_count':total,
            'hallucination_check':hallucination,'sources':sources,
            'accuracy_features':{'raw_score':round(raw,4) if raw is not None else None,'reranker':rerank,
                'supported_ratio':round(ratio,4),'crag_label':label,'crag_band':crag,'question_answerable_proxy':answerable,
                'path':path,'calibration_path':calibration_path,
                'calibration_n':(_CALIBRATION.get('sample_counts') or {}).get(calibration_path) if _CALIBRATION else None}}

def score_answer(*args,**kwargs):
    """Score an answer and expose the measured scoring cost for local verification."""
    started=time.perf_counter()
    result=_score_answer(*args,**kwargs)
    result['scoring_ms']=round((time.perf_counter()-started)*1000,3)
    return result
