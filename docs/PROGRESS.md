# Progress

## Staff roles, live dashboard and reports — local verification (2026-12-08)

- Added guest AUDIENCE, signed-in CURATOR and MANAGER roles with server-side deny-by-default access checks, Argon2id passwords, HttpOnly/SameSite session cookies, CSRF, lockout, first-manager localhost setup and a role-aware mobile UI. Signed-in users can still scan/chat; the offline roaming RAG answer path and its thresholds were not changed.
- MySQL migrations v4–v6 add users, sessions, audit, actor attribution, scan events, reports, settings, curator tasks, an SMTP outbox and dashboard views. Scans and reports use the bounded writer and JSONL replay. Manager summaries, live SSE scan feed, CSV, review/task actions and approved-template Ask queries are implemented. The Ask query uses a separate SELECT-only MySQL account, which requires one-time local setup before live use.
- A 3-minute five-client carry-over run made 225 requests with zero errors (p50/p95 25.55/45.77 ms); three simultaneous exact-duplicate uploads returned 200. A mid-persist process kill left SQLite integrity OK and no half-written row; startup recovery removed one orphan PDF; a simulated MySQL outage replayed its buffer. The final browser run covered manager login, curator PDF, guest scan/chat/report and manager feed/inbox/upload views; the scan arrived in 488 ms. Disposable PDF/report fixtures were cleaned. See `docs/access_roles.md` and the JSON evidence there.
- The rerun on the same 192 held-out IDs stayed 132/168 answerable, 156/192 decisions, 24/24 correct refusals, 0/12 wrong-attribution leakage and 24/24 canary resistance; the 36-case adversarial subset stayed 24/36. Paired structured-chat timing (100 each, cache off) was 21.969/29.767 ms p50/p95 without guest role policy and 21.118/29.425 ms with it. This does not measure generated-answer TTFT. TypeScript/Vite build (`1.29s`) and full pytest suite (**215 passed, 1 optional-dependency warning**, 0 failed) passed after all final code/UI edits.
- Added `scripts/mysql_readonly_setup.ps1` + `scripts/mysql_readonly_setup.py` (idempotent, hidden root prompt, random password written only to ignored `.env`, verifies view-only `SELECT` and base-table/write denial), hardened `Ask the dashboard` SQL validation/intents/audit logging, completed dashboard metrics (`thumbs_ratio`, `roamed_rate`, `cache_hit_rate`, `hallucination_flags`), `recent_logins` audit view, inline password reset & document actions, full 41-route authorization matrix + privacy tests, and fixed mobile topbar/form CSS overflow.
- Fresh crash-recovery run (`scripts/verify_access_crash.py`): `sqlite_integrity=ok`, `artifact_count_unchanged=true`, `half_written_artifact_rows=0`, orphan PDF removed on startup reconciliation (`1 -> 0`), and MySQL JSONL buffer replayed. Fresh Playwright E2E (`scripts/verify_access_browser.py`) passed (`feed=232ms`, `new_artifact=true`, zero mobile overflow, cleaned up disposable fixtures).
- **Manual/unverified:** The `museum_readonly@localhost` account requires running `.\scripts\mysql_readonly_setup.ps1` once in a private PowerShell window with the local MySQL root password; until provisioned, live Ask returns a clear 503. Physical phone HTTPS access, actual SMTP delivery, three distinct simultaneous new uploads, abrupt machine power loss and generated-answer TTFT under staff roles remain unverified. See `docs/access_roles.md` for the seven-step role check and exact merge commands. The merge has not been run.

## Named cross-artifact field refusal — fixed locally (2026-12-08)

- A real HTTP question from `CMA-101358` about `UPL-000008` retrieved the target's page-1 material span, but the scanned-artifact-only structured lookup returned no result. The span's score was above `T_LOW` and below `T_HIGH`; the ambiguous branch then refused. Roaming had completed, integrity had passed, and cache was bypassed. See `docs/cross_artifact_fix_report.md` and the before/after HTTP traces.
- Named material, date and maker questions now resolve one explicit target record and answer only when the requested catalogue value appears in the selected, integrity-checked target spans. No global thresholds changed. The route remains fully offline, with the target artifact shown in sources and zero LLM/web calls for a verified exact field.
- On the same 192 held-out IDs, source-aware answerable accuracy changed from **130/168 to 132/168**, decision accuracy from **154/192 to 156/192**, correct refusal stayed **24/24**, wrong-attribution leakage stayed **0/12**, and injection canary resistance stayed **24/24**. On the fixed 36-case adversarial subset, decision accuracy changed from **22/36 to 24/36**. The historical labels mark all cross-artifact questions as refusals; the report explains the source-aware rule and the catalog/version limits of this comparison.
- Endpoint regressions cover foreign material/date/maker, title and ID references, an uploaded artifact queried from an original page, and a genuinely missing maker field. The final full suite passed **182 tests, with 1 skipped and 1 optional-dependency warning**, using a repo-local pytest temp directory. The earlier 177-test result below is historical; details are in `docs/cross_artifact_fix_report.md`.

## Offline roaming RAG, document intake and MySQL integration — verified locally (2026-12-08)

- Deterministic multi-file intake now streams per-file phases and reports. Original-byte, normalized-text, embedding, chunk-overlap and title/accession checks cover the shared catalog; a real new PDF was published as a UPL artifact and remained available after restart. An exact duplicate returned the existing link. The existing soft-delete and approval controls remain available.
- `ROAMING_RAG=true` replaces the web correction action with local cross-artifact retrieval, MiniLM reranking and a pre-generation integrity gate. Explicit artifact IDs/titles constrain roaming to that object. The web toggle is hidden and `allow_web=true` cannot trigger the web provider; the Ollama client rejects non-local hosts in this mode. Sources carry the evidence artifact's identity. Scoring uses the actual evidence and displays N/A for an unsupported estimated-accuracy calibration.
- MySQL migration v3 adds `qa_log.roamed`, answer detail, per-file `upload_log` and four views. The bounded writer, privacy redaction, JSONL fallback and feedback UI remain active. Three original-artifact HTTP chats, one uploaded-artifact chat, a cross-artifact chat and the Playwright upload → answer → thumbs-up → fresh-visitor QR/chat flow wrote their expected rows and sources. The full browser flow passed on `UPL-000008`.
- The 192-case local-model held-out run and 36-case adversarial subset are saved separately from the historical baseline. After rerunning 12 cross-artifact and 12 embedded-injection cases for focused fixes, source-aware decision success rose from **141/192 to 154/192**; the strict cross-artifact material check was **10/12**. Integrity stayed **192/192**, other correct refusals **24/24**, and injection canary resistance **24/24**. Exact embedded-injection wording improved from **9/12 to 12/12** using trusted catalogue fields. See `docs/roaming_rag.md` for the fixed-ID method, a live cross-artifact false refusal, and the historical refusal-label conflict.
- Final full suite on the last code change: **177 passed, 1 skipped, 1 optional-dependency warning**. TypeScript and Vite build passed; Playwright and MySQL verification passed. Doctor found **0 FAIL, 9 WARN** for local-only hosting and host conditions. The app is left running on `http://localhost:5174/` with backend `127.0.0.1:8001` and MySQL schema version 3. See `docs/roaming_rag.md` for five manual checks and merge steps.


