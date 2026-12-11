# Ask the dashboard: audit and reproduction

Audit scope: the `feat/lan-hosting` checkout, which contains the `/manager` page in the supplied screenshot. The separate Desktop `main` checkout is older and does not contain the manager dashboard route; no files in that checkout were changed.

## Current request flow

```mermaid
flowchart LR
  UI[ManagerPage.tsx /manager] -->|POST /api/manager/ask| API[FastAPI dashboard router]
  API --> AUTH[Manager role check]
  AUTH --> CATALOG[SQLite artifact facts + MySQL catalog fallback]
  CATALOG --> PLAN[Deterministic question planner]
  PLAN -->|approved statistics| RO[SELECT-only MySQL analytics views]
  PLAN -->|named object content| RAG[Offline artifact retrieval / structured record]
  PLAN -->|no supported match| UNSUP[Unsupported answer + examples]
  RO --> ANSWER[Template answer + SQL evidence]
  RAG --> ANSWER
  ANSWER --> AUDIT[Redacted dashboard question audit event]
```

`frontend/src/main.tsx` routes `/manager` to `frontend/src/ManagerPage.tsx`. That page submits JSON to `POST /api/manager/ask`. FastAPI mounts `backend/app/dashboard.py`; the route calls the manager authorization guard in `backend/app/access.py`. Statistics use SQLAlchemy Core statements against allow-listed views through the separate read-only engine. Artifact records and chunks live in `data/museum.db`; MySQL `artifact_catalog` currently contains only id, title, source and object type. The artifact identifiers in use are `CMA-*`, `WAM-*` and `UPL-*`; accession numbers are stored separately in each SQLite artifact's `details` JSON.

## Planner and supported question families

The deterministic planner in `backend/app/dashboard.py` supports visitor and scan counts, most/least scanned artifacts, top and per-artifact questions, failed questions, chatbot metrics, upload outcomes/details, and problem reports. A named non-statistical artifact question can use the existing offline structured-record/RAG route. The local LLM intent mapper is now behind `DASHBOARD_LLM_PLAN` and defaults off; it is only a plan proposer and cannot write SQL or supply result values. A question with no supported interpretation returns an unsupported response and examples.

Artifact dimensions are free text in `artifacts.details` (the `Dimensions` value), not numeric columns. Records, summaries, source PDF names and chunks are in SQLite. Manager activity counts are in MySQL views over `artifact_catalog`, `scan_events`, `qa_log`, uploads and reports.

## Reproduction and root cause

The exact text `which artifact is too long` was posted over HTTP to the real FastAPI route using a temporary Uvicorn listener and isolated SQLite test-double engines. The request returned HTTP 200 with `39 scan(s) from 25 unique visitor(s) (all-time to 2026-12-11)`. The app's configured local ports were not listening at the time; MySQL also failed to connect, so the isolated route reproduction seeded 39 scans and 25 session hashes rather than using visitor data.

Root cause: `_ask_plan` treated `artifact`/`exhibit` as scan-related vocabulary and `which` as a count cue. The generic scan-count branch therefore matched this size question. The committed fix removes artifact/entity words from the scan metric signal and requires scan/visit/view wording for scan rankings. An endpoint regression test now asserts that this question cannot return scan totals.

## Data counts and availability

| Source | Count | Evidence and limit |
| --- | ---: | --- |
| SQLite artifacts | 212 | Current read-only count in `data/museum.db` |
| SQLite text chunks | 719 | Current read-only count in `data/museum.db` |
| MySQL artifact catalog | 208 | Last verified snapshot recorded in `docs/PROGRESS.md` on 2026-12-09; not reachable during this audit |
| MySQL scans | 1,420 | Last verified snapshot recorded in `docs/PROGRESS.md` on 2026-12-09; current count unverified |
| MySQL questions | 637 | Last verified snapshot recorded in `docs/PROGRESS.md` on 2026-12-09; current count unverified |

The local web frontend/backend and MySQL were stopped during this audit. The HTTP reproduction used the real route and a temporary local server, but live credentials, current MySQL row counts, and a browser-session request against the user's LAN server remain unverified.
