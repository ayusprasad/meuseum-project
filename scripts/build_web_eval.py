"""Build >= 60 on-topic web-eligible questions across >= 15 artifacts."""
import json
import random
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.rag.web_fallback import on_topic


def main():
    db = sqlite3.connect(ROOT / 'data' / 'museum.db')
    db.row_factory = sqlite3.Row
    records = [dict(r) for r in db.execute('SELECT id, title, details FROM artifacts ORDER BY id')]
    random.Random(20261206).shuffle(records)
    templates = [
        'What later artistic movements or artists were influenced by this artwork or its tradition?',
        'How do art historians outside this museum compare this object to similar works in other collections?',
        'What broader historical events were happening in this culture around the time the object was made?',
    ]
    rows = []
    for record in records[:20]:
        for idx, question in enumerate(templates, 1):
            assert on_topic(question, record), f"Not on topic: {record['id']} {question}"
            rows.append({
                'id': f"{record['id']}-web-{idx}",
                'artifact_id': record['id'],
                'artifact_title': record['title'],
                'category': 'web_eligible',
                'question': question,
                'answerable_online': True,
            })
    out = ROOT / 'data' / 'web_eval_dataset.jsonl'
    out.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf8')
    print(f'Wrote {len(rows)} web-eligible questions across 20 artifacts to {out}')


if __name__ == '__main__':
    main()