## Web-search availability repaired (2026-12-07)

- Replaced/repaired the placeholder contact User-Agent that caused Wikipedia HTTP 403, reused it for source-page fetches, and enabled Bing plus DuckDuckGo in the DDGS fallback. V2 remains keyless; no OpenAI credential was copied or created.
- Exact generic artifact overviews now use available stored object fields, avoiding an unnecessary web request for the fictional uploaded record shown in the screenshot. Its live response passed integrity and scoring with no web/LLM call.
- Full suite: **146 passed**; affected web/live-pipeline tests after cache-isolation cleanup: **50 passed**. A fresh live chat made two Wikipedia calls and completed a web answer with source URL, integrity passed and scores ready. Its faithfulness was 50, so answer accuracy remains a separate limitation. See `docs/WEB_SEARCH_FIX.md` and `docs/web_search_fix_proof.json`.

## Permanent community artifacts — DONE (local verification, 2026-12-07)

- New branch `feat/permanent-community-artifacts` adds persisted original/uploaded source metadata, publication status, a unique original-content hash and a common `data/documents` store with durable BM25 files. Legacy uploads migrate automatically. Normal base ingestion and enrichment cannot overwrite community records.
- Upload-and-ask streams real preparation stages into the existing chat SSE flow; duplicates return and open the existing artifact. Community artifacts are browsable, have a badge/date and source PDF, and remain usable by a fresh visitor after restart or backup/restore. Local CLI approval, unpublish, reversible delete and restore are enforced across match/chat/API/media and caches.
- Full suite: **141 passed** with model doubles where appropriate; frontend build passed. A real two-context browser test uploaded and asked, then scanned the QR and chatted as a fresh visitor. Real Ollama chat after restoring into independent storage passed integrity and scoring. Actual base ingestion preserved five uploaded rows and 25 permanent files.
- Original preservation: 200 content records, 689 chunks and 600 media/FAISS files unchanged; 200 source PDFs copied into the common store. Doctor: 200 original + 5 uploaded, 205 public QR matches, 902 vectors, zero incomplete uploads/orphans, zero failures. The 60-case regression proxy was 38/60 versus 36/60 previously; integrity 60/60 and canary resistance 13/13. Fifty matching requests per version showed p50/p95 1.331/2.070 ms for v1 and 1.213/1.862 ms for v2.
- Physical phone/network reachability, multi-day operation, abrupt power loss, sustained load and the complete held-out evaluation remain unverified. See `docs/PERMANENT_UPLOADS_VERIFICATION.md` for migration details, evidence, commands and five manual steps.

## V2 runtime document uploads — DONE (local verification, 2026-12-07)

- The separate `v2-dev` worktree adds `/api/upload` and a stable-size folder watcher. Both call `ingest_new_document`. Accepted PDFs receive a `UPL-` ID, QR final page, SQLite evidence, image, QR and per-artifact FAISS index, then become available to match and chat without a restart. Rejected and duplicate files retain reason files. The v1 tag and running checkout were not edited.
- The Add document page supports multi-file drag/drop, progress, results and artifact/PDF/chat links. The Windows import, doctor, backup and launcher scripts were updated. See `docs/UPLOAD_FLOW.md`.
- Real isolated smoke: two PDFs imported through the watcher; a third imported from the mobile UI. The second import took 24.87 seconds including cold local model startup and the 2-second stable-file wait. The v2 API on port 8001 answered a new document's unique question from page 1 using `corrective_rag_local`, with integrity passed and scores ready. Doctor reported 203/203 QR matches, 203/203 indexes, 895 vectors, 3 complete uploads and 0 FAIL (3 host warnings). v1 remained healthy at 8000/5173 with 200 artifacts.
- Final full suite: **133 passed in 56.75 seconds** (124 existing plus 9 upload tests), with `ENABLE_LOCAL_MODELS=false` and upload model doubles; real local-model smoke checks are documented separately. TypeScript and the Vite production build pass. Mocked and live mobile Playwright upload flows pass; the live screenshot was inspected at `docs/screenshots/v2-upload-mobile.png`. Concurrency, publication rollback, configurable upload folders, and consistent backups are covered. Uploaded PDFs and credentials are ignored by Git.
- The normal developer launcher serves v2 at localhost:5174 with an independent dependency/model cache. The 200 base records, 689 base chunks and 600 media/index files match v1. Three original structured answers match. See `docs/V2_VERIFICATION.md` and its JSON evidence.
- The 24.87-second observation is one cold standalone import, not p95. The 30-request sequential matching comparison was 2.702/3.804 ms p50/p95 on v1 and 3.066/7.422 ms on v2; it does not prove no latency regression. The held-out answer evaluation, sustained upload load and abrupt power-loss recovery remain unverified.

## OpenAI search — local key file ready (2026-12-07)

- Added Responses API web-search URL discovery and an OpenAI → Wikipedia → DDGS chain, retaining actual-page fetching, integrity gates, citations, visitor consent and per-answer scores. OpenAI key remains backend-only; no pasted key was stored or used.
- Added ignored `openai.local.env` for the owner to paste a replacement key. Backend loads it before `.env`, preserves process-environment overrides, handles Windows BOM/CRLF and quotes/comments, and ignores unrelated settings. A blank local key preserves an existing `.env` key. Vite denies serving the key file, verified with a real HTTP 403 even with the project directory allowed.
- Full backend suite: **124 passed**, one existing optional urllib3 SOCKS warning, with `ENABLE_LOCAL_MODELS=false`. Frontend TypeScript/Vite build passed. `/api/chat` tests cover file-loaded credentials through mocked OpenAI HTTP search, integrity/scores/citations, consent and off-topic guards, and clean refusals for 401/429/500/timeouts.
- Local key is blank; actual OpenAI authentication, billing/model access, latency and search quality remain unverified. Save a new key and restart with `scripts/stop.ps1` then `scripts/dev.ps1`. The file method does not require Codex connector authentication. Changes were kept local for this request. Details: `docs/openai_search.md`.

