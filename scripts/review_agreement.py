"""Compare exported manual reviews with deterministic checkpoint verdicts."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
if len(sys.argv)!=2:raise SystemExit('Usage: python scripts/review_agreement.py path/to/museum-review.json')
reviews=json.loads(Path(sys.argv[1]).read_text(encoding='utf8'))
rows=[json.loads(x) for x in (ROOT/'docs/deterministic_heldout.jsonl').read_text(encoding='utf8').splitlines()]
pairs=[(r['correct'],reviews[r['id']]=='Correct') for r in rows if reviews.get(r['id']) in ('Correct','Incorrect')]
print(f'Agreement: {sum(a==b for a,b in pairs)}/{len(pairs)}; unclear and unreviewed answers excluded')
