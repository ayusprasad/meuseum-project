# Museum Guide presentation fact check

This docs-only deck uses the existing working-tree sources below. No tests, evals, benchmarks or new runtime measurements were run for this presentation. Existing app changes from the preceding task were preserved and excluded from this presentation commit.

The UI name **Museum Guide** is used; the README title is Museum Artifact Guide. Audience and problem statements describe the intended product use, not survey findings. Future scope is proposed work, not shipped capability.

## Slide-by-slide claims and sources

### 1. Museum Guide

- [README.md](../../README.md)
- [frontend/src/main.tsx](../../frontend/src/main.tsx)
- [frontend/src/ScanPage.tsx](../../frontend/src/ScanPage.tsx)

### 2. The problem

- [README.md](../../README.md)
- [docs/eval_report.md](../../docs/eval_report.md)

### 3. Who it serves

- [README.md](../../README.md)
- [frontend/src/ArtifactPage.tsx](../../frontend/src/ArtifactPage.tsx)
- [frontend/src/voice.tsx](../../frontend/src/voice.tsx)
- [ingest/__main__.py](../../ingest/__main__.py)

### 4. From object to conversation

- [frontend/src/ScanPage.tsx](../../frontend/src/ScanPage.tsx)
- [frontend/src/ArtifactPage.tsx](../../frontend/src/ArtifactPage.tsx)
- [docs/screenshots/camera-idle-desktop.png](../../docs/screenshots/camera-idle-desktop.png)
- [docs/screenshots/final/artifact-light-1366x768.png](../../docs/screenshots/final/artifact-light-1366x768.png)

### 5. Technology stack

- [frontend/pnpm-lock.yaml](../../frontend/pnpm-lock.yaml)
- [requirements.lock](../../requirements.lock)
- [backend/app/rag/local_models.py](../../backend/app/rag/local_models.py)
- [docs/eval_report.md](../../docs/eval_report.md)
- [backend/app/voice/stt.py](../../backend/app/voice/stt.py)

### 6. Browser and backend pipeline

- [backend/app/main.py](../../backend/app/main.py)
- [frontend/src/ArtifactPage.tsx](../../frontend/src/ArtifactPage.tsx)
- [README.md](../../README.md)

### 7. Offline ingestion pipeline

- [ingest/__main__.py](../../ingest/__main__.py)
- [ingest/enrich.py](../../ingest/enrich.py)
- [ingest/vectorize.py](../../ingest/vectorize.py)
- [backend/app/rag/retrieve.py](../../backend/app/rag/retrieve.py)

### 8. Corrective RAG

- [backend/app/main.py](../../backend/app/main.py)
- [backend/app/rag/crag.py](../../backend/app/rag/crag.py)
- [backend/app/rag/grade.py](../../backend/app/rag/grade.py)
- [backend/app/rag/context.py](../../backend/app/rag/context.py)
- [backend/app/rag/web_fallback.py](../../backend/app/rag/web_fallback.py)
- [backend/app/rag/integrity.py](../../backend/app/rag/integrity.py)

### 9. Pipeline steps: ingestion

- [ingest/__main__.py](../../ingest/__main__.py)
- [ingest/enrich.py](../../ingest/enrich.py)
- [ingest/vectorize.py](../../ingest/vectorize.py)
- [backend/app/rag/retrieve.py](../../backend/app/rag/retrieve.py)

### 10. Pipeline steps: runtime and CRAG

- [backend/app/main.py](../../backend/app/main.py)
- [backend/app/rag/structured.py](../../backend/app/rag/structured.py)
- [backend/app/rag/local_models.py](../../backend/app/rag/local_models.py)
- [backend/app/rag/crag.py](../../backend/app/rag/crag.py)
- [backend/app/rag/context.py](../../backend/app/rag/context.py)
- [backend/app/rag/integrity.py](../../backend/app/rag/integrity.py)
- [backend/app/rag/generate.py](../../backend/app/rag/generate.py)
- [backend/app/scoring/scorer.py](../../backend/app/scoring/scorer.py)

### 11. Trust features and visitor tools