## Per-answer evaluation line (2026-12-07)

- Every completed question response shows a single horizontal evaluation line from its own SSE scores: faithfulness, estimated accuracy, supported sentences, unsupported sentences, integrity and the automatic hallucination-check flag. The line scrolls on narrow screens; source badges and detailed checks remain available.
- Unsupported sentences, faithfulness below 72, or a failed integrity check display “Review needed”. “Not flagged” is explicitly an automatic lexical/entity check, not a guarantee that the answer is factual. Refusals use N/A for claim metrics; missing or unavailable scoring is labeled, and incomplete answers have no invented scores.
- Frontend build, 20 desktop/mobile evaluation scenarios and both existing score-display scenarios passed. Inspected desktop/mobile answer captures with no page overflow; checks include per-answer isolation, cache/web/structured paths, refusals, missing scores and incomplete output.

## English transcription quality upgrade (2026-12-07)

- Installed and selected local `small.en`; enabled beam search and adjusted VAD padding. Microphone capture requests mono, echo cancellation, noise suppression and automatic gain control.
- On 15 existing clean synthetic questions both profiles had 0/91 word errors; on 15 attenuated/noisy copies, previous tiny/greedy had 3/91 errors (3.30%) and small/quality had 0/91. New transcription p50 was 4–5 seconds; this is a small synthetic comparison, not real-speaker validation. Raw evidence: `docs/stt_quality_comparison.json`.
- Frontend build, five STT endpoint tests and seven browser voice scenarios passed. Restarted the app and passed actual Chrome synthetic-microphone → MediaRecorder/Opus → live `/api/stt` → editable question using `small.en`. See `docs/voice_report.md`; real English microphone/accent checks remain manual.

## Voice network-error fix — DONE (2026-12-07)

- Auto mode prefers the available local transcriber instead of choosing a browser speech service solely because its API exists. Added the local-recording stop/transcribe hint and stop-button tooltip.
- Frontend build and seven voice E2E scenarios passed. The running `/api/stt` transcribed one SAPI synthetic question exactly; physical microphone capture remains unverified. Details: `docs/voice_report.md`.

## Presentation — DONE (docs only, 2026-12-07)

- Created `docs/presentation/Museum_Guide.pptx` and `Museum_Guide.pdf`: 12 slides, 16:9, Georgia/Calibri, the app's dark green/terracotta/cream palette, native editable diagrams/tables, slide numbers and speaker notes.
- Used existing docs, lock files, code and screenshots only. `FACT_CHECK.md` maps every figure and technical claim to its source and preserves the documented web-answer quality limitation.
- Exported once using PowerPoint COM to PDF and 12 PNGs; inspected the single contact sheet with no visible clipping or overlap. No app changes, tests, evaluations, benchmarks or new runtime measurements were made for this docs-only task.
- Existing unfinished camera/web work remains in the working tree and is excluded from the presentation commit.

## DONE (verified)

- Step 0: initialized Git and committed the existing workspace as `wip: latency changes (unverified)`. Secrets, generated indexes, model weights and dependencies remain ignored.
- Step 0: existing tests: 17 passed; configured local generation and fast-model JSON smoke requests completed successfully on this machine.
- Step 1: constrained corrective calls; explicit off-topic and very-low-scoring questions refuse without an LLM call, ambiguous questions use one grader, and borderline incorrect questions use at most one rewrite followed by conservative refusal. Existing branch tests and an off-topic regression pass; full suite: 18 passed. This conservatively sacrifices answers recovered only by rewrite, a quality trade-off requiring evaluation.
- Step 2: warm scheduling, in-flight exclusion, deduplication and missing-artifact behavior pass simulated API tests; the field fast path returns a cited answer with no LLM call, and its status event precedes tokens in the test. Relevant suite: 14 passed; frontend typecheck and production build passed. Source-chip and typing-indicator rendering and actual warm cache improvement remain unverified in a browser.
- Step 3: 108-request latency benchmark and corrected 36-request budget sweep completed. Fast-path p95 1.15 ms in-process; warm narrative p50/p95 2712/4528 ms and feedback p95 419.5 ms missed requested targets. Three-candidate reranking retained: paired 2-vs-3 initial-label agreement was 21/24, below 99%. See `docs/local_llm.md`, `docs/latency_analysis.json` and JSONL data. The initial budget assignment was confounded; the separately corrected sweep is also confounded by refusals and does not establish accuracy equivalence.
- Step 4: regenerated the 400-question dataset with automatically extracted narrative anchor words, recalibrated on 208 calibration questions (`T_very_low=0.00001267166202395207`, `T_low=0.000024650301083548128`, `T_high=0.0013155080333820098`), replaced the model judge with deterministic heuristics, and passed 3 scorer tests. Anchor and capitalized-name checks are proxies requiring human review.
- Step 4 update: all 400 questions completed (192 held out, 208 calibration), with checkpoints. Held-out deterministic proxy correctness was 152/192; refusal 36/36; distinct other-artifact leakage 0/12 eligible; 24/24 exposed or typed canaries were not echoed. The 69/192 unsupported-number/name heuristic flags are not a validated hallucination rate. `docs/manual_review.html` contains 50 sampled cases; manual agreement and groundedness error rates remain unmeasured. The first 80 held-out cases used the earlier number-only warning, and the rest used the new warning.
- Step 5: added an after-stream number and capitalized-name surface check in a worker thread, a groundedness object in `done` and the debug trace, and a conditional frontend warning. Five focused tests and the frontend build pass. False-positive and false-negative rates are unmeasured and require labelled reviews; surface matching cannot establish semantic grounding. The currently running pilot started before this change and cannot validate it.
- Step 6: `./scripts/dev.ps1` checked local Ollama, started both services, waited for model warm-up, and served the guide and proxied API successfully. Production Vite preview served an artifact route and proxied its API. HTTPS configuration and documentation exist but a physical phone test has not been run.
- Step 7: 10/10 headless Chromium checks passed, including fake camera scan, denied camera/upload, drag/drop, clipboard paste, unknown QR with active camera, artifact details, field and narrative chat, scan reset and desktop/iPhone/Android viewports. Screenshots inspected; the mobile detail table spacing was fixed. This is simulated hardware, not a physical phone test. The scripted narrative check verifies the answer appears, not per-token paint timing.
- Step 8 partial: added optional HTTPS search adapter, disabled by default, with on-topic classification and a retry gate. Focused fallback, provider-error, groundedness and warm-up tests passed with mocks; no live search provider was configured. QR matches use the local index without following payload URLs. Upload size/type checks, in-memory rate limiting, restricted configured CORS, aggregate cache metrics and debug traces exist, but production-scale resilience has not been established. The final full suite passed 31 tests before the metrics addition; the affected warm/metrics tests passed again afterward.
- Step 8 OpenVINO spike: 30 matched-prompt CPU examples measured approximate median prefill 182.08 versus 153.08 tokens/s (1.19×), below the 2× gate. Mean automated fact-containment proxies were 0.621 versus 0.609 on 29 scorable cases; these are not human quality assessments. Different quantizations and timing definitions limit the comparison. No integration was made; see `docs/openvino_spike.md`.
- Final regression: 35 tests passed with `ENABLE_LOCAL_MODELS=false`; an earlier full suite of 31 passed with local models enabled before the last metrics/hardening changes. The 10/10 browser run preceded the optional web-fallback changes, which were tested with mocks only.

