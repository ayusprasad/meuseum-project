# Performance and reliability investigation

## Plan and initial diagnosis (2026-12-10)

The reported failure says the browser reached a page, but its artifact request failed. The current frontend has a concrete reliability flaw: `ArtifactPage.tsx` turns one aborted or rejected artifact fetch into `backendOk=false`, and prints the browser's raw `Error.message`; the app banner then says the guide server is unreachable until a single successful 5-second health poll. A single slow artifact request or a route-specific failure can therefore look like a dead server and expose “Failed to fetch”. Health polling has no exponential backoff or consecutive-failure threshold.

The symptom was reproduced in headless Chrome against the live `5174/8001` app by aborting only `GET /api/artifacts/WAM-34052`. At 2,432 ms the browser recorded `net::ERR_FAILED` for that request; the artifact page showed “Failed to fetch” and the global “Guide server is temporarily unreachable” banner. At 2,462 ms, an independent `/api/health` request returned HTTP 200 in 21.6 ms. The banner subsequently cleared while the artifact error stayed visible. This proves the banner was a false positive: the backend was healthy and the artifact request alone failed. No API mutation or database write was made by this browser reproduction.

Port mismatch is also confirmed in the current checkout state. The launcher accepts the requested `5174/8001` ports, but `logs/pids.json` records an older `5173/8000` run. At investigation time neither port pair had a listener; health on `8000` and `8001` returned connection refused. The logs show earlier Uvicorn startup and successful LAN requests, with no traceback or shutdown line, but the stored PIDs do not match Uvicorn's logged PID. This proves the saved process state was stale; it does not establish why that earlier process exited.

The initial diagnostic ranking, before optimization:

1. **False server-down classification / stale port selection (high confidence, directly observed).** One artifact fetch failure changes global connectivity state; the launcher supports multiple port pairs and stale pids show a prior pair.
2. **Synchronous model startup (high confidence, profiled).** PyTorch import and local model initialization dominate the 35.6-second cold start. The profiler attributes 32.8 cumulative seconds to PyTorch's `foreach` overload resolver, 7.3 seconds to Python module code loading, and 5.0 seconds to local model initialization (including the reranker warm-up). These are overlapping cumulative times, not additive.
3. **CPU-bound local generation (high impact, sampled).** On this local CPU-class machine, three sampled local RAG requests had TTFT from 0.55 seconds (one cache hit) to 17.6 seconds; the corresponding totals ranged from 0.58 to 17.7 seconds. Three samples are directional only.
4. **Event-loop work on health and artifact endpoints (not a current bottleneck in sampled load).** `health()` awaits catalog sync and artifact/list routes use SQLite, but 100-run p95s are 20, 10, and 28 ms respectively. No event-loop rewrite was justified by this profile.
5. **Frontend payload (measured; route splitting already present).** The entry chunk is about 189 KB raw / 62 KB gzip; QR decoding is a separate 131 KB raw / 47 KB gzip chunk. No new dependency or broad route rewrite was justified by the bundle measurement.

## Baseline capture status

No performance optimization was applied before this baseline investigation. The documented app start command first failed in this restricted PowerShell context because `Get-ExecutionPolicy -Scope CurrentUser` raised “Requested registry access is not allowed” before startup. The launcher now catches that registry-read failure and continues with the process execution policy. Its next start attempt found Ollama unavailable; after Ollama became reachable, the foreground launcher started successfully. One timed warm local launch reached health and frontend readiness in 34.5 seconds. A later foreground launch printed readiness after about 20 seconds (10-second command wait chunks), so 34.5 seconds is the only precise start sample so far and is not a p95. The earlier log's Vite startup line reports 257 ms, but it is historical and is not treated as the requested cold-start sample.

The browser trace and 100-run endpoint baselines were captured. Benchmark runs use an isolated SQLite copy and MySQL-disabled configuration; the live browser reproduction only made GET requests. No benchmark wrote to the live SQLite or MySQL database.

| Metric | Baseline result | n / condition |
| --- | ---: | --- |
| Cold launch to backend health | 35,579 ms | first successful local health response; includes process launch |
| `/api/health` p50 / p95 | 11.19 / 20.27 ms | 100 runs |
| `/api/match` p50 / p95 | 15.92 / 26.96 ms | 100 runs |
| `/api/artifacts/{id}` p50 / p95 | 6.13 / 10.06 ms | 100 warm runs |
| Collection/list p50 / p95 | 18.14 / 27.81 ms | 100 warm runs |
| `/api/artifacts/{id}/warm` p50 / p95 | 6.89 / 16.96 ms | 100 runs; one max outlier at 423 ms |
| Structured fast path: first event / TTFT / total p50 | 7.26 / 7.42 / 21.32 ms | 3 requests; no LLM generation |
| No-LLM refusal: first event / TTFT / total p50 | 289.77 / 290.21 / 317.99 ms | 3 requests; local offline run |
| Local RAG: first event / TTFT / total p50 | 437.52 / 553.27 / 579.50 ms | 3 requests; included one cache hit |
| Local RAG: first event / TTFT / total p95 | 541.31 / 15,936.68 / 15,967.17 ms | 3 requests; one cache hit, two generated responses |
| Frontend entry chunk | 188.70 KB / 61.24 KB gzip | baseline production build; QR decoder lazy chunk 130.63 KB / 47.43 KB gzip |
| PDF intake, dashboard/live feed, Lighthouse mobile, five-client soak, memory/CPU | not captured | no results claimed |

The baseline chat probe used three requests per fixture, not the requested 100. The available `refusal_with_llm` trace fixture produced `corrective_rag_local`; it is excluded from refusal timing. The chat sample is directional, not a stable percentile.

## Before/after changes

