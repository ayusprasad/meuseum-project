# V2 verification — 7 December 2026

V2 runs from the separate `v2-dev` worktree. The frozen v1 checkout remains on tag `v1`, serving 200 artifacts at localhost:5173. The normal v2 developer launcher was verified on localhost:5174 with its API on 8001, its watcher active, and 203 artifacts (200 base plus three synthetic upload fixtures).

## Checks completed

- Final full Python suite: **133 passed in 56.75 seconds** (124 existing plus 9 upload tests), with `ENABLE_LOCAL_MODELS=false`; upload fixtures use model doubles. Real model smoke checks are listed separately below. The existing optional PySocks dependency warning remains. Upload tests cover final QR placement and unchanged original page text, hash and embedding duplicates, instruction-pattern rejection, corrupt files, rollback before and during publication, a batch containing a duplicate, immediate match/chat with sources, stable-file watching, concurrent writers, custom upload paths, and backup/restore of those paths.
- TypeScript and the Vite production build pass. Playwright passed the mocked upload flow, including multiple files, added/duplicate results, links, drag/drop and a mobile viewport. The real mobile flow uploaded a PDF through the API and opened its new artifact card. The screenshot in `docs/screenshots/v2-upload-mobile.png` was inspected.
- The real local BGE/FAISS watcher accepted new PDFs. One cold standalone import took **24.87 seconds**, including model startup and the stable-file wait. This is one observation, not p95 or a concurrent-load benchmark.
- A real Ollama answer from `UPL-000002` correctly identified thirteen tiny gold dots from the new PDF. Its path was `corrective_rag_local`, its source was page 1, integrity passed, and scores arrived with status `ready`. Evidence: `v2_runtime_checks.json`.
- Doctor passed with **203/203 QR matches, 203/203 indexes, 895 vectors and three complete uploads**. It reported **0 failures and 3 host warnings**: execution policy, Balanced power plan and battery operation.
- The Windows backup and a restore into a separate temporary project preserved three uploaded PDFs. The upload tests separately check the backed-up SQLite upload audit and custom-directory restoration.
- All **200 original artifact rows, 689 original chunk rows, 200 manifest entries and 600 original media/index files** match v1. Three original structured answers also match. Evidence: `v2_preservation.json` and `v2_runtime_checks.json`.

## Limits of this verification

A sequential 30-request comparison measured `/api/match` p50/p95 **2.702/3.804 ms for v1** and **3.066/7.422 ms for v2**. It confirms working matching at this scale, but does not establish the absence of a latency regression. The full held-out answer evaluation, sustained concurrent upload load and abrupt power-loss recovery were not tested. Transaction rollback was tested using injected exceptions. Existing record/index equality is stronger evidence of data preservation than of model-output repeatability.

## Try it in five steps

1. Open localhost:5174 and choose **Add document** (or start this worktree with `scripts/dev.ps1 -Port 5174 -BackendPort 8001`).
2. Select a new museum-related PDF and choose **Add documents**.
3. Open its artifact card, download the stamped PDF and confirm its last page has a QR.
4. Ask a question answered by that PDF; check its sources and evaluation line.
5. Upload the same PDF again, confirm a duplicate result, then run `scripts/doctor.ps1 -BackendPort 8001 -FrontendPort 5174`.