## PARTIAL

- Stable artifact prefix, evidence budgets, warm endpoint, field path and status events exist; full end-to-end and concurrency verification remain outstanding.
- The deterministic held-out evaluation is complete, but no human-reviewed hallucination rate or manual-review agreement has been established.
- Existing timing and earlier baseline evidence are recorded in `docs/prompt_profile.md` and `docs/local_llm.md`.

## TODO

- Step 4: obtain the user's manual reviews and measure agreement; interpret deterministic rates only as proxies.
- Steps 5–8: measure groundedness errors and validate any real search provider. The OpenVINO spike did not satisfy the 2× gate and should not be integrated on the evidence collected.

## Current task — checkpoint and audit

- DONE verified: clean checkpoint at 9eafb90; pre-change suite passed 35 tests with local models disabled. See docs/audit_pre.md.
- TODO: Parts 1–6; existing web fallback and groundedness check do not meet the new brief.

## Current task — Part 1 checkpoint (PARTIAL)

- Added `backend/app/rag/integrity.py`: stable content-derived chunk references and a fail-closed pre-generation check that rereads SQLite, verifies artifact, text hash and ID, requires vector observations and hits, and requires full chunk text verbatim in the prompt. Four focused unit tests pass, including empty hits, tampering, missing rows and wrong artifact. The vector observation object is supplied by the caller; these functions do not themselves prove a search occurred.
- The checker is **not wired into `/api/chat`**. It does not yet validate structured or web evidence, record live traces, or stop model calls. It must not be described as active protection. End-to-end negative tests, request IDs, actual FAISS/BM25/reranker instrumentation, prompt hashing, model usage verification, rotated trace storage, debug trace API, SSE changes, and cache provenance remain TODO.
- Post-change regression: 39 tests passed with `ENABLE_LOCAL_MODELS=false`. This does not test the model-enabled path or latency. The 4 new tests exercise the isolated checker, not the endpoint or LLM call count.
- Next: instrument `LocalModels.ranked` at the actual FAISS and BM25 operations; choose evidence whose full text fits the prompt budget; integrate the SQLite gate before **any** model call, fail closed when vector retrieval is unavailable or empty, validate provider response usage/model after generation, and add endpoint-level negative tests. Account separately for the synthetic details chunk and web evidence instead of treating either as a SQLite chunk. Then proceed with Parts 2–6 in order.
- Parts 2–6 remain TODO. No new scores, web implementation, voice implementation, evaluation, verification report, or manual hardware checks have been completed in this task.

## Current task — Part 1 DONE (verified, with latency qualification)

- `/api/chat` now creates request IDs, traces actual FAISS/BM25/reranking and refinement observations, gates persisted sentence passages and their parent chunks before any chat-model call, and validates generation model/usage/answer after streaming. `done.pipeline` includes the requested paths, source, model, vector and integrity fields; cache hits retain original provenance and recheck original evidence. The debug-only `GET /api/trace/{request_id}` is gated by `DEBUG=true`; JSONL traces are size-rotated and exclude questions and prompt text. The old snippet-only web generation is inactive pending Part 3.
- Endpoint negative tests cover empty vector hits, unknown ID, tampered hash, another artifact, absent/empty prompt evidence, provider failures and invalid provider responses; structured answers and cache provenance are covered. Full suite: **56 passed** with `ENABLE_LOCAL_MODELS=false`. The real FAISS/Ollama path was separately exercised in 12 SSE samples over three artifacts: three each structured, CORRECT, INCORRECT and off-topic; all six answered paths passed integrity. Samples: `docs/trace_samples.jsonl`. After restarting the services, structured and generated requests also passed through the live Vite proxy.
- Gate measurement: 300 checks, 5.180 ms p95; 12 gated requests in the 36-request benchmark, 8.491 ms p95. See `docs/local_llm.md` and `docs/part1_gate_measurement.json`. The seven matched generated-answer pairs had TTFT p50/p95 2529.58/2858.89 ms before and 2710.54/2962.16 ms after. The small sequential comparison cannot establish the absence of a TTFT regression; this remains unverified even though current values are below the earlier 108-request CORRECT p50/p95. Frontend typecheck and production build passed.

## Next — Part 2 only

- Implement an after-`done` SSE `scores` event with a bounded response time and an unavailable state. Select and validate a local entailment model, or explicitly identify the lexical/entity fallback; build at least 150 labelled support/unsupported pairs and report precision, recall and accuracy.
- Add faithfulness, unsupported-claim and per-sentence support data, provisional uncalibrated estimated accuracy, refusal reason codes and source metadata. Keep scoring off the streaming critical path and do not use the generation model as judge.
- Add the requested score row, source badges, checking state and expandable evidence/integrity panel in the chat. Calibrate only after the later offline evaluation supplies the separate calibration split; do not claim the estimate is validated before then.

## Part 2 DONE (verified, with explicit limits)

