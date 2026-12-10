"""HTTP baseline on a temporary copy of the museum database and local indexes."""
import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    pos = (len(values) - 1) * p / 100
    low = int(pos)
    high = min(low + 1, len(values) - 1)
    return round(values[low] + (values[high] - values[low]) * (pos - low), 2)


def summary(values):
    return {'n': len(values), 'p50_ms': percentile(values, 50), 'p95_ms': percentile(values, 95),
            'max_ms': round(max(values), 2) if values else None}


def clone_data(target):
    source = ROOT / 'data'
    shutil.copytree(source, target, ignore=shutil.ignore_patterns('museum.db*', 'traces.jsonl*'))
    original = sqlite3.connect(source / 'museum.db')
    clone = sqlite3.connect(target / 'museum.db')
    try:
        original.backup(clone)
    finally:
        original.close()
        clone.close()


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


async def endpoint_samples(base, path, method='GET', payload=None, runs=100, source_ip='127.0.0.2', expected=(200,)):
    transport = httpx.AsyncHTTPTransport(local_address=source_ip, trust_env=False)
    elapsed = []
    failures = []
    async with httpx.AsyncClient(transport=transport, timeout=20) as client:
        for _ in range(runs):
            start = time.perf_counter()
            try:
                response = await client.request(method, base + path, json=payload)
                elapsed.append((time.perf_counter() - start) * 1000)
                if response.status_code not in expected:
                    failures.append({'status': response.status_code, 'body': response.text[:120]})
            except Exception as exc:
                failures.append({'error': type(exc).__name__})
    result = summary(elapsed)
    result['failures'] = failures[:3]
    return result


async def chat_once(client, base, artifact_id, question, session_id):
    start = time.perf_counter()
    first_event = None
    ttft = None
    path = None
    result_ok = False
    current_event = None
    async with client.stream('POST', base + '/api/chat', json={
        'artifact_id': artifact_id, 'question': question, 'session_id': session_id,
        'allow_web': False, 'history': [],
    }, timeout=httpx.Timeout(connect=5, read=90, write=10, pool=5)) as response:
        if response.status_code >= 400:
            await response.aread()
            return {'status': response.status_code, 'total_ms': (time.perf_counter() - start) * 1000}
        data_lines = []
        async for line in response.aiter_lines():
            if line.startswith('event: '):
                current_event = line[7:]
            elif line.startswith('data: '):
                data_lines.append(line[6:])
            elif not line and current_event:
                now = (time.perf_counter() - start) * 1000
                if first_event is None:
                    first_event = now
                value = json.loads('\n'.join(data_lines)) if data_lines else {}
                if current_event == 'token' and ttft is None:
                    ttft = now
                elif current_event == 'done':
                    result_ok = not bool(value.get('error'))
                    path = (value.get('pipeline') or {}).get('path')
                data_lines = []
                current_event = None
    return {'status': 200, 'path': path, 'ok': result_ok,
            'first_event_ms': round(first_event, 2) if first_event is not None else None,
            'ttft_ms': round(ttft, 2) if ttft is not None else None,
            'total_ms': round((time.perf_counter() - start) * 1000, 2)}


async def chat_samples(base, source_ip, artifact_id, question, runs, warm=False):
    transport = httpx.AsyncHTTPTransport(local_address=source_ip, trust_env=False)
    rows = []
    async with httpx.AsyncClient(transport=transport, timeout=90) as client:
        if warm:
            response = await client.post(base + f'/api/artifacts/{artifact_id}/warm')
            response.raise_for_status()
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                health = (await client.get(base + '/api/health')).json()
                if not health.get('warm_in_flight') and health.get('last_warmed_id') == artifact_id:
                    break
                await asyncio.sleep(.25)
        for number in range(runs):
            rows.append(await chat_once(client, base, artifact_id, question, f'perf-{source_ip}-{number}'))
    return rows


def get_chat_fixtures():
    traces = ROOT / 'docs' / 'trace_samples.jsonl'
    found = {}
    for line in traces.read_text(encoding='utf8').splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        path = row.get('path')
        if path in {'structured_fast_path', 'corrective_rag_local', 'refusal_no_llm', 'refusal_with_llm'}:
            found.setdefault(path, (row.get('artifact_id'), row.get('question')))
    return found


