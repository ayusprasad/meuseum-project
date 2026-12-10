import re
from .retrieve import retrieve, terms
from .grade import classify
from .refine import refine
from .. import config

def expand_query(question):
    """Add catalogue field terms for weak, field-shaped questions only."""
    q = question.casefold()
    additions = []
    for pattern, words in (
        (r'\b(?:size|how big|how tall|dimensions?)\b', 'dimensions height width'),
        (r'\b(?:made of|material|medium)\b', 'materials technique medium'),
        (r'\b(?:creator|artist|maker|who made)\b', 'maker artist'),
        (r'\b(?:when|date|year|period)\b', 'date period year'),
        (r'\b(?:where|origin|culture)\b', 'culture place origin'),
    ):
        if re.search(pattern, q):
            additions.append(words)
    return question + ' ' + ' '.join(additions) if additions else question

def plan(question, chunks, models=None, ident=None, trace=None):
    ranked=models.ranked(ident,question,chunks,trace) if models else retrieve(question,chunks,trace=trace,ident=ident)
    q=set(terms(question))
    # This is a conservative lexical proxy, not a calibrated cross-encoder.
    score=(max((x[0] for x in ranked),default=0) if models else max((len(q.intersection(terms(c['text'])))/max(len(q),1) for _,c in ranked),default=0))
    expanded = expand_query(question)
    if models and expanded != question and score < config.T_LOW:
        candidate = models.ranked(ident, expanded, chunks, None)
        candidate_score = max((item[0] for item in candidate), default=0)
        if candidate_score >= config.T_LOW and candidate_score > score:
            ranked = models.ranked(ident, expanded, chunks, trace)
            score = max((item[0] for item in ranked), default=0)
            if trace is not None:
                trace.data['refinement']['query_expansion'] = expanded
    branch=classify(score,config.T_LOW,config.T_HIGH,trace)
    context,pages=refine(question,ranked)
    return {'branch':branch,'score':score,'context':context,'pages':pages,'ranked':ranked}

def groundedness(answer, context):
    """Conservative surface-form check; not a semantic entailment model."""
    def norm(value):return ' '.join(re.findall(r'\w+',value.casefold()))
    support=' '+norm(context)+' '
    numbers=re.findall(r'\b\d+(?:[.,:/-]\d+)*\b',answer)
    missing=[n for n in numbers if ' '+norm(n)+' ' not in support]
    ignored={'the','this','that','these','those','it','its','i','a','an','according','museum','record','records','page','however','although','in','on','of','for','from','with','by','there','no','yes','not','because','based','unfortunately','please','try','what','when','where','who','materials','date','dimensions','artwork','object','work','sculpture','painting'}
    names=re.findall(r'\b[A-Z][a-z]+(?:[’\'-][A-Z]?[a-z]+)*(?:\s+[A-Z][a-z]+(?:[’\'-][A-Z]?[a-z]+)*)*\b',answer)
    unsupported=[n for n in names if n.casefold() not in ignored and ' '+norm(n)+' ' not in support]
    return {'ok':not missing and not unsupported,'unsupported_numbers':list(dict.fromkeys(missing)), 'unsupported_names':list(dict.fromkeys(unsupported)), 'note':'Surface-form heuristic; not a factuality guarantee'}