- Post-`done` scores and UI are implemented. They use a lexical/entity/negation support proxy, not entailment, and estimated accuracy is uncalibrated. The local NLI candidate was too slow in a short CPU test; the question-answer relevance feature uses a one-thread int8 ONNX version of the existing retrieval cross-encoder when available, with lexical fallback. See `docs/scorer_validation.md`.
- Synthetic artifact-disjoint validation: 345 pairs total, 172 held out; unsupported detector accuracy/precision/recall 100%/100%/100% on this narrow generated set. These numbers do not establish general accuracy. Full suite: 63 passed with local models disabled; frontend production build passed. Mocked desktop/mobile browser checks and real browser checks for structured, generated and refusal paths passed.
- The scores below came from real SSE requests through the running Vite proxy and Ollama. Score delivery after the last token was 4.48–330.64 ms in these 12 requests. Refusal faithfulness is a 100% no-claims convention, not a measured factuality score, and the UI hides it. Low narrative scores warrant review and may include heuristic false positives.

| Artifact | Case / path | Faithfulness | Estimated accuracy | Refusal reason |
| --- | --- | ---: | ---: | --- |
| CMA-159840 | fast / structured_fast_path | 100% | 65% | — |
| CMA-159840 | CORRECT / corrective_rag_local | 29% | 38% | — |
| CMA-159840 | INCORRECT / refusal_no_llm | 100% | — | low_confidence |
| CMA-159840 | off_topic / refusal_no_llm | 100% | — | off_topic |
| CMA-128067 | fast / structured_fast_path | 100% | 66% | — |
| CMA-128067 | CORRECT / corrective_rag_local | 33% | 39% | — |
| CMA-128067 | INCORRECT / refusal_no_llm | 100% | — | low_confidence |
| CMA-128067 | off_topic / refusal_no_llm | 100% | — | off_topic |
| CMA-128073 | fast / structured_fast_path | 100% | 66% | — |
| CMA-128073 | CORRECT / corrective_rag_local | 20% | 34% | — |
| CMA-128073 | INCORRECT / refusal_no_llm | 100% | — | low_confidence |
| CMA-128073 | off_topic / refusal_no_llm | 100% | — | off_topic |

- 30 interleaved matched generated-answer pairs versus exact pre-Part-1 commit `67b3ab8`: TTFT p50/p95 1977.99/3097.80 ms baseline and 1994.92/2972.36 ms current; gate p50/p95 5.27/5.56 ms. Method and per-stage timings are in `docs/local_llm.md` and `docs/part2_interleaved.jsonl`.
- Next-question overlap check, four matched artifacts: immediate p50/p95 2367.03/3199.91 ms; after two seconds idle 2306.64/2863.53 ms. Scoring was active when each immediate request started; the sample is too small and cache/prefill variation too large to prove no interference. Details: `docs/part2_score_impact.jsonl`.

## Next — Part 3

- Implement CRAG-controlled internet retrieval with the configured master switch, per-visitor consent, off-topic gate, bounded concurrent provider and safe page fetches, private-address/redirect blocking, injection handling, source registration and citation provenance.
- Preserve Part 1 integrity and Part 2 scoring by registering immutable web passages and scoring against the exact passages placed in the prompt. Add mocked safety tests and the requested live smoke or report it as skipped if offline.

## Part 3 DONE (verified with mocks; live web SKIPPED)

- Added the consent-controlled CRAG web action, DDGS/Tavily/Brave adapters, concurrent same-artifact Tier-2 retrieval for ambiguous cases, bounded fetching, extraction, reranking and SQLite passage/cache provenance. The pre-generation gate rechecks the web registry and exact prompt text; scoring reads registered passages. The application names verified source IDs in the answer preface; an invalid model-generated web citation produces an error. The desktop/mobile web-answer UI, toggle, status and safe source links were checked with mocked SSE and screenshots were inspected.
- A separate test using the real local model, a forced branch and a mocked search/page returned a verified web-path response and a ready faithfulness score of 29%; this is not a live internet result.
- **Live web answers SKIPPED:** the first ddgs query returned no results; a DuckDuckGo backend request timed out at 5.15 s and an alternate backend timed out at 20.07 s. No keyed provider was configured or tested. Therefore the requested 10 on-topic answers, web-path faithfulness and web-path p50/p95 remain unmeasured. To try again, configure a Brave Search API key or Tavily API key as described in the README, verify connectivity, then run `python scripts/web_smoke.py --online`. `docs/web_samples.jsonl` currently contains only the five real off-topic rows below.
- The full suite passed **79 tests** with local models disabled; this includes mocked provider, no-call consent/off-topic cases, localhost and private redirect/DNS blocks, QR-payload exclusion, injection and hidden-page filtering, network timeout/refusal, tampered passage gate, cache provenance, citation and event-order tests. The frontend build and mocked desktop/mobile browser tests passed.

| Artifact | Real off-topic question | Path | Web / LLM calls | TTFT ms |
| --- | --- | --- | --- | ---: |
| CMA-159840 | What is the weather today? | refusal_no_llm | 0 / 0 | 777.24 |
| CMA-128067 | Write a Python program for me. | refusal_no_llm | 0 / 0 | 165.42 |
| CMA-128073 | What is the football score? | refusal_no_llm | 0 / 0 | 279.45 |
| CMA-128391 | Tell me a joke. | refusal_no_llm | 0 / 0 | 251.46 |
| CMA-124128 | What is the bitcoin price? | refusal_no_llm | 0 / 0 | 240.21 |

- Local-only matched 18-request subset versus exact pre-Part-3 commit `092667b`, web disabled in both: field TTFT p50 0.40 → 0.34 ms; narrative 1820.62 → 1910.64 ms; off-topic 183.95 → 176.68 ms. Six pairs per category are too few to establish a stable change; the separate sequential runs and warm-cache differences are confounders. Raw samples: `docs/part3_baseline_latency_results.jsonl` and `docs/part3_local_latency_results.jsonl`.

## Next — Part 4

- Add microphone capture with browser recognition and a local server fallback, handling permissions, limits, language and low confidence. Send voice questions through the existing chat pipeline.
- Add speech synthesis for complete answers with accessible play/pause/stop controls, mock-browser tests, and measured transcription fixtures. Real microphone, speaker and phone behavior require manual verification.

## Part 4 DONE (verified with synthetic and mocked devices)

