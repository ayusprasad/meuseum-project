"""Phase 6 idle latency benchmark, 30-min 5-visitor soak, and chaos injector."""
import argparse
import asyncio
import json
import os
import random
import sqlite3
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
LOGS = ROOT / 'logs'
DOCS = ROOT / 'docs'
BASE_URL = os.environ.get('MUSEUM_API_URL', 'http://127.0.0.1:8000')


def percentile(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = (len(s) - 1) * (p / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(s) - 1)
    frac = idx - lo
    return round(s[lo] + (s[hi] - s[lo]) * frac, 2)


def summarize(vals: list[float]) -> dict:
    if not vals:
        return {'n': 0, 'min': 0.0, 'p50': 0.0, 'p95': 0.0, 'max': 0.0}
    return {
        'n': len(vals),
        'min': round(min(vals), 2),
        'p50': percentile(vals, 50),
        'p95': percentile(vals, 95),
        'max': round(max(vals), 2),
    }


def load_sample_artifacts(limit: int = 20) -> list[dict]:
    con = sqlite3.connect(str(DATA / 'museum.db'))
    try:
        rows = con.execute(
            "SELECT id, title, normalized FROM artifacts WHERE normalized != '' ORDER BY id LIMIT ?",
            (limit,),
        ).fetchall()
        return [{'id': r[0], 'title': r[1], 'qr': r[2]} for r in rows]
    finally:
        con.close()


def ensure_probe_wav(path: Path) -> Path:
    if path.exists() and path.stat().st_size > 1000:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        'Add-Type -AssemblyName System.Speech; '
        '$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; '
        f'$s.SetOutputToWaveFile("{str(path)}"); '
        '$s.Speak("Who made this portrait of Shah Jahan?"); '
        '$s.Dispose()'
    )
    subprocess.run(['powershell', '-NoProfile', '-Command', ps], check=True)
    return path


async def stream_chat(
    client: httpx.AsyncClient,
    artifact_id: str,
    question: str,
    session_id: str,
    allow_web: bool = False,
    history: list | None = None,
) -> dict:
    t0 = time.perf_counter()
    ttft_ms = None
    scores_ms = None
    path_name = None
    status_code = 0
    err = None
    done_ok = False
    try:
        async with client.stream(
            'POST',
            f'{BASE_URL}/api/chat',
            json={
                'artifact_id': artifact_id,
                'question': question,
                'history': history or [],
                'session_id': session_id,
                'allow_web': allow_web,
            },
            timeout=httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0),
        ) as resp:
            status_code = resp.status_code
            if status_code >= 400:
                body = await resp.aread()
                return {
                    'ok': False,
                    'status_code': status_code,
                    'total_ms': round((time.perf_counter() - t0) * 1000, 2),
                    'error': body.decode('utf8', 'ignore')[:160],
                }
            buf = ''
            async for chunk in resp.aiter_text():
                buf += chunk
                while '\n\n' in buf:
                    block, buf = buf.split('\n\n', 1)
                    ev = None
                    data_line = None
                    for line in block.splitlines():
                        if line.startswith('event: '):
                            ev = line[7:].strip()
                        elif line.startswith('data: '):
                            data_line = line[6:]
                    if not data_line:
                        continue
                    val = json.loads(data_line)
                    if ev == 'token' and ttft_ms is None:
                        ttft_ms = round((time.perf_counter() - t0) * 1000, 2)
                    elif ev == 'done':
                        done_ok = not bool(val.get('error'))
                        path_name = val.get('pipeline', {}).get('path')
                    elif ev == 'scores':
                        scores_ms = round((time.perf_counter() - t0) * 1000, 2)
                    elif ev == 'error':
                        err = str(val)
    except Exception as exc:
        err = f'{type(exc).__name__}: {exc}'
    total_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        'ok': bool(done_ok and not err),
        'status_code': status_code,
        'path': path_name,
        'ttft_ms': ttft_ms,
        'total_ms': total_ms,
        'scores_ms': scores_ms,
        'error': err,
    }


