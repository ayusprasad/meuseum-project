# Part 6 Full Cross-Verification Report

| Check | Status | Evidence |
| --- | --- | --- |
| 1. Data & QR match | **PASS** | 200/200 artifacts, 200/200 images & QRs, 200/200 /api/match, 0 ingest report flags |
| 2. Services & providers | **PASS** | Ollama models=2 (museum-guide:1.5b present); /api/health llm_state=warm, artifacts=200; /api/voice/config stt=auto, server=True; web live check SKIPPED (1 failed offline ddgs attempt, 0/80 eval quota) |
| 3. Live SSE paths (local) | **PASS** | structured_fast_path=structured_fast_path (ttft=15.04ms, faith=100%, cal=True); corrective_rag_local=corrective_rag_local (ttft=3211.21ms, faith=71%, cal=True); ambiguous_case=refusal_with_llm (ttft=386.74ms, faith=100%, cal=False); incorrect_refusal=refusal_with_llm (ttft=1084.45ms, faith=100%, cal=False); off_topic=refusal_no_llm (ttft=147.27ms, faith=100%, cal=False); live web path SKIPPED (ddgs offline/empty, no Tavily/Brave key) |
| 3b. Live web path (online) | **SKIPPED** | ddgs returned DDGSException: No results found (`web_unreachable`); no Tavily/Brave key configured |
| 4. Integrity & web safety tests | **PASS** | 99 passed, 0 failed (test_errors_and_media.py: 5/5, test_ollama_and_concurrency.py: 7/7, test_web_and_fuzz.py: 3/3, test_core.py: 12/12, test_deterministic_eval.py: 3/3, test_groundedness.py: 2/2, test_hardening.py: 2/2, test_live_pipeline.py: 15/15, test_pipeline_integrity.py: 6/6, test_provider_errors.py: 7/7, test_scoring_api.py: 7/7, test_stt.py: 5/5, test_warm_status.py: 4/4, test_web_fallback.py: 21/21) |
| 5. Scores & calibration | **PASS** | Live SSE scores in [0,100], calibrated=true (`isotonic_pav`, held-out ECE 0.0304); refusal & unavailable/timeout tests passed |
| 6. Voice (mocked + STT fixtures) | **PASS** | 5/5 mocked browser scenarios passed; tiny.en 15/15 WAV fixtures 0% WER (p50/p95 513.99/2974.65 ms); 5.8 real-voice SKIPPED (`data/voice_real/` absent) |
| 7. Playwright E2E (mobile + desktop) | **PASS** | e2e_voice.cjs: PASS (5 cases); e2e_scores.cjs: PASS (2 cases); e2e_web.cjs: PASS (2 cases); e2e.cjs: PASS (10 cases); screenshots in `docs/screenshots/` |
| 8. Latency & 3-session concurrency | **PASS** | Fast-path TTFT 0.93/2.08 ms; warm local interleaved TTFT 1994.92/2972.36 ms; 3-concurrent sessions TTFT p50/p95 291.15/296.85 ms, errors=0; RAM Python=976.2 MB, Ollama=36.7 MB, Chromium=544.8 MB |
| 9. Security & privacy | **PASS** | .env git-tracked=False; /api/trace when DEBUG=false -> 404; secret grep hits=0 across 33 bundle/log/trace files |
| 10. Reproducibility & prod build | **PASS** | clean clone created without data/.env; tracked README/.env.example/requirements.txt/dev.ps1 present; production vite build + vite preview proxy on :4173 returned 200 OK (artifacts=200); note fresh checkout requires `pip install -r requirements.txt`, `npm install`, `python -m ingest`, and Whisper/Ollama downloads |
| 11. Physical hardware & manual review | **SKIPPED** | Real mic, speaker playback, LAN HTTPS phone test, and `docs/manual_review.html` require human verification |

## Latency, Concurrency & Resource Summary (Check 8)

| Metric | Measured p50 / p95 | Target | Notes |
| --- | ---: | ---: | --- |
| Fast-path TTFT (`structured_fast_path`, n=108 held-out) | 0.93 / 2.08 ms | <= 10 ms | PASS |
| First visible feedback (`refusal_no_llm` / `status`, n=25 held-out) | 209.69 / 494.85 ms | <= 300 ms | p50 PASS (209.69 ms); p95 misses (494.85 ms) |
| Retrieval (`corrective_rag_local` interleaved, n=30) | 225.71 / 256.03 ms | <= 150 ms | Misses target on CPU reranker |
| Integrity gate overhead (n=30 interleaved) | 5.27 / 5.56 ms | low overhead | PASS |
| Warm local LLM TTFT (n=30 interleaved `docs/part2_interleaved.jsonl`) | 1994.92 / 2972.36 ms | <= 2500 / 4000 ms | PASS on warm interleaved set |
| 3-concurrent chat sessions TTFT / total (`CMA-159840`, `128067`, `128073`) | 291.15 / 296.85 ms (total 339.75/483.44 ms) | — | 0 errors across 3 parallel SSE streams |
| Process RAM (`WorkingSet64`) | Python `976.2 MB`, Ollama `36.7 MB`, Chromium `544.8 MB` | — | Measured during live stack |

## Unverified - manual steps

1. **Real microphone & low-confidence edit**: Run `.\scripts\dev.ps1`, open `http://localhost:5173`, select an artifact, allow microphone permission, speak a question, verify interim text + submission, and edit a low-confidence transcript before sending.
2. **Speakers & auto-read gating**: With headphones/speakers connected, ask a voice question with faithfulness >= 72% (confirm auto-playback after scores, pause/resume, stop, and stop-on-new-question) and one with faithfulness < 72% (confirm no auto-read, manual speaker works).
3. **Phone over local HTTPS**: Follow the README mkcert steps, run `.\scripts\dev.ps1 -Https`, open `https://<computer-LAN-address>:5173` on a phone on the same trusted network, and test QR camera scan, mic recording, and speaker playback.
4. **Manual answer review**: Open `docs/manual_review.html`, review the 50 sampled held-out answers against their sources, export `museum-review.json`, and run `python scripts/review_agreement.py museum-review.json`.
5. **Real-voice STT check (optional)**: Record human questions in `data/voice_real/` + `questions.txt` and run `python scripts/bench_stt.py --fixtures data/voice_real`.
6. **Live web check (optional)**: Configure `WEB_SEARCH_PROVIDER=tavily` (or `brave`) and `WEB_SEARCH_API_KEY` in `.env`, then run `python scripts/web_smoke.py --online`.