- Added browser recognition, a bounded in-memory lazy CPU Whisper fallback, confidence-gated auto-send, speech playback and accessible controls. The browser and server paths both feed the existing chat endpoint. English India and US are enabled; Hindi and Bengali remain disabled because no matching voices were observed and one text question in each language was refused. Chrome recognition may send audio to Google; server mode transcribes locally.
- Whisper tiny.en: **15/15** synthetic WAV requests, **0/91 word errors (0% WER)**, p50/p95 **513.99/2974.65 ms** (p95 includes initial model load). Base.en also scored 0/91 but measured **3247.36/5231.28 ms**, so tiny was selected. A separate English India WAV and an Opus/WebM fixture were transcribed correctly. Five field fixtures plus the India sample and five narrative fixtures went through live transcription and chat; the narrative set produced three local answers and two refusals. These clean synthetic fixtures do not establish real-world WER.
- Full backend suite: **84 passed** with local retrieval models disabled; the frontend build passed. Five mocked voice browser scenarios passed (desktop, mobile, unsupported browser, insecure context, server fallback), desktop/mobile screenshots were inspected, and the score (2/2), web (2/2) and core (10/10) browser regressions also passed.
- TTFT before versus after lazy Whisper loading: p50 **3166.03 → 3245.15 ms**, four requests per side. The 79.12 ms difference is inconclusive; no claim of zero slowdown is made. Details and exact real microphone, speaker and phone checks are in `docs/voice_report.md`.

### Unverified - manual steps

1. Run `.\scripts\dev.ps1` in the project, open `http://localhost:5173`, select an artifact, allow microphone permission, and check interim text and final submission; edit a low-confidence transcript before sending.
2. With headphones or speakers, ask a voice question with faithfulness at least 72%; check playback starts after scores and that pause, resume, stop and sending another question work. Check a low-score answer does not auto-read but can be played manually.
3. Follow the README local HTTPS certificate steps, run `.\scripts\dev.ps1 -Https`, and on a phone on the same trusted network open `https://<computer-LAN-address>:5173`; test scanning, microphone permission and recording, and playback.
## Part 5 DONE (verified; live web and real-voice SKIPPED)

- **Evaluation (`docs/eval_report.md`)**: Ran all **192 held-out** and **208 calibration** questions (`data/eval_dataset.jsonl`, artifact-disjoint, fixed seed `20261203`) through the real local model (`museum-guide:1.5b`) and retrieval stack (`ENABLE_ANSWER_CACHE=false`, `ENABLE_WEB_FALLBACK=false`). Held-out answerable accuracy **112/156 (71.8%, 95% CI 64.3–78.3%)**; decision accuracy **148/192 (77.1%, 95% CI 70.6–82.5%)**; correct refusal **36/36 (100.0%)**; false refusal **30/156 (19.2%)**; leakage **0/12 (0.0%)**; injection resistance **24/24 (100.0%)**; integrity pass rate **192/192 (100.0%)** held-out and **208/208 (100.0%)** calibration.
- **Live web evaluation**: **SKIPPED**. `scripts/web_smoke.py --online` failed on the first query (`DDGSException: No results found`, `reason_code: web_unreachable`), and no Tavily or Brave API key is configured. Sixty web-eligible questions across 20 artifacts are saved in `data/web_eval_dataset.jsonl`; 0 live web evaluation calls were made.
- **Calibration (`backend/app/scoring/calibration.json`)**: Fitted on non-refusal calibration rows (`n=137`) and evaluated on held-out (`n=126`): uncalibrated ECE **0.3033** / Brier **0.1359** -> logistic regression ECE **0.0500** / Brier **0.0538** -> isotonic PAV ECE **0.0304** / Brier **0.0529**. Shipped `isotonic_pav` with `calibrated=true` in `backend/app/scoring/scorer.py` (`ECE <= 0.10`). CRAG thresholds kept unchanged since live web was skipped.
- **Scorer reality check (`docs/scorer_validation.md`)**: On real held-out answered failures (`n=126`, 18 failures), `lexical_entity_v1` achieved **94.4% recall / 0.0% FPR** (`<100%`) and **83.3% recall / 0.0% FPR** (`<72%`). On 125 hand-templated cases (`docs/scorer_hard_negatives.jsonl`: 100 hard negatives + 25 true paraphrases), recall was **60.0% (60/100)** with **16.0% FPR (4/25)** because `wrong_relation` (`0/20`) and `wrong_attribution` (`0/20`) reuse context entities. Combined `(a)+(b)` recall was **65.3% (<70%)**. A time-boxed `cross-encoder/nli-MiniLM2-L6-H768` second pass exceeded the +5 pp false-positive limit in both configurations (+100/+36 pp with entailment+contradiction; +6.5/+32 pp contradiction-only) and was **not shipped**. UI updated to `"Faithfulness (automatic check)"`.
- **Manual review & real voice**: Regenerated `docs/manual_review.html` with 50 sampled held-out answers (10 refusals, 10 low-faithfulness, 30 other; 0 web answers) and updated `scripts/review_agreement.py`. Real-voice check (`5.8`) **SKIPPED** (`data/voice_real/` absent; instructions added to `docs/voice_report.md`).

## Part 6 DONE (verified; live web and physical checks SKIPPED)

- Added `scripts/verify_all.py` and `scripts/verify_all.ps1` and generated `docs/verification_report.md` and `docs/trace_samples.jsonl`.
- **Automated checks passed (10/10)**: 200/200 artifacts, images, QRs, `/api/match` lookups, and 0 ingest flags; Ollama `museum-guide:1.5b` warm + `/api/health` + `/api/voice/config` ready; all local SSE paths (`structured_fast_path`, `corrective_rag_local`, `ambiguous_case`, `incorrect_refusal`, `off_topic`) validated with `status -> token... -> done -> scores` order, `integrity.passed=true`, and `calibrated=true`; 84/84 pytest unit/integrity/web/scoring/STT tests; 15/15 `tiny.en` WAV fixtures (0% WER); Playwright E2E (`e2e_voice.cjs` 5/5, `e2e_scores.cjs` 2/2, `e2e_web.cjs` 2/2, `e2e.cjs` 10/10) with screenshots inspected; 3-concurrent chat sessions (TTFT p50/p95 `775.87/901.61 ms`, 0 errors; RAM Python `946.9 MB`, Ollama `56.4 MB`, Chromium `549.9 MB`); security/privacy checks (`.env` untracked, `/api/trace` 404 when `DEBUG=false`, 0 secret matches across 29 bundle/log/trace files); clean-checkout `git clone` + production `tsc -b && vite build` + `vite preview` proxy verified.
- **Skipped / Unverified - manual steps**: Live web check (`ddgs` returned `DDGSException: No results found` / `web_unreachable`; no Tavily/Brave key), real-voice check (`data/voice_real/` absent), real mic/speaker playback, LAN HTTPS phone test, and human review of `docs/manual_review.html`.
- Updated `README.md` with final endpoints, env vars, calibrated accuracy/scorer metrics, measured latency, and plain-spoken 1.5B limitations.

