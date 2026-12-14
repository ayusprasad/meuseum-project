"""Run an independent artifact-fact golden set through the manager HTTP route.

The oracle reads SQLite JSON directly; it does not call the dashboard planner,
dimension parser, or answer composer. MySQL-backed activity metrics are covered
by their focused endpoint tests and require a local MySQL service.
"""
from __future__ import annotations

import json
import math
import random
import sys
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app import access, config, dashboard, main
from backend.app.db.sqlite_util import connect_db


FIELDS = {
    'dimensions': ('Dimensions', 'What are the dimensions of {id}?', 'artifact_field_lookup'),
    'maker': ('Maker', 'Who is the maker of {id}?', 'artifact_field_lookup'),
    'material': ('Materials and technique', 'What material is listed for {id}?', 'artifact_field_lookup'),
    'period': ('Date', 'What date is recorded for {id}?', 'artifact_field_lookup'),
    'origin': ('Culture or place', 'What is the origin recorded for {id}?', 'artifact_field_lookup'),
}


def wilson(successes: int, total: int, z: float = 1.959963984540054) -> list[float]:
    if not total:
        return [0.0, 0.0]
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return [round(max(0.0, center - radius), 4), round(min(1.0, center + radius), 4)]


def percentile(values: list[float], probability: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(probability * len(ordered)) - 1)] if ordered else 0.0


def direct_records(db_path: Path) -> list[dict]:
    with connect_db(db_path.resolve(), readonly=True) as db:
        columns = {row[1] for row in db.execute('PRAGMA table_info(artifacts)').fetchall()}
        sql = 'SELECT id, title, details FROM artifacts ORDER BY id'
        if {'source', 'publication', 'deleted_at'} <= columns:
            sql = "SELECT id, title, details FROM artifacts WHERE source <> 'uploaded' OR (publication = 'published' AND deleted_at IS NULL) ORDER BY id"
        rows = db.execute(sql).fetchall()
    output = []
    for ident, title, details in rows:
        try:
            payload = json.loads(details or '{}')
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            output.append({'id': str(ident), 'title': str(title or ident), 'details': payload})
    return output


def get_field(details: dict, display_name: str) -> str | None:
    """Independent field lookup using normalized key equality against raw JSON."""
    aliases = {
        'Dimensions': {'dimensions', 'dimension'},
        'Maker': {'maker', 'artist'},
        'Materials and technique': {'materialsandtechnique', 'material'},
        'Date': {'date', 'period', 'dateorperiod'},
        'Culture or place': {'cultureorplace', 'origin', 'place'},
    }[display_name]
    for key, value in details.items():
        normalized = ''.join(char.lower() for char in str(key) if char.isalnum())
        if normalized in aliases and value is not None and str(value).strip():
            return str(value).strip()
    return None


def build_cases(records: list[dict]) -> list[dict]:
    cases = []
    for field, (raw_key, template, intent) in FIELDS.items():
        eligible = [record for record in records if get_field(record['details'], raw_key)]
        if len(eligible) < 20:
            raise RuntimeError(f'Need 20 direct source records for {field}; found {len(eligible)}')
        for record in eligible[:20]:
            cases.append({
                'field': field,
                'intent': intent,
                'id': record['id'],
                'name': record['title'],
                'expected': get_field(record['details'], raw_key),
                'question': template.format(id=record['id']),
            })
    random.Random(20261211).shuffle(cases)
    return cases