async def run(args):
    report = {'measured_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'method': 'isolated SQLite copy; MySQL disabled; local Ollama; no RAG threshold or answer/scoring changes', 'metrics': {}}
    with tempfile.TemporaryDirectory(prefix='p-', dir=ROOT / 'logs') as folder:
        data_dir = Path(folder) / 'data'
        clone_started = time.perf_counter()
        clone_data(data_dir)
        report['temporary_data_copy_seconds'] = round(time.perf_counter() - clone_started, 2)
        db = sqlite3.connect(data_dir / 'museum.db')
        try:
            record = db.execute("SELECT id,payload FROM artifacts WHERE payload != '' ORDER BY id LIMIT 1").fetchone()
        finally:
            db.close()
        if not record:
            raise RuntimeError('No QR payload exists in isolated museum.db')
        artifact_id, payload = record
        port = free_port()
        base = f'http://127.0.0.1:{port}'
        profile_path = Path(folder) / 'startup.prof'
        server_log = Path(folder) / 'backend.log'
        environment = os.environ.copy()
        environment.update({
            'MUSEUM_DATA_DIR': str(data_dir), 'MYSQL_ENABLED': 'false',
            'AUTH_ENABLED': 'false', 'ENABLE_ANSWER_CACHE': 'true',
            'DEBUG_TRACE': 'true', 'ROAMING_RAG': 'true', 'ENABLE_WEB_FALLBACK': 'false',
        })
        process = None
        try:
            with server_log.open('w', encoding='utf8') as output:
                process = subprocess.Popen([sys.executable, str(ROOT / 'scripts' / 'bench_server.py'),
                                            '--port', str(port), '--profile', str(profile_path)],
                                           cwd=ROOT, env=environment, stdout=output, stderr=subprocess.STDOUT)
                startup = time.perf_counter()
                deadline = time.monotonic() + 240
                health = None
                with httpx.Client(trust_env=False) as client:
                    while time.monotonic() < deadline and process.poll() is None:
                        try:
                            candidate = client.get(base + '/api/health', timeout=2)
                            if candidate.status_code == 200:
                                health = candidate.json()
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(.25)
                report['cold_start_to_health_ms'] = round((time.perf_counter() - startup) * 1000, 2)
                report['health_at_start'] = health
                if not health:
                    output.flush()
                    raise RuntimeError(f'Isolated backend exited before health was ready (exit={process.poll()}); see {server_log}')
                warm_deadline = time.monotonic() + 240
                warming_health_times = []
                warming_health_failures = []
                async with httpx.AsyncClient(trust_env=False, timeout=3) as warm_client:
                    while time.monotonic() < warm_deadline:
                        readiness = health.get('readiness') or {}
                        if readiness.get('models') not in ('warming',) and readiness.get('ollama') not in ('warming',):
                            break
                        await asyncio.sleep(1.5)
                        probe_started = time.perf_counter()
                        try:
                            probe = await warm_client.get(base + '/api/health')
                            warming_health_times.append((time.perf_counter() - probe_started) * 1000)
                            if probe.status_code == 200:
                                health = probe.json()
                            else:
                                warming_health_failures.append(probe.status_code)
                        except httpx.HTTPError as exc:
                            warming_health_failures.append(type(exc).__name__)
                            continue
                report['cold_start_to_models_ready_ms'] = round((time.perf_counter() - startup) * 1000, 2)
                report['health_when_benchmarked'] = health
                report['metrics']['health_while_models_warm'] = summary(warming_health_times)
                report['metrics']['health_while_models_warm']['failures'] = warming_health_failures[:5]
                report['metrics']['health'] = await endpoint_samples(base, '/api/health', runs=args.runs, source_ip='127.0.0.2')
                report['metrics']['match'] = await endpoint_samples(base, '/api/match', 'POST', {'payload': payload}, args.runs, '127.0.0.3')
                report['metrics']['artifact'] = await endpoint_samples(base, f'/api/artifacts/{artifact_id}?via=scan', runs=args.runs, source_ip='127.0.0.4')
                report['metrics']['collection_list'] = await endpoint_samples(base, '/api/artifacts?limit=24&offset=0', runs=args.runs, source_ip='127.0.0.5')
                report['metrics']['warm_endpoint'] = await endpoint_samples(base, f'/api/artifacts/{artifact_id}/warm', 'POST', {}, args.runs, '127.0.0.6', expected=(202,))

                fixtures = get_chat_fixtures()
                chat_results = {}
                if args.chat_runs:
                    for offset, path in enumerate(('structured_fast_path', 'refusal_no_llm', 'refusal_with_llm', 'corrective_rag_local')):
                        fixture = fixtures.get(path)
                        if not fixture or not fixture[0] or not fixture[1]:
                            continue
                        rows = await chat_samples(base, f'127.0.0.{10+offset}', fixture[0], fixture[1], args.chat_runs,
                                                  warm=(path == 'corrective_rag_local'))
                        chat_results[path] = {'observed_paths': sorted({str(x.get('path')) for x in rows}),
                                               'first_event': summary([x['first_event_ms'] for x in rows if x.get('first_event_ms') is not None]),
                                               'ttft': summary([x['ttft_ms'] for x in rows if x.get('ttft_ms') is not None]),
                                               'total': summary([x['total_ms'] for x in rows])}
                    report['metrics']['chat'] = chat_results
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

        if profile_path.exists():
            import pstats
            from io import StringIO
            output = StringIO()
            pstats.Stats(str(profile_path), stream=output).strip_dirs().sort_stats('cumtime').print_stats(20)
            report['startup_profile_top20'] = output.getvalue()
        else:
            report['startup_profile_top20'] = 'No profiler output was produced.'
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--runs', type=int, default=100, help='HTTP samples per endpoint and per loopback client')
    parser.add_argument('--chat-runs', type=int, default=0, help='optional model path samples; each uses local Ollama')
    parser.add_argument('--output', type=Path, default=ROOT / 'docs' / 'performance_baseline.json')
    args = parser.parse_args()
    report = asyncio.run(run(args))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(f"Saved isolated performance measurements to {args.output}")
    print(json.dumps({k: v for k, v in report.items() if k in ('cold_start_to_health_ms', 'metrics')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