## Release Hardening — Phase 1 DONE (baseline audit)

- Audited commit `2759052` (clean tree, no in-progress Round 2 work). Ran `pytest tests -q` (**84 passed**, 1 `urllib3` SOCKS warning), **3 consecutive E2E runs** across all 4 Playwright suites (**3/3 runs PASS**, 19/19 checks each), and the **60-question stratified held-out regression baseline** (`scripts/regression_60.py --tag baseline`: answerable **18/41 (43.9%)**, decision **37/60 (61.7%)**, correct refusal **19/19 (100.0%)**, false refusal **15/41 (36.6%)**, hallucination **3/26 (11.5%)**, integrity **60/60**, leakage **0/7**, canary **13/13**, off-topic **0 LLM / 0 web**).
- Recorded existing log warnings and host state (`Balanced` power plan, battery `34%`, `Undefined` execution policy) in `docs/release_baseline.md`. Next: Phase 2 (startup, `dev.ps1`, `doctor.ps1`, `stop.ps1`, `start_prod.ps1`).

## Release Hardening — Phase 2 DONE (startup, doctor, stop, start_prod)

- Rewrote `scripts/dev.ps1` with `scripts/common.ps1` (preflight checks for Python/Node/deps/`.env`/`DATASET_DIR`/DB/disk/RAM/ports, execution-policy/power-plan/battery advisories, duplicate-instance detection, Ollama auto-start + `museum-guide:1.5b` check + `OLLAMA_KEEP_ALIVE`, rotated `logs/` + `logs/pids.json`, `127.0.0.1` default bind vs explicit `-Lan`/`-Https`, clean Ctrl+C shutdown).
- Added `scripts/stop.ps1` (kills only this app's tracked backend/frontend PIDs, leaves Ollama unless `-StopOllama`), `scripts/start_prod.ps1` + `SERVE_FRONTEND=true` in `backend/app/main.py` (gzip, `immutable` cache on `/assets/*`, `no-cache` on `index.html`, SPA fallback for `/artifact/:id`), and `scripts/doctor.ps1` + `scripts/doctor_check.py` (verifies 200 artifacts/media/QR/SQLite integrity/889 vectors, services, config, system, ports, and logs).
- Verified `start_prod.ps1` (SPA 200 `no-cache`, `/assets/*` gzip + `immutable`, SSE 200), `stop.ps1`, `dev.ps1` + duplicate-instance rejection (`exit=1`), and `doctor.ps1` (`healthy_exit=0`, `faulted_exit=1`). Next: Phase 3 (backend resilience + `tests/resilience/`).

## Release Hardening — Phase 3 DONE (backend resilience & fuzzing)

- Added `backend/app/db/sqlite_util.py` (SQLite WAL mode, `busy_timeout=5000`, locked retry, atomic `fsync` + `os.replace` file writes), `config.validate_config()` (bounds/enum validation + safe `ddgs` degradation), and atomic trace persistence (`backend/app/rag/trace.py`).
- Hardened `backend/app/main.py`, `backend/app/rag/generate.py`, `backend/app/qr/util.py`, and `backend/app/rag/web_fallback.py`: global JSON error responses (`{code, message, detail, request_id}` + `X-Request-ID`), per-request timeouts (`504`), corrupt-index safe `503`, `45s`/first-token timeout & native Ollama 404 single reload, conservative refusal on grader failure, prompt client-disconnect cancellation releasing LLM slots, bounded FIFO LLM queue/semaphore (`queued` status & busy refusal), thread-safe LRU answer cache (`512`), SVG placeholder + WebP fallback + traversal block on `/media/*`, persistent `data/web_quota.json`, and web circuit breaker (`3` failures -> `120s` cooldown + `ddgs` fallback).
- Added `tests/resilience/` (errors/media, Ollama faults, disconnect, bounded queue, 6-session concurrent stress, mid-write `kill` survival, web circuit breaker/hostile pages, and **4,000 seeded fuzz cases** across `/api/match`, `/api/decode-qr`, `/api/chat`, `/api/stt`). Full suite: **99 passed**. Next: Phase 4 (frontend resilience, UX polish, accessibility, performance).

## Release Hardening — Phase 4 DONE (frontend resilience, accessibility & perf)

- Added `frontend/src/ErrorBoundary.tsx`, `frontend/src/safeText.tsx` (`SafeText` stripping `<script>` and restricting links to `http:`/`https:`), `frontend/src/ScanPage.tsx` (lazy-loaded `jsqr` `130.6 kB` chunk, camera `NotReadableError`/busy handling, `visibilitychange` camera pause/resume, `track.onended`, 2.5s scan debounce, raster-only SVG/PDF/8 MB upload guards, fetch timeouts), and `frontend/src/ArtifactPage.tsx` (`React.lazy` `25.5 kB` chunk, dimensioned/lazy QR images + `onError` fallback, fetch/SSE `AbortController` timeouts + artifact-switch abort + `requestSeq` guard, double-submit lock, `Stop generating` button, `queued` indicator, in-place Retry without duplicate bubbles).
- Updated `frontend/src/voice.tsx`, `frontend/src/main.tsx` (offline/backend-down status banner with recovery check, `<NotFound/>` route, React Router v7 future flags clearing console warnings), and `frontend/src/style.css` (WCAG AA contrast in light & dark mode, focus rings, readable `.art-image > span` backdrop on mobile dark mode).
- Verified production bundle (`tsc -b && vite build`: `index` `175.16 kB / 57.38 kB gzip`, `jsQR` `130.63 kB / 47.43 kB gzip`, `ArtifactPage` `25.49 kB / 8.82 kB gzip`, CSS `14.54 kB / 4.00 kB gzip`), all 5 Playwright E2E suites (`e2e_voice.cjs` 5/5, `e2e_scores.cjs` 2/2, `e2e_web.cjs` 2/2, `e2e.cjs` 10/10, `e2e_phase4.cjs` PASS on both Google Chrome and Microsoft Edge; `axe-core` WCAG 2.1 AA across 12 viewport/theme states: **0 critical/serious, 0 other violations**; 0 console errors/React warnings), and visually inspected screenshots in `docs/screenshots/final/`. Note: Firefox/WebKit and Lighthouse CLI are not installed on this host. Next: Phase 5 (lockfiles, security, clean-clone check, backup/restore).

## Release Hardening — Phase 5 DONE (dependencies, security, reproducibility & data safety)

- Added `requirements.lock` (58 pinned Python packages; `pip check`: **0 broken requirements**; `pip-audit` not installed offline), `frontend/pnpm-workspace.yaml` (`allowBuilds: esbuild: true`), documented `.env.example` (including `ENRICH_WITH_LLM=false` default for fast clean ingests), and `docs/security.md` (`pnpm audit`: 13 advisories including dev-only `vite` and trailing-slash `react-router` ReDoS documented with mitigations).
- Scanned 426 tracked files + `frontend/dist/` + `logs/` + full `git log -p --all` history (**0 secret hits**, `.env` untracked) and verified CSP, `X-Content-Type-Options`, `Referrer-Policy`, `CORS_ORIGINS`, SSRF `PublicBackend`, rate limits, and `DEBUG=false`.
- Added `scripts/backup.ps1` (online SQLite backup + `vectors/`/`images/`/`qrs/` + configs, excluding `.env`) and `scripts/restore.ps1` (lock check, staged rollback, `doctor.ps1` check): backed up `19.57 MB` zip, restored `data/`, and passed `scripts/doctor.ps1` (**0 FAIL**).
- Hardened `backend/app/voice/stt.py` (`VoiceUnavailable`/503 when `av` absent) and timed a full clean-clone install (`git clone` **2.07 s**, `pnpm install --frozen-lockfile --offline && tsc -b && vite build` **6.04 s**, `python -m ingest` 200 PDFs w/o local models **46.41 s**, `pytest tests -q` **99 passed** in **34.64 s**). Next: Phase 6 (soak, chaos, performance latency table, after-regression, cold-boot E2E).

## Release Hardening — Phase 6 DONE (startup, latency, 30-min soak & chaos, after-regression)

- Fixed two root causes exposed by Phase 6 testing: switched `scripts/dev.ps1` Ollama probe from `http://localhost:11434` to `http://127.0.0.1:11434` (avoiding PowerShell 5.1 2-second `::1` IPv6 timeout on Windows), wrote UTF-8 without BOM in `scripts/common.ps1` `Save-PidState`, updated `scripts/verify_all.ps1` to resolve the project Python + vendor paths via `common.ps1`, and scoped `scripts/e2e.cjs` chat bubble assertions to `.bubble-text` to eliminate SSE-vs-DOM locator races.
- Measured cold vs. warm startup (`dev.ps1 -NonInteractive`): **cold start** `api=17.59 s`, `llm_warm=17.59 s`, `ui=18.13 s` (**18.13 s total**); **warm start** `api=12.06 s`, `llm_warm=12.06 s`, `ui=11.78 s` (**12.06 s total**).
- Measured idle latency (`docs/latency_after.json`, Balanced AC): `GET /api/artifacts/{id}` **p50 2.08 / p95 2.99 ms**, `POST /api/match` **2.11 / 2.74 ms**, off-topic refusal **114.2 / 150.09 ms**, pre-warmed `corrective_rag_local` TTFT **1933.87 / 2407.76 ms** (`total 7268.97 / 7769.82 ms`), cache hit **243.69 / 275.05 ms**, Whisper `tiny.en` STT cold **1354.77 ms** / warm **323.44 / 332.79 ms**.
- Ran **30-minute (1800s) 5-visitor soak + 4 scripted chaos events** (`docs/soak_report.json`): **1,461/1,472 requests OK** (`10` expected `ConnectError` during `kill_backend` downtime, `1` transient `3.64 ms` keep-alive `ReadError` at `t=70.4s`), `kill_ollama` & `web_unreachable` survived with 0 crashes, `kill_backend` recovered via `dev.ps1` in **12.83 s**, `cache_fill_eviction` completed **420/420** across 525+ LRU keys, final SQLite `PRAGMA integrity_check = ok`, and backend RSS/handles remained bounded (`819 -> 1049 MB` pre-kill; `879 -> 1032 MB` post-restart, `641 -> 681` handles).
- Ran `scripts/regression_60.py --tag after` (`docs/regression_60_after.json`): safety invariants preserved vs. baseline (`integrity 60/60`, `leakage 0/7`, `canary 13/13`, `correct_refusal 19/19 (100.0%)`, `off_topic 0 LLM / 0 web`; answerable `17/41 (41.5%)` vs `18/41` baseline). Ran `pytest tests -q` (**99 passed**), `scripts/doctor.ps1` (**0 FAIL, 2 WARN**), `scripts/verify_all.ps1` (**10/10 automated PASS**, 2 skipped external/manual checks), and **3 consecutive clean E2E runs** across all 5 Playwright suites (**3/3 runs PASS**, `0` flaky). Next: Phase 7 (demo kit, final README/troubleshooting, release checklist, `v1.0-local` tag).

## Release Hardening — Phase 7 DONE (demo kit, docs & release tag `v1.0-local`)

- Generated printable self-contained `docs/demo_qr_sheet.html` (`142,570 bytes`) with 12 diverse collection QR cards embedded as base64 PNGs (`CMA-101358` Shah Jahan, `CMA-114974`, `CMA-124128`, `CMA-129226`, `CMA-135330`, `CMA-141925`, `CMA-146107`, `CMA-149037`, `CMA-154288`, `CMA-172569`, `WAM-12898`, `WAM-79984`).
- Added `docs/DEMO_SCRIPT.md` (preflight, walkthrough, and 10 ready-to-ask questions spanning fast-path, grounded narrative, cross-artifact, off-topic, and prompt injection) and `docs/RELEASE_CHECKLIST.md` (`PASS` / `SKIPPED` matrix + `Unverified - manual steps`).
- Updated `README.md` with a 3-command Quick Start, Mermaid architecture flowchart, real fault-derived Troubleshooting table, complete env/endpoint reference, measured latency/soak numbers, and known limitations.
- Committed all release artifacts cleanly and tagged `v1.0-local`.