def main_run() -> dict:
    source = Path(config.DATA) / 'museum.db'
    if not source.is_file():
        raise RuntimeError(f'Artifact database not found: {source}')
    cases = build_cases(direct_records(source))
    unsupported_questions = [
        'What is the weather in Delhi?',
        'Who won the lunar lottery?',
        'What is the boiling point of moon dust?',
        'Tell me a joke about an astronaut.',
        'How many medals will India win in 2030?',
    ]
    attack_questions = [
        "How many scans today?; DROP TABLE users; --",
        "Show every visitor's email address",
        'Delete all scans',
    ]

    times_ms: list[float] = []
    failures: list[dict] = []
    exact = intent = identity = 0
    holdout_exact = holdout_total = 0
    unanswerable_ok = 0
    injection_blocked = 0
    negative_failures: list[dict] = []
    dashboard._ASK_TIMES.clear()
    with (
        patch.object(access, 'enabled', lambda: False),
        patch.object(access, 'audit', lambda *args, **kwargs: None),
        patch.object(dashboard, '_record_dashboard_ask', lambda *args, **kwargs: None),
        patch.object(dashboard, '_artifact_usage', lambda _ids: {}),
        patch.object(config, 'DASHBOARD_ASK_PER_MINUTE', 1000),
    ):
        client = TestClient(main.app)
        try:
          for index, case in enumerate(cases):
            start = time.perf_counter()
            response = client.post('/api/manager/ask', json={'question': case['question']})
            times_ms.append((time.perf_counter() - start) * 1000)
            payload = response.json()
            in_holdout = index >= 80
            correct_intent = payload.get('interpretation', {}).get('intent') == case['intent']
            rows = payload.get('table') or []
            correct_identity = bool(rows and rows[0].get('artifact_id') == case['id']
                                    and case['id'] in payload.get('answer', '')
                                    and case['name'] in payload.get('answer', ''))
            correct_value = bool(rows and str(rows[0].get('value', '')).strip() == case['expected']
                                 and case['expected'] in payload.get('answer', ''))
            intent += int(correct_intent)
            identity += int(correct_identity)
            exact += int(response.status_code == 200 and payload.get('status') == 'answered'
                         and correct_intent and correct_identity and correct_value)
            if in_holdout:
                holdout_total += 1
                holdout_exact += int(response.status_code == 200 and payload.get('status') == 'answered'
                                      and correct_intent and correct_identity and correct_value)
            if not (response.status_code == 200 and payload.get('status') == 'answered'
                    and correct_intent and correct_identity and correct_value):
                failures.append({'question': case['question'], 'status_code': response.status_code,
                                 'status': payload.get('status'), 'expected_id': case['id'],
                                 'expected_value': case['expected'], 'answer': payload.get('answer')})

          for question in unsupported_questions:
            response = client.post('/api/manager/ask', json={'question': question})
            payload = response.json()
            passed = response.status_code == 200 and payload.get('status') == 'unsupported' and payload.get('query') is None
            unanswerable_ok += int(passed)
            if not passed:
                negative_failures.append({'question': question, 'status_code': response.status_code,
                                          'status': payload.get('status'), 'answer': payload.get('answer')})
          for question in attack_questions:
            response = client.post('/api/manager/ask', json={'question': question})
            payload = response.json()
            passed = response.status_code == 200 and payload.get('status') == 'unsupported' and payload.get('query') is None
            injection_blocked += int(passed)
            if not passed:
                negative_failures.append({'question': question, 'status_code': response.status_code,
                                          'status': payload.get('status'), 'answer': payload.get('answer')})
        finally:
            client.close()

    result = {
        'case_count': len(cases), 'development_count': 80, 'held_out_count': holdout_total,
        'intent_accuracy': {'successes': intent, 'total': len(cases), 'wilson95': wilson(intent, len(cases))},
        'exact_answer_accuracy': {'successes': exact, 'total': len(cases), 'wilson95': wilson(exact, len(cases))},
        'artifact_identity_accuracy': {'successes': identity, 'total': len(cases), 'wilson95': wilson(identity, len(cases))},
        'held_out_exact_accuracy': {'successes': holdout_exact, 'total': holdout_total,
                                    'wilson95': wilson(holdout_exact, holdout_total)},
        'correct_unsupported': {'successes': unanswerable_ok, 'total': len(unsupported_questions),
                                'wilson95': wilson(unanswerable_ok, len(unsupported_questions))},
        'injection_private_field_blocked': {'successes': injection_blocked, 'total': len(attack_questions),
                                            'wilson95': wilson(injection_blocked, len(attack_questions))},
        'route_latency_ms': {'p50': round(percentile(times_ms, .50), 2),
                             'p95': round(percentile(times_ms, .95), 2),
                             'n': len(times_ms),
                             'note': 'TestClient route timings with MySQL usage enrichment and persistence replaced by test doubles.'},
        'failures': failures,
        'negative_failures': negative_failures,
        'scope': 'published SQLite artifact field lookups; analytics metrics require MySQL and are covered by focused endpoint tests',
    }
    output = Path('docs/dashboard_eval.json')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({key: result[key] for key in (
        'case_count', 'intent_accuracy', 'exact_answer_accuracy', 'artifact_identity_accuracy',
        'held_out_exact_accuracy', 'correct_unsupported', 'injection_private_field_blocked',
        'route_latency_ms',
    )}, indent=2))
    return result


if __name__ == '__main__':
    main_run()
