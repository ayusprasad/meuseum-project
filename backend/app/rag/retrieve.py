import hashlib, math, re
from collections import Counter

STOP=set('a an the is are was were of and or in on to for with what when where who how did does it its this that tell me about artifact object work museum record'.split())
def terms(s): return [x for x in re.findall(r'[\w]+',s.lower()) if len(x)>1 and x not in STOP]

def retrieve(question, chunks, limit=6, trace=None, ident=None, corpus=None):
    """BM25 restricted to the supplied artifact. Dense model is optional/not assumed."""
    valid = corpus and corpus.get('hashes') == [hashlib.sha256(c['text'].encode()).hexdigest() for c in chunks] and len(corpus.get('tokens', [])) == len(chunks)
    q=terms(question); docs=corpus['tokens'] if valid else [terms(c['text']) for c in chunks]
    if not q or not docs:
        if trace is not None: trace.data['bm25_hits']=[]
        return []
    n=len(docs); avg=sum(map(len,docs))/n or 1
    dfs=Counter(t for d in docs for t in set(d)); ranked=[]
    for c,d in zip(chunks,docs):
        tf=Counter(d); score=0
        for t in set(q):
            f=tf[t]
            if f: score+=math.log(1+(n-dfs[t]+.5)/(dfs[t]+.5))*f*2.2/(f+1.2*(.25+.75*len(d)/avg))
        if score: ranked.append((score,c))
    ranked.sort(key=lambda x:x[0],reverse=True)
    ranked=ranked[:limit]
    if trace is not None:
        from .integrity import chunk_reference
        trace.data['bm25_hits']=[{'chunk_id':('structured:'+ident if c.get('section')=='details' else chunk_reference(ident,c)['id']), 'score':float(s)} for s,c in ranked]
    return ranked
