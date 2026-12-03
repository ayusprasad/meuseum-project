"""Small deterministic smoke evaluation, not a substitute for human-labelled QA."""
import json, re, sqlite3, sys
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from fastapi.testclient import TestClient
from backend.app.main import app, limits

db=sqlite3.connect(root/'data/museum.db');db.row_factory=sqlite3.Row
examples=[]
for row in db.execute('select id,details from artifacts order by id'):
    details=json.loads(row['details'])
    if all(k in details for k in ('Materials and technique','Date','Culture or place')):
        examples.extend([(row['id'],'What materials were used?',details['Materials and technique']),
                         (row['id'],'When was it made?',details['Date']),
                         (row['id'],'Where is it from?',details['Culture or place'])])
    if len(examples)>=30: break
answerable=len(examples);examples += [(x[0],'What is the weather on Mars right now?',None) for x in examples[::3]]
correct=refused=hallucinated=0
with TestClient(app) as client:
    for ident,question,expected in examples:
        limits.clear()
        text=client.post('/api/chat',json={'artifact_id':ident,'question':question}).text
        tokens=re.findall(r'^event: token\ndata: (.+)$',text,re.M)
        answer=''.join(json.loads(x) for x in tokens)
        if expected is None:
            refused+=int("don't know" in answer.lower() or 'not cover' in answer.lower())
        else:
            correct+=int(expected.lower() in answer.lower())
            # Heuristic only: check answer's numbers against its expected value and page citation.
            numbers=re.findall(r'\b\d+(?:[.,:/-]\d+)*\b',answer.replace('(page 1)',''))
            hallucinated+=int(any(n not in expected for n in numbers))
print(f'Field extraction: {correct}/{answerable} exact expected values')
print(f'Off-topic refusals: {refused}/{len(examples)-answerable}')
print(f'Numeric heuristic flags: {hallucinated}/{answerable} (not a measured hallucination rate)')
print('Automatically generated field questions; no human-reviewed free-form or LLM answers were evaluated.')
