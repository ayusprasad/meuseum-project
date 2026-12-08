"""Capture a live HTTP cross-artifact decision without logging prompts or secrets."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app import config
from backend.app.rag.integrity import chunk_reference
from backend.app.rag.structured import referenced_structured_answer, structured_answer
from backend.app.rag.trace import find_trace


def events(body):
    result = {}
    for block in body.replace('\r\n', '\n').split('\n\n'):
        lines = block.splitlines()
        if len(lines) > 1 and lines[0].startswith('event: ') and lines[1].startswith('data: '):
            result.setdefault(lines[0][7:], []).append(json.loads(lines[1][6:]))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--base', default='http://127.0.0.1:8001')
    parser.add_argument('--scanned', default='CMA-101358')
    parser.add_argument('--target', default='UPL-000008')
    parser.add_argument('--question')
    args = parser.parse_args()
    question = args.question or f'What material is {args.target} made from?'
    with httpx.Client(timeout=90) as client:
        response = client.post(args.base + '/api/chat', json={
            'artifact_id': args.scanned, 'question': question, 'allow_web': True,
        })
        response.raise_for_status()
        observed = events(response.text)
    done = observed['done'][0]
    trace = find_trace(config.DATA, done['request_id'])
    if trace is None:
        raise RuntimeError('Live request trace was not persisted')
    with sqlite3.connect(config.DATA / 'museum.db') as db:
        rows = db.execute('SELECT id,title,details FROM artifacts WHERE id IN (?,?)',
                          (args.scanned, args.target)).fetchall()
        records = {ident: {'title': title, 'details': json.loads(details)} for ident, title, details in rows}
        chunk_rows = db.execute('SELECT artifact_id,page,section,text FROM chunks WHERE artifact_id IN (?,?)',
                                (args.scanned, args.target)).fetchall()
    lookup = {}
    for ident, page, section, text in chunk_rows:
        ref = chunk_reference(ident, {'page': page, 'section': section, 'text': text})
        lookup[ref['id']] = {'artifact_id': ident, 'page': page, 'section': section,
                             'preview': text[:240]}
    local_hits = trace.get('vector_db', {}).get('hits', [])
    roaming_hits = trace.get('roaming', {}).get('hits', [])
    report = {
        'request_id': done['request_id'], 'scanned_artifact': args.scanned,
        'target_artifact': args.target, 'question': question,
        'answer': ''.join(observed.get('token', [])),
        'path': done['pipeline']['path'],
        'retrieved_chunks': [dict(hit, chunk=lookup.get(hit.get('chunk_id'))) for hit in local_hits],
        'bm25_hits': trace.get('bm25_hits', []),
        'local_rerank_scores': trace.get('reranker_scores', []),
        'roaming_hits': [dict(hit, chunk=lookup.get(hit.get('chunk_id'))) for hit in roaming_hits],
        'roaming_sources': trace.get('roaming', {}).get('sources', []),
        'initial_crag_band': trace.get('initial_crag_label'),
        'final_crag_band': trace.get('final_crag_label'),
        'thresholds': {'T_HIGH': config.T_HIGH, 'T_LOW': config.T_LOW,
                       'T_VERY_LOW': config.T_VERY_LOW},
        'structured_fast_path_result': None if args.target != args.scanned else structured_answer(
            question, records[args.scanned]['details']),
        'named_artifact_field_result': referenced_structured_answer(
            question, args.target, records[args.target]['title'], records[args.target]['details']),
        'target_material_field': records[args.target]['details'].get('Materials and technique'),
        'target_date_field': records[args.target]['details'].get('Date'),
        'target_maker_field': records[args.target]['details'].get('Maker'),
        'refusal_reason': trace.get('refusal_reason'),
        'llm_calls': trace.get('llm_calls'),
        'integrity_passed': trace.get('integrity', {}).get('passed'),
        'web_used': trace.get('web', {}).get('used'),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf8')
    print(json.dumps({key: report[key] for key in (
        'request_id', 'path', 'initial_crag_band', 'final_crag_band',
        'thresholds', 'structured_fast_path_result', 'refusal_reason',
        'llm_calls', 'integrity_passed', 'web_used')}, indent=2))
    print('local_hits=', len(local_hits), 'roaming_hits=', len(roaming_hits), 'saved=', args.out)


if __name__ == '__main__':
    main()
