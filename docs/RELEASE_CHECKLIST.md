# Release Checklist (`v1.0-local`)

Status across all hardening and verification gates on Windows 11 (`CPU-only Ollama museum-guide:1.5b`, `Balanced` power plan, AC connected).

| Item | Status | Measured Evidence |
| --- | --- | --- |
| Baseline & after 60-question regression | **PASS** | Baseline [regression_60_baseline.json](regression_60_baseline.json) vs after [regression_60_after.json](regression_60_after.json): integrity **60/60**, leakage **0/7**, canary **13/13**, correct-refusal **19/19 (100.0%)**, off-topic **0 LLM / 0 web**, false refusal **36.6%** unchanged (`answerable`: 17/41 vs 18/41) |
| Startup, doctor & production server | **PASS** | `scripts/dev.ps1` (**18.13 s** cold / **12.06 s** warm), `scripts/doctor.ps1` (**0 FAIL, 2 WARN**; 200/200 artifacts, QRs, media, 889 vectors), `scripts/start_prod.ps1` (SPA 200 `no-cache`, gzip + `immutable` `/assets/*`), `scripts/stop.ps1` |
| Backend resilience & fuzz tests | **PASS** | `pytest tests -q`: **99 passed** (`ENABLE_LOCAL_MODELS=false`, `30.57 s`), including `tests/resilience/` (global JSON errors + `X-Request-ID`, `504` timeouts, SQLite WAL retry, SVG/bomb rejection, 404 model reload, disconnect slot release, bounded FIFO LLM queue, persistent web quota + circuit breaker, and **4,000** seeded endpoint fuzz cases) |
| Frontend resilience, XSS & accessibility | **PASS** | `tsc -b && vite build` (`ArtifactPage` `8.82 kB` gzip + `jsQR` `47.43 kB` gzip lazy chunks); `e2e_phase4.cjs` on Chrome + Edge (`ErrorBoundary`, `/not-found`, hard refresh, offline/recovery banner, SSE retry w/o duplicate bubbles, Stop button, `<script>`/`javascript:` XSS blocked, SVG/PDF upload rejection, `MediaStream` cleanup); `axe-core` WCAG 2.1 AA across 12 views/5 viewports (`360x640` to `1920x1080`, light + dark): **0 critical/serious, 0 other violations**, 0 console errors/warnings; screenshots in [docs/screenshots/final/](screenshots/final/) |
| Security, secrets & dependency audits | **PASS (with notes)** | `requirements.lock` (58 pinned pkgs, `pip check`: **0 broken**); secrets scan across 426 tracked files + `dist/` + `logs/` + full `git log -p`: **0 hits**, `.env` untracked; CSP/CORS/`nosniff`/SSRF/`DEBUG=false` verified; `pnpm audit`: **13 advisories** (`2 high`: dev-only `vite`, trailing-slash `react-router` ReDoS documented in [docs/security.md](security.md)); `pip-audit` unavailable offline (**SKIPPED**) |
| Clean-clone & backup/restore | **PASS** | Clean clone (`2.07 s` clone, `6.04 s` offline pnpm install + build, `46.41 s` 200-PDF ingest w/o local models, `34.64 s` `99` pytests); `scripts/backup.ps1` (`19.57 MB` zip) -> `scripts/restore.ps1` -> `scripts/doctor.ps1` (**0 FAIL**) |
| 30-min 5-visitor soak + 4 chaos events | **PASS (with note)** | [docs/soak_report.json](soak_report.json): **1,461/1,472 OK** over `1800 s` (`10` expected `ConnectError` during `kill_backend`, `1` transient `3.64 ms` keep-alive `ReadError`), `kill_ollama` & `web_unreachable` survived with 0 crashes, `kill_backend` recovered in **12.83 s**, **420/420** cache evictions (`525+` LRU keys), SQLite `integrity_check = ok`, bounded backend RSS (`819 -> 1049 MB` pre-kill; `879 -> 1032 MB` post-restart) |
| Idle latency benchmark | **PASS** | [docs/latency_after.json](latency_after.json): `GET /api/artifacts` **2.08/2.99 ms**, `POST /api/match` **2.11/2.74 ms**, off-topic **114.2/150.09 ms**, warm `corrective_rag_local` TTFT **1933.87/2407.76 ms** (`total 7268.97/7769.82 ms`), cache hit **243.69/275.05 ms**, Whisper `tiny.en` STT warm **323.44/332.79 ms** |
| End-to-end verification (`verify_all` + 3x E2E) | **PASS** | `scripts/verify_all.ps1`: **10/10 automated PASS** (2 external/manual SKIPPED); **3/3 consecutive clean runs** of all 5 Playwright suites (`e2e_voice`, `e2e_scores`, `e2e_web`, `e2e`, `e2e_phase4`) — **0 flaky failures** |
| Online live web fallback (`ddgs` / Tavily) | **SKIPPED** | `ddgs` returned `DDGSException: No results found` / `web_unreachable` on this host; no Tavily/Brave key configured |
| Firefox / WebKit & Lighthouse CLI | **SKIPPED** | Playwright Firefox/WebKit binaries and `lighthouse` CLI are not installed on this machine (Chromium + Microsoft Edge passed all Phase 4 checks) |

---

## Unverified - manual steps

The following require physical hardware, host environment actions, or human judgment:

1. **Physical microphone & speakers**: Real acoustic capture via Web Speech API and `/api/stt` (`tiny.en`), plus audible `speechSynthesis` readback across voices.
2. **LAN phone camera scan (`-Https`)**: Issuing a local mkcert cert, installing its root CA on a physical phone, running `.\scripts\dev.ps1 -Https`, and scanning printed cards from [docs/demo_qr_sheet.html](demo_qr_sheet.html).
3. **Human editorial & ingestion spot-check**: Reviewing extracted fields, summaries, and OCR boundaries in `data/ingest_report.html` and `docs/manual_review.html`.
4. **Live internet fallback**: Adding a `WEB_SEARCH_API_KEY` (`tavily` or `brave`) in `.env` on an open network and running `python scripts/web_smoke.py --online`.
5. **Host optional settings**: Setting PowerShell `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` so `scripts\dev.ps1` runs without `-ExecutionPolicy Bypass`, and plugging in AC with High performance power plan (`powercfg /setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a3c635c`) for peak CPU LLM throughput.
