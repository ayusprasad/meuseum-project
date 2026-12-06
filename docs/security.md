# Security & Dependency Hygiene

This document summarizes the measured security controls, dependency audits, and known exposure limits for Museum Artifact Guide running on localhost (or controlled exhibition LAN).

## 1. Dependency Audits & Lockfiles

- **Python**: `requirements.lock` captures all 58 pinned packages from Python `3.12.16`. `pip check` reported **0 broken requirements**. `pip-audit` is not installed in this environment (noted as unverified offline).
- **Frontend (`frontend/pnpm-lock.yaml`)**: `pnpm audit` reported **13 advisories** (`2 high`, `10 moderate`, `1 low`):
  - `vite <=6.4.3` (high — `launch-editor` Windows `fs.existsSync()` bypass): **development server only**; Vite binds `127.0.0.1` by default and is not present in the static `frontend/dist/` production bundle.
  - `react-router >=6.0.0 <7.18.3` (high — ReDoS on complex trailing-slash route patterns): our router uses two trivial routes (`/` and `/artifact/:id`) plus `*`, and major upgrade to v7 is deferred until regression validation.

## 2. Secrets & Configuration Hygiene

- `.env` is excluded via `.gitignore` and confirmed **untracked** in git.
- Scanning all 426 tracked files, `frontend/dist/`, `logs/`, and full `git log -p --all` history for API key patterns (`tvly-`, `sk-`, `AIza`, `ghp_`, PEM keys) returned **0 matches**.
- Runtime logs and HTTP JSON error responses sanitize exceptions and omit API keys or visitor audio/transcripts.
- Production/local default keeps `DEBUG=false` and `DEBUG_TRACE=false` (so `/api/trace` returns `404` and trace payloads are omitted from SSE).

## 3. Network, SSRF & HTTP Headers

- **CORS**: `CORSMiddleware` restricts origins to `CORS_ORIGINS` (`http://localhost:5173,http://127.0.0.1:5173` by default), methods `GET, POST`.
- **Response headers** (in `backend/app/main.py`):
  - `Content-Security-Policy`: `default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; connect-src 'self'; script-src 'self'; object-src 'none'; base-uri 'self'`
  - `X-Content-Type-Options: nosniff`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `X-Request-ID` propagated on HTTP and SSE responses for troubleshooting without leaking stack traces.
- **Web Fallback SSRF Protection** (`backend/app/rag/web_fallback.py`):
  - `PublicBackend` resolves DNS and verifies **every** resolved IP satisfies `ipaddress.is_global` before connecting (`connect_tcp` connects directly to the validated IP to prevent DNS rebinding).
  - HTTP redirects disabled (`follow_redirects=False`) with manual re-validation across at most 3 hops; compressed responses rejected unless `identity`; response size capped at `WEB_MAX_BYTES` (`1 MB`) and per-fetch timeout `WEB_FETCH_TIMEOUT_S` (`3 s`).
  - Domain allowlist/blocklist (`WEB_ALLOW_DOMAINS` / `WEB_BLOCK_DOMAINS`) and daily quota persisted in `data/web_quota.json` (`WEB_DAILY_QUOTA=80`).

## 4. Input Validation, XSS, Media & Voice Safety

- **Frontend XSS defense**: Assistant messages and source citations render via `<SafeText/>` (`frontend/src/safeText.tsx`), which uses plain React text nodes and only creates `<a rel="noopener noreferrer" target="_blank">` for `http:`/`https:` URLs (`javascript:`, `data:`, and `<script>` remain harmless literal strings). Verified with Playwright injection tests.
- **Media & QR upload**: `/media/*` resolves canonical paths under `data/images` and `data/qrs` and rejects path traversal (`404`/`400`); QR decoder and client upload guard reject SVGs, PDFs, animated multi-frame images, decompression bombs (`Image.MAX_IMAGE_PIXELS` / Pillow checks), and uploads `> 8 MB`.
- **Rate limits & Concurrency**: Per-client IP sliding window (`120/min` general, `30/min` on `/api/stt`), plus bounded LLM FIFO gate (`MAX_CONCURRENT_LLM=2`, `MAX_LLM_QUEUE=8`).
- **Voice**: `/api/stt` accepts max `2 MB` / `15 s` audio and deletes temporary audio buffers immediately without writing audio to disk or logs.

## 5. Data Backup & Restore

- `scripts/backup.ps1` uses SQLite's online backup API for `data/museum.db` alongside `data/vectors/`, `data/images/`, `data/qrs/`, `data/qr_overrides.json`, `data/scorer_calibration.json`, and `data/web_quota.json` (plus optional `-IncludeModels`) into `backups/museum-data-<timestamp>.zip` (never copying `.env`).
- `scripts/restore.ps1` stops if the app is running, validates archive contents (`museum.db` and `vectors/`), preserves runtime caches/models, stages restoration with automatic rollback on failure, and executes `scripts/doctor.ps1` to verify integrity.
