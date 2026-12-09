"""Paired local structured-chat timing with guest role policy toggled on/off."""
import json
import math
import os
import statistics
import time
from pathlib import Path

os.environ['MYSQL_ENABLED'] = 'false'

from fastapi.testclient import TestClient

from backend.app import access, main


def p95(samples):
    return sorted(samples)[math.ceil(len(samples) * .95) - 1]


def main_run():
    original = access.enabled
    main.config.ENABLE_ANSWER_CACHE = False
    samples = {'legacy': [], 'guest_role': []}
    try:
        with TestClient(main.app) as client:
            for index in range(220):
                mode = 'guest_role' if index % 2 else 'legacy'
                access.enabled = lambda mode=mode: mode == 'guest_role'
                main.limits.clear()  # keep the same first-request limiter cost; avoid 120/min cap
                start = time.perf_counter()
                response = client.post('/api/chat', json={'artifact_id': 'CMA-101358',
                    'question': 'What material is this object made from?', 'history': []})
                elapsed = (time.perf_counter() - start) * 1000
                response.raise_for_status()
                if 'event: done' not in response.text:
                    raise RuntimeError('Structured chat did not complete')
                done = next((json.loads(line[6:]) for line in response.text.splitlines()
                             if line.startswith('data: ') and '"pipeline"' in line), None)
                if not done or done['pipeline']['path'] != 'structured_fast_path' or done['pipeline']['llm']['used']:
                    raise RuntimeError('Timing request did not use the structured field path')
                if index >= 20:  # initial local cache/model warm-up is excluded equally
                    samples[mode].append(round(elapsed, 3))
    finally:
        access.enabled = original
    result = {'method': 'One in-process TestClient, alternating 100 measured requests per mode after 20 warm-up requests; same structured question; answer cache disabled; limiter state reset before each request to avoid its 120/min cap. This isolates role-policy overhead, not network or model TTFT.',
              'legacy': {'n': 100, 'p50_ms': round(statistics.median(samples['legacy']), 3),
                         'p95_ms': round(p95(samples['legacy']), 3)},
              'guest_role': {'n': 100, 'p50_ms': round(statistics.median(samples['guest_role']), 3),
                             'p95_ms': round(p95(samples['guest_role']), 3)}}
    target = Path(__file__).resolve().parents[1] / 'docs' / 'access_latency.json'
    target.write_text(json.dumps(result, indent=2), encoding='utf8')
    print({mode: result[mode] for mode in ('legacy', 'guest_role')})


if __name__ == '__main__':
    main_run()