| Group | Measurement that justified it | Change | Before | After |
| --- | --- | --- | --- | --- |
| Connection reporting | One artifact GET failed while `/api/health` returned 200 in 21.6 ms | Artifact errors stay local; raw network errors are hidden; only consecutive failed health probes show server-unreachable; health checks back off and recover | One failed artifact request showed global down banner and “Failed to fetch” | Both browser checks passed: isolated artifact failure did not show a down banner or raw fetch text; 3 failed health checks did show it, and the UI recovered without reload |
| Startup | 35,579 ms to first health; model initialization and PyTorch imports dominate cProfile | Local models/indexes and Ollama warm-up begin in background after health-ready state; expose readiness stages and return an SSE warming message for premature chat requests | First health waited for models and Ollama warm-up: 35,579 ms | First health 2,590 ms; models fully ready 15,194 ms, isolated benchmark |
| Launcher | Launcher previously waited for LLM warm-up | Wait for database/record readiness and print current stages and elapsed startup timings | Long model load on launch critical path | Launcher returns with database and records ready while models warm; model readiness is reported separately |
| Frontend entry payload | Entry chunk 188.70 KB raw / 61.24 KB gzip | Lazy-load scan and login routes, preserving QR decoder's existing lazy load | 188.70 KB / 61.24 KB | 172.59 KB / 56.53 KB; 16.11 KB raw (8.5%) and 4.71 KB gzip (7.7%) smaller |

### Post-change isolated measurements

The same isolated benchmark was rerun after the startup and request-state changes. API p95 samples used 100 requests each, except the short startup-readiness probe (8) and chat probes (3 per fixture). All measurements used a temporary SQLite copy, disabled MySQL, and local Ollama. No RAG retrieval, thresholds, scoring, or answer-generation content was changed.

| Metric | Baseline | After | Notes |
| --- | ---: | ---: | --- |
| First health after launch | 35,579 ms | 2,590 ms | First successful `/api/health` response |
| Models/indexes/Ollama ready | Not measured in the baseline run | 15,194 ms | After run's health initially reported `warming`; database/records were ready in 349 ms |
| `/api/health` p95 | 20.27 ms | 8.74 ms | n=100 each |
| `/api/match` p95 | 26.96 ms | 8.11 ms | n=100 each |
| `/api/artifacts/{id}` p95 | 10.06 ms | 5.31 ms | n=100 warm requests |
| Collection/list p95 | 27.81 ms | 6.93 ms | n=100 warm requests |
| `/api/artifacts/{id}/warm` p95 | 16.96 ms | 13.86 ms | n=100; after run had one 264 ms max outlier |
| Structured fast path TTFT p50 | 7.42 ms | 9.09 ms | n=3; both runs avoid LLM generation, so small-sample variation dominates |
| No-LLM refusal TTFT p50 | 290.21 ms | 186.67 ms | n=3 |
| Corrective local chat TTFT p95 | 15,937 ms | 7,295 ms | n=3 including one cache hit and two generated answers in each run; directional only |

The startup change meets the target of a fast health response: health p95 is below 50 ms, and the first health response no longer waits for model loading. The eight warm-up health samples had p50 10.49 ms and p95 191.70 ms; this is a small sample and indicates occasional startup contention, though it returned no failures. Structured chat remained in the same tens-of-milliseconds range. CPU-bound generation remains the main user-visible latency: two generated local answers in the after sample had TTFT around 7–8 seconds on this CPU-class PC. The three-request chat samples are not reliable percentile estimates.

## Reproduction and benchmark commands

From the project root in PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev.ps1 -NonInteractive -Port 5174 -BackendPort 8001
```

The launcher returns after database and record readiness while local models warm in the background. Check `Invoke-RestMethod http://127.0.0.1:8001/api/health`; its `readiness` object reports database, records, indexes, models, Ollama and MySQL stages. `/api/health/deep` is available to a manager or local client and reports SQLite, MySQL, Ollama and loaded-index checks with timings.

Run the isolated suite with `\.venv\Scripts\python.exe scripts\test_isolated.py tests -q`. It copies the collection database under ignored `logs/`, disables MySQL and optional real models by default, uses a short pytest temp path, and removes the copy after the run. The readiness test mocks model initialization. Run the browser check with `node scripts/e2e_connection_state.cjs http://localhost:5174`; it aborts an artifact GET and simulates repeated failed health checks followed by automatic recovery. Neither writes application data.

Run `\.venv\Scripts\python.exe scripts\bench_performance.py --runs 100 --chat-runs 3 --output docs\performance_after.json` for an isolated SQLite snapshot with MySQL disabled. It measures startup to health/model readiness, health latency while models warm, endpoint p50/p95s and three requests per available chat trace fixture. The browser reproduction confirmed a false down banner, not a backend crash. A saved PID record referenced 5173/8000 while the requested launch was 5174/8001; it was stale, and the earlier process exit reason is unknown.

## Measurement limits

The 192-question held-out evaluation and 36-case adversarial set were not rerun because retrieval, CRAG, generation and scoring were not changed. The full project test suite passed (217 passed, 1 skipped); the offline-call guard is included. `npm run build` passed. The browser connectivity regression checks passed as described above. At the final live check, the frontend returned HTTP 200, backend health was `ok`, and SQLite/Ollama/indexes were healthy; the deep probe reported MySQL enabled but disconnected. This did not stop startup or the isolated chat benchmark, but live MySQL logging/replay was not verified. PDF intake timings, dashboard/live-feed latency, five-client chat/upload soak, Lighthouse mobile scores, RSS/CPU under concurrent load and phone-over-LAN HTTPS verification remain unmeasured. The existing long soak script writes visitor and chat events to its configured live service, so it was not run against the live database. No results are claimed for these items.
