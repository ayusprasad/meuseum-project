"""Deterministic artifact prefix and Qwen-token-bounded evidence selection."""
import json, re
from functools import lru_cache
from .. import config
from .retrieve import terms

@lru_cache(maxsize=1)
def _tokenizer():
    path=config.DATA/'tokenizers'/'qwen'/'tokenizer.json'
    if not path.exists():return None
    try:
        from tokenizers import Tokenizer
        return Tokenizer.from_file(str(path))
    except (ImportError,ValueError,OSError):return None

def token_count(text):
    tokenizer=_tokenizer()
    return len(tokenizer.encode(text,add_special_tokens=False).ids) if tokenizer else len(text.encode('utf8'))

def artifact_prefix(record,limit=250):
    details=json.loads(record['details'])
    parts=[f"Name: {record['title']}",f"Summary: {record['summary']}"]
    for key in ('Date','Culture or place','Materials and technique','Dimensions','Accession number','Maker','Object type'):
        if details.get(key):
            candidate=f'{key}: {details[key]}'
            if token_count('\n'.join(parts+[candidate]))<=limit:parts.append(candidate)
    return '<artifact_record>\n'+'\n'.join(parts)+'\n</artifact_record>'

def is_broad(question):
    return bool(re.search(r'\b(tell me more|explain|history of|describe|what does the museum (?:record )?say|tell me about)\b',question,re.I))

def select_context(question, ranked, budget):
    query=set(terms(question));candidates=[];seen=set()
    for rank,(_,chunk) in enumerate(ranked[:3]):
        text=chunk['text']
        if is_broad(question) and 'About the work' in text:
            text=text.split('About the work',1)[1]
        for pos,sentence in enumerate(re.split(r'(?<=[.!?])\s+',text)):
            sentence=' '.join(sentence.split())
            if len(sentence)<18 or sentence.casefold() in seen:continue
            seen.add(sentence.casefold())
            overlap=len(query.intersection(terms(sentence)))
            candidates.append((overlap,-rank,-pos,chunk['page'],sentence))
    if not candidates:return '',[]
    candidates.sort(key=lambda x:(x[0],x[1],x[2]),reverse=True)
    picked=[];pages=set()
    for _,_,_,page,sentence in candidates:
        piece=f'[page {page}] {sentence}'
        if token_count(' '.join(picked+[piece]))<=budget:
            picked.append(piece);pages.add(page)
        if len(picked)>=6:break
    return ' '.join(picked),sorted(pages)

def select_verified_context(ident, question, ranked, budget, trace, spans):
    """Select persisted sentence chunks whose parent hits remain verifiable."""
    from .integrity import chunk_reference
    query=set(terms(question)); candidates=[]; seen=set()
    for rank,(_,chunk) in enumerate(ranked[:3]):
        if chunk.get('section')=='details': continue
        parent=chunk_reference(ident,chunk)
        for ref in spans.get(parent['id'],[]):
            sentence=ref['text']
            if is_broad(question) and 'About the work' in chunk['text']:
                if chunk['text'].find(sentence)<chunk['text'].find('About the work'):continue
            normalized=' '.join(sentence.split()).casefold()
            if normalized in seen:continue
            seen.add(normalized)
            overlap=len(query.intersection(terms(sentence)))
            candidates.append((overlap,-rank,-ref['sentence_index'],ref))
    candidates.sort(key=lambda x:(x[0],x[1],x[2]),reverse=True)
    selected=[];parts=[];pages=set()
    for _,_,_,ref in candidates:
        piece=f"[page {ref['page']}] {ref['text']}"
        if token_count(' '.join(parts+[piece]))<=budget:
            selected.append(ref);parts.append(piece);pages.add(ref['page'])
        if len(selected)>=6:break
    trace.data['refinement']['kept_sentence_ids']=[x['id'] for x in selected]
    trace.data['refinement']['selected_chunk_ids']=[x['id'] for x in selected]
    trace.data['refinement']['selected_chunks']=[{k:v for k,v in x.items() if k!='text'} for x in selected]
    return ' '.join(parts),sorted(pages),selected
