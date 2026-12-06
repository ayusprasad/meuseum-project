"""Compare exported manual reviews with Part 5 held-out automatic verdicts."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if len(sys.argv) != 2:
    raise SystemExit('Usage: python scripts/review_agreement.py path/to/museum-review.json')
reviews = json.loads(Path(sys.argv[1]).read_text(encoding='utf8'))
rows_path = ROOT / 'docs' / 'eval_heldout_v2.jsonl'
if not rows_path.exists():
    rows_path = ROOT / 'docs' / 'deterministic_heldout.jsonl'
rows = [json.loads(x) for x in rows_path.read_text(encoding='utf8').splitlines()]
pairs = [(bool(r['correct']), reviews[r['id']] == 'Correct') for r in rows if reviews.get(r['id']) in ('Correct', 'Incorrect')]
agree = sum(a == b for a, b in pairs)
print(f'Agreement: {agree}/{len(pairs)} ({(100*agree/len(pairs)):.1f}%); unclear and unreviewed answers excluded' if pairs else 'No reviewed Correct/Incorrect verdicts found.')