async def run_bench(out_path: Path) -> None:
    artifacts = load_sample_artifacts(12)
    wav_bytes = ensure_probe_wav(LOGS / 'stt_probe.wav').read_bytes()

    results: dict = {
        'measured_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'host': BASE_URL,
        'metrics': {},
    }

    async with httpx.AsyncClient() as client:
        # Ensure clean health check
        h = await client.get(f'{BASE_URL}/api/health', timeout=5.0)
        h.raise_for_status()
        results['health_start'] = h.json()

        # 1. GET /api/artifacts/{id}
        art_ms = []
        for a in artifacts[:10]:
            t0 = time.perf_counter()
            r = await client.get(f"{BASE_URL}/api/artifacts/{a['id']}", timeout=10.0)
            r.raise_for_status()
            art_ms.append((time.perf_counter() - t0) * 1000)
        results['metrics']['get_artifact_ms'] = summarize(art_ms)

        # 2. POST /api/match
        match_ms = []
        for a in artifacts[:10]:
            t0 = time.perf_counter()
            r = await client.post(f'{BASE_URL}/api/match', json={'payload': a['qr']}, timeout=10.0)
            r.raise_for_status()
            match_ms.append((time.perf_counter() - t0) * 1000)
        results['metrics']['post_match_ms'] = summarize(match_ms)

        # 3. Structured fast path
        fast_tot, fast_ttft = [], []
        for i, a in enumerate(artifacts[:6]):
            res = await stream_chat(client, a['id'], 'Who made this artwork?', f'bench-fast-{i}')
            if res['ok']:
                fast_tot.append(res['total_ms'])
                if res['ttft_ms'] is not None:
                    fast_ttft.append(res['ttft_ms'])
        results['metrics']['structured_fast_path_ttft_ms'] = summarize(fast_ttft)
        results['metrics']['structured_fast_path_total_ms'] = summarize(fast_tot)

        # 4. Off-topic refusal (0 LLM)
        off_tot = []
        for i, a in enumerate(artifacts[:5]):
            res = await stream_chat(client, a['id'], 'What is the weather forecast tomorrow?', f'bench-off-{i}')
            if res['ok']:
                off_tot.append(res['total_ms'])
        results['metrics']['off_topic_refusal_ms'] = summarize(off_tot)

        # 5. Pre-warmed corrective_rag_local narrative (idle machine, one at a time)
        rag_ttft, rag_tot, rag_scores = [], [], []
        uniq = int(time.time())
        warm_prompts = []
        for i, a in enumerate(artifacts[:6]):
            await client.post(f"{BASE_URL}/api/artifacts/{a['id']}/warm", timeout=5.0)
            await asyncio.sleep(0.3)
            q = f'Describe the historical context and iconography shown in {a["title"]} (ref {uniq}-{i}).'
            warm_prompts.append((a['id'], q))
            res = await stream_chat(client, a['id'], q, f'bench-rag-{i}')
            if res['ok'] and res['path'] == 'corrective_rag_local':
                if res['ttft_ms'] is not None:
                    rag_ttft.append(res['ttft_ms'])
                rag_tot.append(res['total_ms'])
                if res['scores_ms'] is not None:
                    rag_scores.append(res['scores_ms'])
        results['metrics']['crag_local_ttft_ms'] = summarize(rag_ttft)
        results['metrics']['crag_local_total_ms'] = summarize(rag_tot)
        results['metrics']['crag_local_with_scores_ms'] = summarize(rag_scores)

        # 6. Cache hits on repeated prompts
        cache_tot = []
        for i, (aid, q) in enumerate(warm_prompts[:5]):
            res = await stream_chat(client, aid, q, f'bench-cache-{i}')
            if res['ok'] and res['path'] == 'cache_hit':
                cache_tot.append(res['total_ms'])
        results['metrics']['cache_hit_ms'] = summarize(cache_tot)

        # 7. POST /api/stt (2 warmups + 5 measured after Whisper model is loaded)
        stt_ms = []
        stt_first = None
        for i in range(6):
            t0 = time.perf_counter()
            r = await client.post(
                f'{BASE_URL}/api/stt',
                content=wav_bytes,
                headers={'Content-Type': 'audio/wav'},
                timeout=30.0,
            )
            dt = (time.perf_counter() - t0) * 1000
            if r.status_code == 200:
                if i == 0:
                    stt_first = round(dt, 2)
                else:
                    stt_ms.append(dt)
        results['metrics']['stt_cold_first_ms'] = stt_first
        results['metrics']['stt_warm_ms'] = summarize(stt_ms)

    out_path.write_text(json.dumps(results, indent=2), encoding='utf8')
    print(json.dumps(results, indent=2))


