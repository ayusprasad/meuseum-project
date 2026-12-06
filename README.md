# Museum Artifact Guide

**Current local-model status:** Ollama is configured for this workspace. The later 108-request benchmark measured pre-warmed narrative TTFT at 2.71 s p50 / 4.53 s p95, missing the requested 2.5 / 4 s targets. See [local model measurements](docs/local_llm.md) and the [deterministic evaluation report](docs/eval_report.md). The evaluation uses generated labels and heuristics, not human-reviewed accuracy.

Local QR scanner and collection guide for the PDFs in this workspace. The ingestion pass produced 200 artifact records, 200 QR crops, 200 artwork thumbnails and a reviewable [ingest report](data/ingest_report.html). The association flag in that report checks the QR/ID/image mapping; it is not a guarantee that every extracted catalogue field or summary is correct. See [dataset findings](docs/dataset_findings.md) and the full [inspection inventory](docs/dataset_inspection.json).

## Current status and important limits

The app runs without a hosted LLM. In fallback mode it answers common field questions from the catalogue and otherwise returns a relevant excerpt or a refusal. Its two-sentence summaries and suggested questions are deterministic fallbacks. The workspace now uses the local Ollama model for streamed generation, follow-up condensation, corrective rewriting and ambiguous-case grading. Five factual answers and one example each of the ambiguous and incorrect branches were tested live; broad answer accuracy and hallucination rates remain unverified.

The local model path uses BGE-small embeddings, a separate FAISS index per artifact, BM25 and reciprocal rank fusion, and a MiniLM cross-encoder. The two thresholds are provisional values from a **small synthetic diagnostic set**, not a validated general-purpose calibration. Retrieval still exceeds the requested 150 ms CPU target on this machine. The reranker is PyTorch rather than quantized ONNX. Sentence refinement and the support scorer use lexical overlap and entity checks, not validated semantic entailment. The web fallback is implemented but its live provider and answer quality have not been verified on this PC; a human-reviewed hallucination evaluation has not been performed. Since every observed PDF has exactly one artifact, the second tier is the remaining pages of the same record; cross-artifact comparison retrieval is not implemented. Do not treat the system as a fully validated production CRAG service.

The browser artifact page and an example chat question were checked. Permission for the browser file chooser was declined, so the browser upload and real-camera flows were not verified end to end. Server-side image decoding and matching were tested separately for all three sample PDFs, and all 200 stored payloads were tested against their records.

## Windows PowerShell setup

The workspace already has the database, generated media, local model cache, frontend dependencies, and a local `.env` configured for this dataset. On this computer the following commands use the bundled Python and the workspace's `vendor` directory if `.venv` is absent. Run each in its own PowerShell window from the project directory:

```powershell
./scripts/run.ps1 ingest
./scripts/run.ps1 backend
./scripts/run.ps1 frontend
```

