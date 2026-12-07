# Runtime PDF uploads (v2)

The original 200 collection records and their FAISS indexes remain unchanged. New records use `UPL-000001`, `UPL-000002`, and so on. Both the API and folder watcher call `ingest_new_document` in `ingest/runtime.py`; the API registers successful uploads in its live match, artifact and chat indexes.

```mermaid
flowchart LR
  A[UI multi-file upload] --> P[Complete API file in processing]
  B[Folder drop or add_docs.ps1] --> C
  C --> D[Stable-size watcher / API claim]
  P --> D
  D --> E[Signature, size, pages, text and duplicate checks]
  E -->|invalid or duplicate| R[rejected + reason.json]
  E -->|accepted| F[Fresh UPL ID + final QR page]
  F --> G[Temporary PDF, image, QR and FAISS]
  G --> H[SQLite transaction: artifact, chunks, evidence spans, upload audit]
  H --> I[Atomic publish + manifest update]
  I --> J[Live match, artifact and chat registration]
```

Uploads are serialized with a process and file lock. Only the new document is embedded; existing indexes are read, not rebuilt. Accepted originals are identified by their SHA-256 hash before stamping. A stamped PDF is rejected on re-ingest. Near duplicates use normalized text and embedding similarity; `DUP_SIM_THRESHOLD` controls the latter. The PDF text is treated as untrusted source data for chat and the existing generation integrity gate still applies.

The API accepts 1–10 PDFs per request, up to `UPLOAD_MAX_MB` each (25 MB by default), and rate limits to 10 files per client per minute. `UPLOAD_MAX_PAGES` defaults to 40; `UPLOAD_MIN_WORDS` and `UPLOAD_RELEVANCE_TERMS` control the simple relevance screen. The watcher polls `data/uploads/incoming/` and processes only files whose size remains stable for one interval (`WATCH_INTERVAL_S`, default 2 seconds). For an alternate storage location, set `UPLOAD_DIR` in `.env`.

Use `GET /api/health` to see `uploaded_artifacts` and `upload_watcher_running`. `scripts/doctor.ps1` verifies each uploaded row, PDF, image, QR and FAISS index. `scripts/backup.ps1` pauses ingestion writers while staging SQLite and its files, including a custom upload directory; the archive stores uploads under `uploads/`. `scripts/restore.ps1` restores the data and copies uploads into the configured directory. Stop the guide before restoring. If an upload fails, inspect its adjacent `.reason.json` in `rejected/` and server logs. If the API is not running, use `python -m ingest.watch --once` to process queued files and start the API afterward to load them.

For an isolated run while another checkout occupies the default ports, use `scripts/dev.ps1 -Port 5174 -BackendPort 8001` and set `UPLOAD_QR_BASE_URL=http://localhost:5174`. Run `scripts/doctor.ps1 -BackendPort 8001 -FrontendPort 5174` and `scripts/add_docs.ps1 -Path <file-or-folder> -BackendPort 8001` for that instance. The upload test scripts are `scripts/e2e_upload.cjs` (mocked API) and `scripts/e2e_upload_live.cjs` (running backend; each run adds one test artifact).

The live UI test uses a synthetic PDF and is intended for an isolated data copy. Running it repeatedly against the same collection may trigger the near-duplicate check. Text-only PDFs are supported; scanned PDFs without extractable text are rejected. The relevance screen and prompt-instruction pattern screen are conservative heuristics. These checks complement the existing generation integrity gate; they do not prove that every possible malicious instruction or irrelevant PDF will be detected.