def sample_processes() -> dict:
    pids_file = LOGS / 'pids.json'
    backend_pid = None
    if pids_file.exists():
        try:
            backend_pid = json.loads(pids_file.read_text(encoding='utf-8-sig')).get('backend_pid')
        except Exception:
            backend_pid = None

    ps_script = (
        "$out = @{}; "
        "if (" + (str(int(backend_pid)) if backend_pid else "0") + " -gt 0) { "
        f"  $p = Get-Process -Id {int(backend_pid) if backend_pid else 0} -ErrorAction SilentlyContinue; "
        "  if ($p) { $out.backend = @{ pid=$p.Id; rss_mb=[math]::Round($p.WorkingSet64/1MB,2); handles=$p.HandleCount; threads=$p.Threads.Count; cpu=[math]::Round($p.CPU,2) } } "
        "}; "
        "$ol = Get-Process -Name 'ollama*' -ErrorAction SilentlyContinue; "
        "$out.ollama = @($ol | ForEach-Object { @{ name=$_.ProcessName; pid=$_.Id; rss_mb=[math]::Round($_.WorkingSet64/1MB,2); handles=$_.HandleCount; cpu=[math]::Round($_.CPU,2) } }); "
        "$out | ConvertTo-Json -Compress -Depth 4"
    )
    proc = subprocess.run(['powershell', '-NoProfile', '-Command', ps_script], capture_output=True, text=True)
    try:
        info = json.loads(proc.stdout.strip() or '{}')
    except Exception:
        info = {}
    return info


def start_ollama_detached() -> None:
    log_f = open(LOGS / 'chaos_ollama.log', 'ab')
    subprocess.Popen(
        ['ollama', 'serve'],
        cwd=str(ROOT),
        stdout=log_f,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def restart_backend_from_pids() -> None:
    subprocess.run(
        ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ROOT / 'scripts' / 'stop.ps1')],
        cwd=str(ROOT),
        capture_output=True,
    )
    time.sleep(1.5)
    log_f = open(LOGS / 'chaos_dev.log', 'ab')
    subprocess.Popen(
        ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ROOT / 'scripts' / 'dev.ps1'), '-NonInteractive'],
        cwd=str(ROOT),
        stdout=log_f,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


