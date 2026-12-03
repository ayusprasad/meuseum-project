import re
from .retrieve import retrieve, terms
from .grade import classify
from .refine import refine
from .. import config

def plan(question, chunks, models=None, ident=None):
    ranked=models.ranked(ident,question,chunks) if models else retrieve(question,chunks)
    q=set(terms(question))
    # This is a conservative lexical proxy, not a calibrated cross-encoder.
    score=(max((x[0] for x in ranked),default=0) if models else max((len(q.intersection(terms(c['text'])))/max(len(q),1) for _,c in ranked),default=0))
    branch=classify(score,config.T_LOW,config.T_HIGH)
    context,pages=refine(question,ranked)
    return {'branch':branch,'score':score,'context':context,'pages':pages,'ranked':ranked}

def groundedness(answer, context):
    numbers=re.findall(r'\b\d+(?:[.,:/-]\d+)*\b',answer)
    missing=[n for n in numbers if n not in context]
    return {'ok':not missing,'unsupported_numbers':missing,'note':'Number check only; not a complete factuality check'}
