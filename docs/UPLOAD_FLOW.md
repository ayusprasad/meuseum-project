# Permanent community artifacts

The original 200 records retain their fields, passages, images, QRs and FAISS bytes. New records use `UPL-` identifiers in the same SQLite tables. They have `source=uploaded`, an upload date, the original content hash and a persisted publication status. No uploader identity, IP address, cookie or browser session is needed to open or chat about an artifact. Individual chat history remains local to each visitor.

```mermaid
flowchart LR
  A[Upload PDF + optional question] --> P[Complete API file in processing]
  B[Folder drop or add_docs.ps1] --> C
  C --> D[Stable-size watcher / API claim]
  P --> D
  D --> E[Signature, size, pages, text and duplicate checks]
  E -->|duplicate| X[Return existing artifact ID and link]
  E -->|invalid| R[rejected + reason.json]
  E -->|accepted| F[Fresh UPL ID + final QR page]
  F --> G[Temporary PDF, image, QR, FAISS and BM25]
  G --> H[SQLite transaction: artifact, chunks, evidence spans, upload audit]
  H --> I[Atomic publish + manifest update]
  I --> J[Published: available to every visitor]
  I --> Q[Optional pending admin approval]
  X --> K[Existing chat SSE with sources and scores]
  J --> K
```

Uploads are serialized with a process/file lock and a unique index on the original content SHA-256. Only the new document is embedded. Exact, normalized-text and embedding duplicates return the existing artifact. Re-uploading a stamped PDF resolves through its verified content rather than trusting an ID printed on a page. The existing CRAG stages, integrity gate, prompt defenses, sources and per-answer scores apply to community documents.

The common footprint is `data/museum.db` (`artifacts`, `chunks`, `evidence_spans`, `uploads`), `data/documents/{pdf}`, `data/images/{id}.webp`, `data/qrs/{id}.png`, and `data/vectors/{id}.faiss` plus `{id}.bm25.json`. Stamped uploads also retain a compatibility copy in `uploads/processed`. New clients can use the artifact URL, QR payload or plain artifact ID. The collection API/UI includes published uploads.

`POST /api/upload` keeps its per-file JSON response and adds existing-artifact links for duplicates. `POST /api/upload-and-ask` accepts `file`, `question` and optional `allow_web`; it emits existing `status` events for validating/checking_duplicates/indexing/ready, then the normal chat token/sources/done/scores stream. An unpublished, pending or still-indexing artifact never produces an answer.

The API accepts 1–10 PDFs per batch, up to `UPLOAD_MAX_MB` each (25 MB by default), with at most 10 files/minute and `UPLOAD_RATE_LIMIT_PER_HOUR` files/hour (default 30). Upload-and-ask accepts one PDF. `UPLOAD_ENABLED=true`, `UPLOAD_MAX_PAGES=40`, `UPLOAD_REQUIRE_ADMIN_APPROVAL=false`, and the word/relevance limits are configurable. Rate-limit state is short-lived and separate from artifact metadata. The watcher waits for a stable file size (`WATCH_INTERVAL_S`, default 2 seconds).

Use `GET /api/health` to see `uploaded_artifacts` and `upload_watcher_running`. `scripts/doctor.ps1` verifies each uploaded row, PDF, image, QR and FAISS index. `scripts/backup.ps1` pauses ingestion writers while staging SQLite and its files, including a custom upload directory; the archive stores uploads under `uploads/`. `scripts/restore.ps1` restores the data and copies uploads into the configured directory. Stop the guide before restoring. If an upload fails, inspect its adjacent `.reason.json` in `rejected/` and server logs. If the API is not running, use `python -m ingest.watch --once` to process queued files and start the API afterward to load them.

Doctor additionally checks BM25 files and flags orphan records/files. Normal `python -m ingest` updates only original records; enrichment is restricted to originals, and uploaded indexes are retained. Backups include the common document directory, all indexes and upload metadata. The startup migration copies legacy PDFs into the common store and creates missing lexical indexes without rebuilding original FAISS files.

Administrator commands are local CLI actions: `python -m ingest.manage approve|unpublish|delete|restore UPL-000001` (choose one action). They refuse original IDs. Unpublish/delete hides the row from browse, match, artifact, chat and media routes, clears answer caches, and keeps the files for reversal. Restore/approve makes it visible without restarting. The API watches catalog changes; uploaded-artifact requests also recheck publication in SQLite. Pending approval returns a friendly preparation status.

For other devices, configure a stable reachable `UPLOAD_QR_BASE_URL` before uploading. The launcher automatically selects its port and, in LAN mode, its LAN address when the configured origin is localhost. Localhost links only work on the same machine; existing printed/stamped QRs are not rewritten when the host changes.

## Database migration

Startup and ingestion idempotently add `source` (original/uploaded), `uploaded_at`, `deleted_at`, `publication` and `ingest_status` to `artifacts`, plus `original_sha256` with a unique index. The upload audit gains `qr_url`; filename, original SHA, timestamp, artifact ID and outcome remain persisted. Legacy `UPL-` records are backfilled as uploaded and published. Existing original content fields are preserved. Take a backup before rolling back to older code, because older positional SQL inserts do not understand the extended schema.

For an isolated run while another checkout occupies the default ports, use `scripts/dev.ps1 -Port 5174 -BackendPort 8001` and set `UPLOAD_QR_BASE_URL=http://localhost:5174`. Run `scripts/doctor.ps1 -BackendPort 8001 -FrontendPort 5174` and `scripts/add_docs.ps1 -Path <file-or-folder> -BackendPort 8001` for that instance. The upload test scripts are `scripts/e2e_upload.cjs` (mocked API) and `scripts/e2e_upload_live.cjs` (running backend; each run adds one test artifact).

The live UI test uses a synthetic PDF and is intended for an isolated data copy. Running it repeatedly against the same collection may trigger the near-duplicate check. Text-only PDFs are supported; scanned PDFs without extractable text are rejected. The relevance screen and prompt-instruction pattern screen are conservative heuristics. These checks complement the existing generation integrity gate; they do not prove that every possible malicious instruction or irrelevant PDF will be detected.