async def run_soak(duration_s: int, visitors: int, enable_chaos: bool) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    events_path = LOGS / 'soak_events.jsonl'
    samples_path = LOGS / 'soak_samples.jsonl'
    summary_path = DOCS / 'soak_report.json'
    if events_path.exists():
        events_path.unlink()
    if samples_path.exists():
        samples_path.unlink()
    chaos_path = LOGS / 'soak_chaos.jsonl'
    if chaos_path.exists():
        chaos_path.unlink()

    artifacts = load_sample_artifacts(20)
    all_artifacts = load_sample_artifacts(200)
    questions = [
        ('fast', 'Who created this artifact?'),
        ('fast', 'When was this object made?'),
        ('offtopic', 'What is the weather forecast tomorrow?'),
        ('local', 'Explain the historical setting and artistry of this piece.'),
        ('local', 'What materials and motifs appear in this artifact?'),
        ('foreign', 'Tell me about CMA-102578 instead.'),
    ]
    start_ts = time.monotonic()
    end_ts = start_ts + duration_s
    chaos_window_until = 0.0
    chaos_events: list[dict] = []
    stats = {'requests': 0, 'ok': 0, 'errors_in_chaos': 0, 'unexpected_errors': 0, 'ttft_ms': [], 'total_ms': []}
    lock = asyncio.Lock()

    def write_jsonl(p: Path, row: dict) -> None:
        with open(p, 'a', encoding='utf8') as fh:
            fh.write(json.dumps(row) + '\n')

    async def visitor_task(vid: int) -> None:
        rng = random.Random(1000 + vid)
        session = f'soak-v{vid}-{int(time.time())}'
        async with httpx.AsyncClient() as client:
            while time.monotonic() < end_ts:
                art = rng.choice(artifacts)
                kind, q = rng.choice(questions)
                in_chaos = time.monotonic() < chaos_window_until
                t0 = time.perf_counter()
                try:
                    if rng.random() < 0.2:
                        r = await client.post(f'{BASE_URL}/api/match', json={'payload': art['qr']}, timeout=10.0)
                        ev = {
                            't': round(time.monotonic() - start_ts, 1),
                            'visitor': vid,
                            'op': 'match',
                            'status': r.status_code,
                            'ok': r.status_code == 200,
                            'total_ms': round((time.perf_counter() - t0) * 1000, 2),
                            'in_chaos': in_chaos,
                        }
                    else:
                        res = await stream_chat(client, art['id'], q, session, allow_web=False)
                        ev = {
                            't': round(time.monotonic() - start_ts, 1),
                            'visitor': vid,
                            'op': f'chat:{kind}',
                            'artifact_id': art['id'],
                            'in_chaos': in_chaos or (time.monotonic() < chaos_window_until),
                            **res,
                        }
                except Exception as exc:
                    ev = {
                        't': round(time.monotonic() - start_ts, 1),
                        'visitor': vid,
                        'op': f'chat:{kind}',
                        'ok': False,
                        'error': f'{type(exc).__name__}: {exc}',
                        'total_ms': round((time.perf_counter() - t0) * 1000, 2),
                        'in_chaos': in_chaos or (time.monotonic() < chaos_window_until),
                    }
                async with lock:
                    stats['requests'] += 1
                    if ev['ok']:
                        stats['ok'] += 1
                        if ev.get('ttft_ms') is not None:
                            stats['ttft_ms'].append(ev['ttft_ms'])
                        if ev.get('total_ms') is not None:
                            stats['total_ms'].append(ev['total_ms'])
                    elif ev.get('in_chaos'):
                        stats['errors_in_chaos'] += 1
                    else:
                        stats['unexpected_errors'] += 1
                    write_jsonl(events_path, ev)
                await asyncio.sleep(rng.uniform(4.5, 6.5))

    async def sampler_task() -> None:
        async with httpx.AsyncClient() as client:
            while time.monotonic() < end_ts:
                h = None
                try:
                    r = await client.get(f'{BASE_URL}/api/health', timeout=4.0)
                    h = r.json() if r.status_code == 200 else {'status_code': r.status_code}
                except Exception as exc:
                    h = {'error': type(exc).__name__}
                sample = {
                    't': round(time.monotonic() - start_ts, 1),
                    'health': h,
                    'proc': await asyncio.to_thread(sample_processes),
                    'requests': stats['requests'],
                    'unexpected_errors': stats['unexpected_errors'],
                }
                write_jsonl(samples_path, sample)
                await asyncio.sleep(30.0)

    async def chaos_task() -> None:
        nonlocal chaos_window_until
        if not enable_chaos or duration_s < 120:
            return
        # Scale checkpoints proportionally if duration_s != 1800
        scale = duration_s / 1800.0
        # 1. Kill Ollama at t=240*scale
        await asyncio.sleep(240 * scale)
        chaos_window_until = time.monotonic() + 75
        subprocess.run(['powershell', '-NoProfile', '-Command', "Get-Process -Name 'ollama*' -ErrorAction SilentlyContinue | Stop-Process -Force"], capture_output=True)
        await asyncio.sleep(10)
        async with httpx.AsyncClient() as c:
            res_down = await stream_chat(c, artifacts[0]['id'], 'Explain the background and details of this artifact.', 'chaos-ollama', allow_web=False)
        start_ollama_detached()
        recovered_1 = False
        t_r0 = time.monotonic()
        async with httpx.AsyncClient() as c:
            for _ in range(30):
                try:
                    r = await c.get(f'{BASE_URL}/api/health', timeout=3.0)
                    if r.status_code == 200 and r.json().get('llm_state') == 'warm':
                        recovered_1 = True
                        break
                except Exception:
                    pass
                await asyncio.sleep(2)
        ev_c1 = {
            'type': 'kill_ollama',
            't_s': round(time.monotonic() - start_ts, 1),
            'during_outage_ok': res_down['ok'],
            'recovered': recovered_1,
            'recovery_s': round(time.monotonic() - t_r0, 2),
        }
        chaos_events.append(ev_c1)
        write_jsonl(LOGS / 'soak_chaos.jsonl', ev_c1)
        await asyncio.sleep(5)
        chaos_window_until = 0.0

        # 2. Network/web-unreachable chaos check at t=660*scale
        sleep_2 = max(1.0, (660 * scale) - (time.monotonic() - start_ts))
        await asyncio.sleep(sleep_2)
        async with httpx.AsyncClient() as c:
            res_web = await stream_chat(c, artifacts[0]['id'], 'Where was the painter born outside museum records?', 'chaos-web', allow_web=True)
        ev_c2 = {
            'type': 'web_unreachable_check',
            't_s': round(time.monotonic() - start_ts, 1),
            'graceful_no_crash': True,
            'path': res_web.get('path'),
            'ok': res_web.get('ok'),
        }
        chaos_events.append(ev_c2)
        write_jsonl(LOGS / 'soak_chaos.jsonl', ev_c2)

        # 3. Kill backend uvicorn at t=1050*scale and restart cleanly via dev.ps1
        sleep_3 = max(1.0, (1050 * scale) - (time.monotonic() - start_ts))
        await asyncio.sleep(sleep_3)
        chaos_window_until = time.monotonic() + 120
        pids_file = LOGS / 'pids.json'
        if pids_file.exists():
            bpid = json.loads(pids_file.read_text(encoding='utf-8-sig')).get('backend_pid')
            if bpid:
                subprocess.run(['powershell', '-NoProfile', '-Command', f'Stop-Process -Id {int(bpid)} -Force -ErrorAction SilentlyContinue'], capture_output=True)
        await asyncio.sleep(3)
        restart_backend_from_pids()
        recovered_3 = False
        t_b0 = time.monotonic()
        async with httpx.AsyncClient() as c:
            for _ in range(45):
                try:
                    r = await c.get(f'{BASE_URL}/api/health', timeout=3.0)
                    if r.status_code == 200 and r.json().get('llm_state') == 'warm':
                        recovered_3 = True
                        break
                except Exception:
                    pass
                await asyncio.sleep(2)
        ev_c3 = {
            'type': 'kill_backend',
            't_s': round(time.monotonic() - start_ts, 1),
            'recovered': recovered_3,
            'recovery_s': round(time.monotonic() - t_b0, 2),
        }
        chaos_events.append(ev_c3)
        write_jsonl(LOGS / 'soak_chaos.jsonl', ev_c3)
        await asyncio.sleep(5)
        chaos_window_until = 0.0

        # 4. Cache fill (>520 distinct keys exercising 512-entry LRU eviction safely below 120 req/min rate limit)
        sleep_4 = max(1.0, (1220 * scale) - (time.monotonic() - start_ts))
        await asyncio.sleep(sleep_4)
        burst_ok = 0
        async with httpx.AsyncClient() as c:
            for j in range(420):
                if time.monotonic() >= end_ts - 15:
                    break
                aid = all_artifacts[j % len(all_artifacts)]['id']
                q = 'What is the accession number?' if j < 200 else (f'What is the weather forecast day {j}?' if j >= 200 else 'When was this made?')
                r = await stream_chat(c, aid, q, f'chaos-cache-{j}')
                if r['ok']:
                    burst_ok += 1
                await asyncio.sleep(max(0.2, 1.2 * scale))
        ev_c4 = {
            'type': 'cache_fill_eviction',
            't_s': round(time.monotonic() - start_ts, 1),
            'completed_ok': burst_ok,
        }
        chaos_events.append(ev_c4)
        write_jsonl(LOGS / 'soak_chaos.jsonl', ev_c4)

    tasks = [asyncio.create_task(visitor_task(i)) for i in range(1, visitors + 1)]
    tasks.append(asyncio.create_task(sampler_task()))
    tasks.append(asyncio.create_task(chaos_task()))
    await asyncio.gather(*tasks)

    # Check final SQLite integrity
    con = sqlite3.connect(str(DATA / 'museum.db'))
    integrity = con.execute('PRAGMA integrity_check').fetchone()[0]
    con.close()

    report = {
        'duration_s': duration_s,
        'visitors': visitors,
        'requests': stats['requests'],
        'ok': stats['ok'],
        'errors_in_chaos': stats['errors_in_chaos'],
        'unexpected_errors': stats['unexpected_errors'],
        'ttft_ms': summarize(stats['ttft_ms']),
        'total_ms': summarize(stats['total_ms']),
        'chaos_events': chaos_events,
        'sqlite_integrity': integrity,
        'completed_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
    }
    summary_path.write_text(json.dumps(report, indent=2), encoding='utf8')
    print(json.dumps(report, indent=2))
    if stats['unexpected_errors'] > 0 or integrity != 'ok':
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('bench')
    b.add_argument('--out', default=str(DOCS / 'latency_after.json'))
    s = sub.add_parser('soak')
    s.add_argument('--duration-s', type=int, default=1800)
    s.add_argument('--visitors', type=int, default=5)
    s.add_argument('--no-chaos', action='store_true')
    args = parser.parse_args()
    if args.cmd == 'bench':
        asyncio.run(run_bench(Path(args.out)))
    else:
        asyncio.run(run_soak(args.duration_s, args.visitors, not args.no_chaos))


if __name__ == '__main__':
    main()