- [README.md](../../README.md)
- [backend/app/rag/integrity.py](../../backend/app/rag/integrity.py)
- [backend/app/scoring/scorer.py](../../backend/app/scoring/scorer.py)
- [backend/app/rag/web_fallback.py](../../backend/app/rag/web_fallback.py)
- [frontend/src/ScanPage.tsx](../../frontend/src/ScanPage.tsx)
- [frontend/src/voice.tsx](../../frontend/src/voice.tsx)
- [docs/verification_report.md](../../docs/verification_report.md)
- [docs/web_proof.md](../../docs/web_proof.md)

### 12. Results, limitations and next steps

- [docs/eval_report.md](../../docs/eval_report.md)
- [docs/verification_report.md](../../docs/verification_report.md)
- [docs/local_llm.md](../../docs/local_llm.md)
- [docs/web_proof.md](../../docs/web_proof.md)

## Exact figures and package versions

| Claim | Source |
| --- | --- |
| React 18.3.1; React Router 6.30.6; Vite 5.4.21; TypeScript 5.9.3; jsQR 1.4.0; Playwright 1.65.2 | `frontend/pnpm-lock.yaml` |
| FastAPI 0.165.0; Uvicorn 0.55.0; zxing-cpp 3.2.0.post1; python-pptx 1.0.2 | `requirements.lock` |
| BAAI/bge-small-en-v1.5; cross-encoder/ms-marco-MiniLM-L-6-v2 | `backend/app/rag/local_models.py` constants and `docs/eval_report.md` execution mode |
| Ollama museum-guide:1.5b; faster-whisper tiny.en | `docs/eval_report.md`; `backend/app/voice/stt.py`; `docs/verification_report.md` |
| Answerable 112/156 = 71.8%, Wilson 95% CI 64.3–78.3% | `docs/eval_report.md`, Overall summary |
| Decision 148/192 = 77.1%, Wilson 95% CI 70.6–82.5% | `docs/eval_report.md`, Overall summary |
| Correct refusal 36/36 = 100%, Wilson 95% CI 90.4–100% | `docs/eval_report.md`, Overall summary |
| Integrity 192/192 = 100%; false refusal 30/156 = 19.2% | `docs/eval_report.md`, Overall summary |
| Warm TTFT n=30, p50/p95 1994.92/2972.36 ms; gate n=30, 5.27/5.56 ms | `docs/verification_report.md`, Latency summary; `docs/local_llm.md`, Interleaved Part 1 re-measurement |
| Manual web review: 9/10 vague or wrong; cached sources have original Wikipedia request provenance | `docs/web_proof.md`, opening and Quality review |
| Local CPU-class PC qualifier | `docs/local_llm.md`, hardware table: Intel Core i5-12500H, integrated graphics; local measurement scopes |
| Two-line summary in journey | `frontend/src/ArtifactPage.tsx`; `ingest/enrich.py` short-summary handling; layout can wrap differently by viewport |

## Scope and limitations

- Held-out quality figures were measured with web fallback and answer caching disabled; do not apply them to web answers.
- Quality labels are deterministic heuristics, not expert adjudication. The faithfulness scorer is a lexical/entity check, not semantic entailment.
- The warm latency sample has 30 interleaved generated pairs, shared hardware and model-cache effects. It is not production performance or proof of no regression.
- The newer `docs/web_proof.md` supersedes older live-web SKIPPED notes in evaluation/verification reports only for its separate 12-case live proof. Its final ten web requests used cached passages; original traces document real provider requests.
- No multilingual support is claimed. Real webcam LED, phone camera, mic and speaker checks remain unverified in the existing reports.
- BM25 is constructed from stored chunks during retrieval (`backend/app/rag/retrieve.py`), rather than persisted as a separate ingest-time index.
- Native editable tables, text, shapes and connectors are used; the two UI captures are existing screenshots.
- Palette comes from the dark theme in `frontend/src/style.css`: #18231e, #202e27, #e7ebdf, #e59b7e. Georgia and Calibri follow the requested presentation design.
- Diagram source: `backend/app/main.py` orchestrates REST/SSE and the CRAG branches; `rag/context.py` selects verified sentences; `rag/integrity.py` gates generation; `scoring/scorer.py` supplies scores.
- Security and refusal controls reduce risk; this deck makes no claim that they eliminate hallucinations or every attack.

## Visual review

PowerPoint COM exported the 12-slide deck once to PDF and PNGs. Visually checked all 12 slides in the single `contact-sheet.png`: readable hierarchy, native diagrams and tables, no visible text clipping or unintended overlap. No problem-slide zoom or repair pass was needed.