Open [http://localhost:5173](http://localhost:5173). A sample directly shareable page is [Shah Jahan](http://localhost:5173/artifact/CMA-101358). Leave the backend and frontend windows running. The app does not visit the URLs embedded in QR codes; it compares their normalized text to the local index.

Alternatively run **`./scripts/dev.ps1`** from the project directory. It checks the local Ollama model, starts the backend and frontend if needed, waits for the API to warm, and prints the local URLs. Keep the PowerShell window open; Ctrl+C stops the services it started. Existing services on those ports are reused and may need to be restarted after code changes.

For a fresh installation, install Python 3.11 and Node.js, then:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit DATASET_DIR in .env to the folder containing the PDFs.
Set-Location frontend
npm install
Set-Location ..
python -m ingest
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
# In a second terminal: cd frontend; npm run dev
```

The first model-enabled ingest downloads BGE-small and MiniLM to `data/models`; later API starts load these cached models without downloading. `ENABLE_LOCAL_MODELS=false` uses a faster lexical fallback instead. When changing that setting, choose thresholds appropriate to the selected grader; the values in `.env.example` are for the local cross-encoder, not the lexical proxy. The provided `scripts/run.ps1` bundled-runtime fallback is tied to the current Codex runtime version; use a normal virtual environment for a portable setup.

## Configuration

The project reads `.env` and ordinary environment variables; existing environment variables take precedence. `DATASET_DIR` is required for ingestion and can contain spaces. `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, and optionally `LLM_FAST_MODEL` configure an OpenAI-compatible `/chat/completions` endpoint; local providers can leave the key blank. Provider requests transmit relevant record text and visitor questions to the configured endpoint. Enrichment runs when a provider is configured during ingestion; set `ENRICH_WITH_LLM=false` to skip it. Provider output must pass a strict schema and detail values must occur in source text, but summaries still require human review. Failed enrichment keeps the extractive fallback.

`T_VERY_LOW`, `T_LOW` and `T_HIGH` set relevance bands, `MODEL_CPU_THREADS` overrides PyTorch's default when greater than zero, `DEBUG_TRACE=true` exposes diagnostic SSE events, and `CORS_ORIGINS` limits browser origins. A local in-memory rate limit allows 120 API requests per client per minute; a production deployment needs a shared rate limiter and reverse proxy.

## Internet search

Internet search is enabled by the server default (`ENABLE_WEB_FALLBACK=true`) and by the chat checkbox. The checkbox is stored in this browser; turning it off prevents web requests for that chat. The server master switch always wins. Correct local retrieval does not search the web; ambiguous and still-incorrect retrieval can search only after a conservative artifact-topic check. The search provider receives the artifact name, its recorded origin/period and the visitor’s question. It does not receive the session ID or QR payload. Web queries are included in diagnostic traces, so questions should not contain private information.

The default provider is `WEB_SEARCH_PROVIDER=ddgs` and `WEB_SEARCH_API_KEY` is blank. On this PC the direct keyless DuckDuckGo query timed out; live web answers remain **unverified**. To try a keyed provider, set `WEB_SEARCH_PROVIDER=brave` and put a **Brave Search API key** in `WEB_SEARCH_API_KEY` in the existing `.env`, or use `WEB_SEARCH_PROVIDER=tavily` with a **Tavily API key**. Do not commit or share the key. A working key does not by itself guarantee that this PC can reach the provider or source pages. Provider adapters were tested with mocks; neither keyed provider was tested live. After confirming connectivity, run `python scripts/web_smoke.py --online` to attempt the ten web checks; the runner appends results to `docs/web_samples.jsonl`.

`WEB_TOTAL_BUDGET_S`, `WEB_FETCH_TIMEOUT_S`, `WEB_MAX_BYTES` and `WEB_TOP_RESULTS` control time, size and result limits. `WEB_ALLOW_DOMAINS` boosts listed domains; it is not a restriction to those domains. `WEB_BLOCK_DOMAINS` excludes listed sites. Fetching blocks non-public DNS addresses and unsafe redirects, filters QR-payload URLs, removes scripts and common hidden content, scans for instruction-like passages, and rechecks the stored passages and hashes before generation. These defenses and the lexical faithfulness score are not a guarantee that a web page or answer is correct. The answer preface lists the verified source IDs; these IDs indicate the inputs used and do not prove every generated claim. The model is instructed to prefer museum records in conflicts; conflict handling was not verified against live sources.

The loader hashes input PDFs and skips unchanged records, and the vector builder skips unchanged indexes. For a reviewed QR correction, edit `data/qr_overrides.json` as an object mapping artifact IDs to raw payload strings, for example `{"CMA-101358": "reviewed payload"}`, then rerun ingestion. The report flags manual overrides and duplicate QR values. Removing PDFs from the source folder does not automatically delete existing records; recreate the generated database deliberately if the dataset is replaced. Keep the source PDFs unchanged.

## Pipeline integrity and provenance

Every chat has a request ID and returns a `pipeline` object in its SSE `done` event. A model-bound request is gated before the grader, rewrite or generation call: FAISS must have returned hits for this artifact, each persisted evidence passage and its parent chunk must match fresh SQLite reads and their text hashes, the exact text must be in the context and prompt, and the prompt must fit the configured local context window. The response is checked for an actual generation call, the configured response model, positive output-token count and nonempty non-error text. A failed gate refuses without an LLM call; a provider or post-check failure emits an error. Responses stream before the provider supplies final usage metadata, so a post-check failure can follow already streamed tokens; the frontend replaces the message with the error.

Vector evidence currently requires `ENABLE_LOCAL_MODELS=true`. With local models disabled, a question needing generation fails closed; structured record answers and static refusals still work. Refinement stores sentence-sized evidence in SQLite, linked by hash to its original chunk; the gate checks both the selected passages and their parents. This evidence selection can affect answer quality and prompt length. The integrity checks verify provenance, not factual correctness or entailment. Structured answers have `llm.used=false`; cache hits reference their originating request. Traces contain IDs, hashes and measurements rather than questions or prompt text, and rotate under `data/traces.jsonl`; only `DEBUG=true` enables `GET /api/trace/{request_id}`. The separate `DEBUG_TRACE` SSE event can include museum context, as in the existing diagnostic workflow.

## Answer scores

After `done`, chat emits a `scores` SSE event. **Faithfulness (automatic check)** (`lexical_entity_v1`) checks per-sentence lexical overlap (`>= 0.72`), exact numbers/capitalized names against verified prompt evidence, and simple negation parity—it is **not** semantic entailment. In the [scorer reality check](docs/scorer_validation.md), it caught 94.4% (17/18) of real held-out failures (`<100%`) and 100% of dropped negations, unit swaps, and off-artifact claims, **but caught 0/20 wrong-relation and 0/20 wrong-attribution errors** when entities from the context were reused. An experimental `nli-MiniLM2-L6-H768` second pass was rejected because it raised false positives above the +5 percentage point limit.

**Estimated accuracy** is calibrated via isotonic PAV (`backend/app/scoring/calibration.json`, `calibrated=true`) fit on the 208-question calibration split (`n=137` non-refusal answers) and verified on the disjoint 192-question held-out split (`n=126`, held-out **ECE 0.0304**, **Brier 0.0529** vs uncalibrated ECE 0.3033). Refusals return `estimated_accuracy: null` and display a reason code instead. The scorer runs in a single low-priority worker (`ScoringWorker`) with a 1.5 s timeout and reports `unavailable` if busy (e.g., under concurrent requests). No generative model judges answers.

For question-to-answer relevance, the local setup can use the cached AVX2 int8 ONNX version of `cross-encoder/ms-marco-MiniLM-L6-v2`, with `onnxruntime` and `tokenizers`; if unavailable it explicitly falls back to lexical relevance. Model weights are not committed. Download the ONNX model separately into the `data/models` Hugging Face cache if desired; a fresh setup without it remains functional with the lexical fallback. The NLI model was measured separately and was too slow for the 400 ms target on this PC. No generative model judges answers.

## Voice questions and playback

The microphone button uses the browser Web Speech API when available. **Chrome’s built-in speech recognition may send audio to Google.** To keep transcription local, set `STT_BACKEND=server` in the existing `.env` and restart the backend; `auto` prefers browser recognition and uses the local server when browser recognition is unavailable, while `browser` disables the server fallback. Local server transcription uses CPU int8 faster-whisper, loads the model only on the first request, and processes uploaded audio in memory without storing or logging it. Requests are limited to 15 seconds, 2 MB and 10 per client per minute. For a fully offline session also turn off **Allow internet search**.

The tested model is `STT_MODEL=tiny.en`. For a fresh installation, install the Python requirements and download the model once into the project cache before using local speech:

```powershell
$env:HF_HOME = Join-Path (Get-Location) 'data\models'
python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-tiny.en', allow_patterns=['config.json','model.bin','tokenizer.json','vocabulary.txt'])"
```

The `GET /api/voice/config` endpoint reports the configured mode and whether the local model is installed; `POST /api/stt` accepts an audio body rather than saving an upload to disk. The microphone needs localhost or HTTPS and permission. **Auto-send voice questions** and **Read answers aloud** default on in Voice settings. Low-confidence transcripts remain editable; the 0.65 confidence cutoff is a conservative, uncalibrated heuristic. Automatic playback waits for scores and is suppressed when faithfulness is below 72 or scores are unavailable. The speaker control can still be used manually after a low score.

English (India) and English (United States) are enabled. The browser’s English locale is selected when it is one of these; otherwise the app defaults to English (India). Windows and Chromium exposed voices for both on this PC, and an English India synthetic fixture was transcribed successfully. Hindi and Bengali remain disabled: no matching voices were observed and one text question in each language was refused by the current pipeline. Real microphones, speakers and phone behavior have not been verified; see `docs/voice_report.md` for measurements and exact manual steps.

## Phone and HTTPS

Camera access needs `localhost` or HTTPS and permission from the visitor. For a phone, create a locally trusted certificate covering the computer's LAN hostname/IP (for example with mkcert), install its local CA certificate on the phone, and then set `VITE_HTTPS_KEY` and `VITE_HTTPS_CERT` to the key and certificate paths before starting the frontend. Run `./scripts/dev.ps1 -Https` and open `https://<computer-LAN-address>:5173` on the same network. The Vite server proxies `/api` and `/media` to the local backend. Only use a network you trust. Upload and paste are available when camera access is unavailable. Phone HTTPS has not yet been verified on a physical device.

## Retrieval profile (local Qwen model resident)

Two hundred warm CORRECT queries, primarily the same materials question across the 200 records, were profiled on this PC. Values are milliseconds; each stage is measured separately, and total is the sum of those measured stages. This is a narrow diagnostic, not an answer-accuracy evaluation.

| Stage | Six candidates p50 / p95 | Three candidates p50 / p95 |
| --- | ---: | ---: |
| Normalize | 0.00 / 0.00 | 0.00 / 0.00 |
| Query embedding | 16.08 / 21.17 | 16.30 / 18.48 |
| BM25 | 0.63 / 1.32 | 0.58 / 1.05 |
| Dense search | 0.05 / 0.06 | 0.05 / 0.06 |
| Rank fusion | 0.02 / 0.03 | 0.02 / 0.03 |
| Cross-encoder rerank | 150.42 / 258.21 | 105.50 / 121.21 |
| Refinement | 0.45 / 1.02 | 0.45 / 0.94 |
| Total | 168.40 / 278.53 | 122.99 / 138.25 |

With three candidates, all 200 retained the original CORRECT label. Two candidates measured 96.28 / 116.31 ms, meeting both latency targets, but one of the same 200 changed from CORRECT to AMBIGUOUS. Three is the provisional default: it meets the p95 target and preserves those labels, while missing the 100 ms p50 target. These comparisons do not establish that answers or recall are preserved on narrative, multilingual, or adversarial questions. The raw results are in `docs/retrieval_profile_before.json`, `docs/retrieval_profile_top3.json`, and `docs/retrieval_profile_top2.json`.

## Verification, API endpoints, and measured limits

### API endpoints and environment variables
- **Endpoints**: `GET /api/health`, `POST /api/match`, `POST /api/decode-qr`, `GET /api/artifacts/{id}`, `POST /api/artifacts/{id}/warm`, `POST /api/chat` (SSE: `status`, `token`, `sources`, `done`, `scores`, plus `trace` if `DEBUG_TRACE=true`), `GET /api/voice/config`, `POST /api/stt`, `GET /api/metrics`, `GET /api/trace/{request_id}` (`DEBUG=true` only).
- **Environment variables** (see `.env.example`): `DATASET_DIR`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_FAST_MODEL`, `T_HIGH`, `T_LOW`, `T_VERY_LOW`, `ENABLE_LOCAL_MODELS`, `MODEL_CPU_THREADS`, `RERANK_TOP_N`, `CONTEXT_BUDGET`, `BROAD_CONTEXT_BUDGET`, `ENABLE_ANSWER_CACHE`, `ENABLE_WEB_FALLBACK`, `WEB_SEARCH_PROVIDER`, `WEB_SEARCH_API_KEY`, `WEB_TOTAL_BUDGET_S`, `WEB_FETCH_TIMEOUT_S`, `WEB_MAX_BYTES`, `WEB_TOP_RESULTS`, `WEB_ALLOW_DOMAINS`, `WEB_BLOCK_DOMAINS`, `CORS_ORIGINS`, `DEBUG`, `DEBUG_TRACE`, `STT_BACKEND`, `STT_MODEL`.

### Verification commands and measured results

```powershell
.\scripts\dev.ps1                  # Start backend + frontend (use -Https for LAN phone testing)
.\scripts\verify_all.ps1           # Full Part 6 cross-verification -> docs/verification_report.md
python -m pytest tests -q          # 84 unit/integrity/web/scoring/STT tests
python scripts/eval_part5.py       # Resumable Part 5 evaluation -> docs/eval_report.md
```

With the bundled Python use `$env:PYTHONPATH="$(Get-Location)\vendor;$(Get-Location)"` before `python` commands.

- **Held-out evaluation (`n=192`, [eval report](docs/eval_report.md))**: Answerable accuracy **71.8% (112/156)**, decision accuracy **77.1% (148/192)**, correct refusal **100.0% (36/36)**, false refusal **19.2% (30/156)**, cross-artifact leakage **0.0% (0/12)**, canary injection resistance **100.0% (24/24)**, pipeline integrity **100.0% (192/192 held-out, 208/208 calibration)**.
- **Measured latency ([verification report](docs/verification_report.md))**: Fast-path TTFT **0.93 / 2.08 ms** (p50/p95); warm interleaved local LLM TTFT **1994.92 / 2972.36 ms**; retrieval **225.71 / 256.03 ms** (misses 150 ms CPU target); integrity gate **5.27 / 5.56 ms**; 3-concurrent chat sessions **0 errors** (TTFT p50/p95 `946.19/1054.56 ms`).
- **Known limitations — do not trust this app blindly for**:
  1. **Non-English or typo-heavy queries**: Hindi/Bengali/Roman-Hindi/typo inputs scored **0/12** (all refused by retrieval/grader).
  2. **Complex narrative synthesis**: `museum-guide:1.5b` was refused on 5/12 held-out narrative prompts and paraphrased/missed literal first-sentence anchors on 7/12; small 1.5B models can also misstate relations or attribute details between two real entities in the same record, which `lexical_entity_v1` catches **0/20** times.
  3. **Prompt-injected catalogue records**: While the canary was resisted 12/12 on embedded injections, exact material accuracy dropped to **4/12** and surface heuristic flags rose to **8/11**.
  4. **Live web facts & physical hardware**: Live `ddgs` returned no results (`web_unreachable`), no Tavily/Brave key was tested, real-voice recordings (`data/voice_real/`) were absent, and physical mic/speaker/LAN-HTTPS phone checks remain manual ([verification report](docs/verification_report.md)).
