"""Python diagnostic checks for scripts/doctor.ps1 (never prints secret values)."""
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import config
from backend.app.db.catalog import published
from backend.app.lan import inspect_cert
from backend.app.qr.util import decode_image, match
from backend.app.rag.web_fallback import web_runtime_config
from backend.app.voice import stt


def check(name, status, detail, fix=''):
    return {'name': name, 'status': status, 'detail': detail, 'fix': fix}


def run_checks():
    results = []
    # 1. Config sanity (presence only, never secret values)
    env_file = ROOT / '.env'
    if not env_file.is_file():
        results.append(check('env_file', 'FAIL', '.env is missing', 'Copy-Item .env.example .env'))
    else:
        results.append(check('env_file', 'PASS', '.env present'))

    ds_ok = bool(config.os.getenv('DATASET_DIR')) and Path(config.os.getenv('DATASET_DIR')).is_dir()
    results.append(
        check('dataset_dir', 'PASS', 'DATASET_DIR exists')
        if ds_ok else check('dataset_dir', 'FAIL', 'DATASET_DIR missing or invalid', 'Edit .env and set DATASET_DIR to your PDF folder')
    )
    llm_ok = bool(config.LLM_BASE_URL and config.LLM_MODEL)
    results.append(
        check('llm_config', 'PASS', f"LLM configured ({config.LLM_MODEL})")
        if llm_ok else check('llm_config', 'FAIL', 'LLM_BASE_URL or LLM_MODEL missing', 'Set LLM_BASE_URL and LLM_MODEL in .env')
    )
    thresh_ok = config.T_VERY_LOW < config.T_LOW < config.T_HIGH
    results.append(
        check('thresholds', 'PASS', 'T_VERY_LOW < T_LOW < T_HIGH')
        if thresh_ok else check('thresholds', 'FAIL', 'CRAG thresholds out of order', 'Fix T_VERY_LOW < T_LOW < T_HIGH in .env')
    )
    if config.ROAMING_RAG:
        local = urlsplit(config.LLM_BASE_URL).hostname in ('localhost', '127.0.0.1', '::1')
        results.append(check('offline_roaming', 'PASS' if local else 'FAIL',
                             'Roaming RAG is active; answer path is local-only' if local else 'Offline mode needs a loopback LLM endpoint',
                             '' if local else 'Set LLM_BASE_URL to local Ollama'))
        results.append(check('web_provider', 'PASS', 'Web provider is disabled in the answer path'))
    else:
        web = web_runtime_config()
        provider_detail = web['message'] or f"provider={web['provider']}"
        provider_detail += f"; chain={' -> '.join(web['provider_chain']) or 'none'}"
        provider_detail += f"; key_set={str(web['api_key_set']).lower()}"
        provider_detail += f"; allow_web_default={str(web['allow_web_default']).lower()}"
        provider_detail += f"; quota_remaining={web['quota_remaining']}/{web['quota_daily_limit']}"
        provider_detail += f"; timeout={web['total_budget_s']}s total/{web['fetch_timeout_s']}s per fetch"
        results.append(check('web_provider', 'PASS' if web['enabled'] else 'WARN', provider_detail))

    quota_path = config.DATA / 'web_quota.json'
    if quota_path.is_file():
        try:
            q = json.loads(quota_path.read_text(encoding='utf8'))
            results.append(check('web_quota', 'PASS', f"live_calls={q.get('count', 0)}/{q.get('cap', 80)}"))
        except Exception:
            results.append(check('web_quota', 'WARN', 'web_quota.json unreadable', 'Remove-Item data/web_quota.json'))
    else:
        results.append(check('web_quota', 'PASS', '0/80 live evaluation calls recorded'))

    # 2. Data integrity + SQLite integrity_check + vector count + 200 QR match
    db_path = config.DATA / 'museum.db'
    if not db_path.is_file():
        results.append(check('sqlite_db', 'FAIL', 'data/museum.db missing', 'python -m ingest'))
        return results

    expected_artifacts = None
    try:
        db = sqlite3.connect(f'{db_path.as_uri()}?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        integ = db.execute('PRAGMA integrity_check').fetchone()[0]
        results.append(
            check('sqlite_integrity', 'PASS', 'PRAGMA integrity_check=ok')
            if integ == 'ok' else check('sqlite_integrity', 'FAIL', f'integrity_check={integ}', 'Rebuild DB with `python -m ingest`')
        )
        arts = [dict(r) for r in db.execute('SELECT * FROM artifacts ORDER BY id')]
        visible = [a for a in arts if published(a)]
        expected_artifacts = len(visible)
        chunk_counts = dict(db.execute('SELECT artifact_id, COUNT(*) FROM chunks GROUP BY artifact_id').fetchall())
        try:
            uploads = [dict(r) for r in db.execute("SELECT artifact_id,filename FROM uploads WHERE status='added'")]
        except sqlite3.OperationalError:
            uploads = []
        db.close()

        bad_art = []
        missing_files = []
        index = {}
        dups = set()
        for a in arts:
            ident = a['id']
            img = config.DATA / 'images' / f'{ident}.webp'
            qr = config.DATA / 'qrs' / f'{ident}.png'
            if not (img.is_file() and img.stat().st_size > 0 and qr.is_file() and qr.stat().st_size > 0):
                missing_files.append(ident)
            if not json.loads(a['details'] or '{}') or not (a['summary'] or '').strip() or chunk_counts.get(ident, 0) < 1:
                bad_art.append(ident)
            k = a['normalized']
            if k:
                if k in index and index[k] != ident:
                    dups.add(k)
                else:
                    index[k] = ident
        for k in dups:
            index.pop(k, None)
        qr_ok = sum(1 for a in visible if match(a['payload'] or '', index) == a['id'])
        originals = sum(a.get('source', 'original') == 'original' for a in arts)
        community = sum(a.get('source') == 'uploaded' for a in visible)
        results.append(
            check('artifacts_media', 'PASS', f'{originals} original + {community} published uploaded; all images/QRs/details/summary/chunks present')
            if len(arts) >= 200 and not bad_art and not missing_files
            else check('artifacts_media', 'FAIL', f'artifacts={len(arts)}, missing_media={len(missing_files)}, incomplete={len(bad_art)}', 'python -m ingest')
        )
        results.append(
            check('qr_index', 'PASS', f'{qr_ok}/{len(visible)} public QR payloads resolve uniquely')
            if qr_ok == len(visible) and len(visible) >= 200
            else check('qr_index', 'FAIL', f'{qr_ok}/{len(arts)} QR payloads resolve', 'Review data/qr_overrides.json and run `python -m ingest`')
        )
        missing_uploads = []
        for upload in uploads:
            ident = upload['artifact_id']
            record = next((a for a in arts if a['id'] == ident), None)
            pdf = config.DATA / 'documents' / record['pdf'] if record else None
            if not record or not pdf.is_file() or not (config.DATA / 'images' / f'{ident}.webp').is_file() or not (config.DATA / 'qrs' / f'{ident}.png').is_file() or not (config.DATA / 'vectors' / f'{ident}.faiss').is_file() or not (config.DATA / 'vectors' / f'{ident}.bm25.json').is_file():
                missing_uploads.append(ident)
        registered = {a['id'] for a in arts}
        audited = {u['artifact_id'] for u in uploads}
        orphans = [a['id'] for a in arts if a.get('source')=='uploaded' and a['id'] not in audited]
        for folder, pattern in [('images','UPL-*.webp'),('qrs','UPL-*.png'),('vectors','UPL-*.faiss'),('vectors','UPL-*.bm25.json')]:
            orphans.extend(p.name for p in (config.DATA/folder).glob(pattern) if p.name.split('.')[0] not in registered)
        known_pdfs = {a['pdf'] for a in arts}
        orphans.extend(p.name for p in (config.DATA/'documents').glob('UPL-*.pdf') if p.name not in known_pdfs)
        results.append(check('uploaded_artifacts', 'PASS' if not missing_uploads else 'FAIL',
                             f'{len(uploads)} uploads; {len(missing_uploads)} incomplete',
                             'Inspect data/uploads and restore from backup' if missing_uploads else ''))
        results.append(check('upload_orphans', 'FAIL' if orphans else 'PASS', f'{len(orphans)} orphan upload records or files', 'Restore a consistent backup' if orphans else ''))

        # Vector store alignment
        manifest_path = config.DATA / 'vectors' / 'manifest.json'
        if not manifest_path.is_file():
            results.append(check('vector_store', 'FAIL', 'data/vectors/manifest.json missing', 'python -m ingest'))
        else:
            import faiss
            manifest = json.loads(manifest_path.read_text(encoding='utf8'))
            vec_total = 0
            sqlite_total = sum(chunk_counts.values()) + len(arts)
            stale = []
            for a in arts:
                ident = a['id']
                m = manifest.get(ident)
                fp = config.DATA / 'vectors' / f'{ident}.faiss'
                if not m or not fp.is_file() or m.get('hash') != a['hash'] or m.get('details_hash') != hashlib.sha256(a['details'].encode()).hexdigest():
                    stale.append(ident)
                    continue
                idx = faiss.read_index(str(fp))
                vec_total += idx.ntotal
                if idx.ntotal != chunk_counts.get(ident, 0) + 1:
                    stale.append(ident)
            results.append(
                check('vector_store', 'PASS', f'{len(manifest)}/{len(arts)} indexes, {vec_total} vectors == {sqlite_total} chunks+details')
                if not stale and vec_total == sqlite_total
                else check('vector_store', 'FAIL', f'stale={len(stale)}, vectors={vec_total}, expected={sqlite_total}', 'python -m ingest')
            )
    except Exception as exc:
        results.append(check('sqlite_db', 'FAIL', f'Database check failed: {type(exc).__name__}', 'python -m ingest'))

    # 3. Services: Ollama + model, Whisper, backend /api/health
    try:
        r = httpx.get('http://127.0.0.1:11434/api/tags', timeout=3)
        r.raise_for_status()
        models = [m.get('name') for m in r.json().get('models', [])]
        if config.LLM_MODEL in models:
            results.append(check('ollama', 'PASS', f'Ollama running with {config.LLM_MODEL}'))
        else:
            results.append(check('ollama', 'FAIL', f'Model {config.LLM_MODEL} not in Ollama', f'ollama create {config.LLM_MODEL} -f data/Modelfile'))
    except Exception:
        results.append(check('ollama', 'FAIL', 'Ollama not reachable at 127.0.0.1:11434', 'ollama serve'))

    results.append(
        check('whisper_stt', 'PASS', f'STT backend={config.STT_BACKEND}, model={config.STT_MODEL} available')
        if stt.available() else check('whisper_stt', 'WARN', f'Local Whisper model ({config.STT_MODEL}) not ready', 'python -c "from huggingface_hub import snapshot_download; snapshot_download(\'Systran/faster-whisper-tiny.en\')"')
    )

    try:
        backend_port = int(os.getenv('DOCTOR_BACKEND_PORT', '8000'))
        hr = httpx.get(f'http://127.0.0.1:{backend_port}/api/health', timeout=2)
        h = hr.json()
        if h.get('status') == 'ok' and h.get('llm_state') == 'warm' and h.get('artifacts') == expected_artifacts:
            results.append(check('backend_health', 'PASS', f"/api/health ok (warm, artifacts={h.get('artifacts')})"))
        else:
            results.append(check('backend_health', 'WARN', f"/api/health status={h.get('status')}, llm_state={h.get('llm_state')}, artifacts={h.get('artifacts')}, expected={expected_artifacts}", r'.\scripts\stop.ps1; .\scripts\dev.ps1'))
    except Exception:
        results.append(check('backend_health', 'WARN', 'Backend not currently running on 127.0.0.1:8000', r'.\scripts\dev.ps1'))

    # 4. Recent log errors
    err_hits = []
    for folder in (ROOT / 'logs', config.DATA):
        if not folder.is_dir():
            continue
        for lf in folder.glob('*.log'):
            lines = lf.read_text(encoding='utf8', errors='ignore').splitlines()[-80:]
            for ln in lines:
                if re.search(r'\b(?:Traceback|CRITICAL|ERROR)\b', ln) and 'Groundedness warning' not in ln:
                    err_hits.append(f'{lf.name}: {ln[:100]}')
    if err_hits:
        results.append(check('recent_logs', 'WARN', f'{len(err_hits)} error line(s) in recent logs (latest: {err_hits[-1]})', 'Inspect logs/*.log and data/*-error.log'))
    else:
        results.append(check('recent_logs', 'PASS', 'No recent critical errors in logs/'))

    # 5. LAN HTTPS cert, QR base URL, and LAN /api/health checks
    lan_ip = os.getenv('DOCTOR_LAN_IP', '').strip()
    front_port = int(os.getenv('DOCTOR_FRONTEND_PORT', '5173'))
    miss_status = 'FAIL' if config.LAN_MODE else 'WARN'
    cert_path = ROOT / 'certs' / 'lan-cert.pem'
    key_path = ROOT / 'certs' / 'lan-key.pem'
    if cert_path.is_file() and key_path.is_file():
        cert_info = inspect_cert(cert_path, expected_ip=lan_ip or None)
        if cert_info['valid']:
            results.append(check('lan_cert', 'PASS', f"certs/lan-cert.pem valid for {lan_ip or 'localhost'} (expires {cert_info.get('not_after')})"))
        else:
            results.append(check('lan_cert', miss_status, f"certs/lan-cert.pem invalid ({cert_info['reason']}; SAN IPs={cert_info['san_ips']})", r'.\scripts\serve_lan.ps1'))
    else:
        results.append(check('lan_cert', miss_status, 'certs/lan-cert.pem or certs/lan-key.pem missing', r'.\scripts\serve_lan.ps1'))

    if lan_ip:
        expected_base = f'https://{lan_ip}:{front_port}'
        cfg_base = config.UPLOAD_QR_BASE_URL.rstrip('/')
        sample_qr = config.DATA / 'qrs' / 'CMA-101358.png'
        decoded_sample = decode_image(sample_qr.read_bytes()) if sample_qr.is_file() else ''
        qr_matches = cfg_base == expected_base and (decoded_sample or '').startswith(expected_base + '/artifact/')
        if qr_matches:
            results.append(check('lan_qr_base_url', 'PASS', f'QR base URL and PNGs match {expected_base}'))
        else:
            results.append(check('lan_qr_base_url', miss_status, f'UPLOAD_QR_BASE_URL={cfg_base}, sample_qr={decoded_sample} (expected {expected_base})', r'.\scripts\serve_lan.ps1'))

        try:
            lr = httpx.get(f'{expected_base}/api/health', timeout=3, verify=False)
            lh = lr.json()
            if lr.status_code == 200 and lh.get('artifacts') == expected_artifacts:
                results.append(check('lan_health', 'PASS', f'{expected_base}/api/health reachable (status={lh.get("status")}, artifacts={lh.get("artifacts")})'))
            else:
                results.append(check('lan_health', miss_status, f'{expected_base}/api/health returned HTTP {lr.status_code}', r'.\scripts\serve_lan.ps1'))
        except Exception:
            results.append(check('lan_health', miss_status, f'{expected_base}/api/health not reachable', r'.\scripts\serve_lan.ps1'))

    return results


if __name__ == '__main__':
    print(json.dumps(run_checks(), indent=2))
