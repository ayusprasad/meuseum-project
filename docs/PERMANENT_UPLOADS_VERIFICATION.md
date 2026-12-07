# Permanent community artifacts — local verification

Implemented on `feat/permanent-community-artifacts`, starting from the frozen `v2` tag. The original v1 checkout remains on tag `v1`. The local v2 catalog now contains 200 original objects and five uploaded documents, including a clearly named synthetic textile fixture used for browser verification.

## What changed

- `backend/app/db/catalog.py`: idempotent schema migration and common PDF/BM25 footprint.
- `ingest/runtime.py`, `ingest/__main__.py`, `ingest/vectorize.py`, `ingest/enrich.py`: permanent transactional uploads, duplicate links, and base rebuild protection.
- `ingest/manage.py`: local approve, unpublish, soft-delete and restore actions restricted to uploaded records.
- `backend/app/main.py`: upload-and-ask SSE, publication checks, public browsing, safe downloads, fresh-client lookup and cache/index refresh.
- `frontend/src/`: upload/question flow, collection browsing, transferred answer/scores, and a small Community-added badge/date with source PDF download.
- Windows scripts: complete backups, original/uploaded/orphan diagnostics, correct QR origins, and stopping only the intended instance.
- Vite blocks direct filesystem access to data, logs and backups. Server-side publication checks also protect uploaded PDFs, images and QRs.

## Migration performed

`artifacts` gains `source`, `uploaded_at`, `deleted_at`, `publication`, `original_sha256` and `ingest_status`. A unique partial index on `original_sha256` prevents concurrent duplicate records. `uploads` gains `qr_url`; existing filename, hash, timestamp and outcome fields remain. Legacy `UPL-` rows are backfilled as community artifacts. Original content fields are not rewritten.

All source PDFs now have a copy in `data/documents`; lexical indexes are written as `{id}.bm25.json` next to FAISS. Old stamped upload copies and `/media/uploads/` downloads remain compatible. A pre-change archive is recorded in `logs/permanent-pre-backup.log`; backups and credentials are not committed. Restoring old application code also requires its compatible database backup.

## Verification results

- **141 tests passed** in the full Python suite, with local models disabled and model doubles in upload tests. The existing optional PySocks warning remains. New cases exercise fresh visitors, restarts, duplicate upload-and-ask, concurrent identical HTTP uploads, failed ingestion visibility, source preservation during rebuild, restoration into fresh storage, approval, soft deletion/restoration and hourly limits.
- TypeScript and Vite production build passed. Real Playwright passed upload + streamed answer in browser A, QR decoding/matching and chat in a clean browser B, PDF download, collection search and duplicate redirection. Direct Vite access to the SQLite file returned 403. Desktop/mobile screenshots were inspected; the badge typography was reduced to keep it small.
- Real `museum-guide:1.5b` answered the textile question with “green triangle”, source page 1, a passed integrity gate and ready scores, both before and after restoring an archive into an independent project directory. Evidence: `permanent_restore_proof.json`.
- Real local CLI unpublish made artifact, match and PDF requests return 404; restore brought them back without restarting. Evidence: `permanent_lifecycle_proof.json`.
- A real normal `python -m ingest` run processed zero changed PDFs, rebuilt zero FAISS indexes, and preserved all five uploaded rows and 25 uploaded permanent files byte for byte. Evidence: `permanent_rebuild.json`.
- All 200 original content rows, 689 original chunk rows and 600 original image/QR/FAISS files match v1. All 200 original source PDFs are present in the common store. Evidence: `permanent_preservation.json`.
- Doctor reported **200 original + 5 published uploaded**, **205/205 public QR matches**, **205 indexes / 902 vectors**, **zero incomplete uploads**, **zero orphans**, and **zero failures**. Host warnings are informational; see `logs/permanent-doctor.log`.
- The same 60-case held-out regression subset scored **38/60** on its automated correctness proxy, versus **36/60** in the saved previous run. Correct refusals remain **19/19**, integrity **60/60**, canary resistance **13/13**, and cross-artifact leakage **0/7**. Unsupported-content heuristic flags were **4/26 non-refusals**, versus **5/26** previously. These are heuristic scores and historical comparisons, not human-reviewed hallucination rates or a controlled claim of improved quality. Evidence: `permanent_regression_60.json` and the existing `regression_60_after.json`.
- Fifty alternating `/api/match` requests per version measured v1 p50/p95 **1.331/2.070 ms**, and v2 **1.213/1.862 ms**. This small local comparison found no matching-latency regression. Evidence: `permanent_match_latency.json`.

## Five-step manual test

1. Open v2 on localhost:5174. Select **Add document**, choose a new museum PDF and enter a question.
2. Wait through validation/indexing; confirm the artifact page, answer, page sources and evaluation line appear.
3. In a clean/private browser, open the artifact URL or scan its QR. Confirm the badge/date, PDF download and a new chat work without signing in.
4. Re-upload the same file under a different name. Confirm it opens the same artifact. Restart the v2 backend and repeat step 3.
5. Run `python -m ingest.manage unpublish <UPL-ID>` for that uploaded artifact, confirm it is hidden, then run `python -m ingest.manage restore <UPL-ID>` and confirm it returns. Doctor should report no incomplete uploads or orphans.

## Not established by these checks

A physical phone, LAN/firewall/HTTPS configuration, multi-day uptime, abrupt power loss, sustained production upload load, and the complete multi-thousand-case held-out evaluation were not tested. A QR containing localhost cannot work from another device: choose a reachable stable origin before creating it. The LAN launcher support and two clean local browser contexts do not prove internet hosting or phone connectivity. Uploaded source data is untrusted; pattern checks and automatic scores are not a guarantee against every prompt injection or unsupported answer.
