import re
from .retrieve import terms
def refine(question, ranked):
    query=set(terms(question)); sentences=[]
    for _,chunk in ranked[:3]:
        for s in re.split(r'(?<=[.!?])\s+',chunk['text']):
            overlap=len(query.intersection(terms(s)))
            if overlap: sentences.append((overlap,chunk['page'],s))
    sentences.sort(key=lambda x:x[0],reverse=True)
    selected=sentences[:6]
    if not selected:
        # Generic questions may contain no terms that occur in an otherwise relevant record.
        # Preserve the top retrieved passages rather than discarding all evidence.
        passages=[(chunk['page'],chunk['text']) for _,chunk in ranked[:2]]
        return ' '.join(f'[page {p}] {text}' for p,text in passages)[:3200],sorted({p for p,_ in passages})
    return ' '.join(f'[page {p}] {s}' for _,p,s in selected)[:3200],sorted({p for _,p,_ in selected})
