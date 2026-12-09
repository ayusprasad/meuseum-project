# Staff access and local dashboard

## What was added

The API treats an unsigned visitor as **AUDIENCE**. Visitors can scan, view exhibits, chat, leave thumbs feedback and send problem reports. **CURATOR** adds PDF documents and sees/manages their own uploads. **MANAGER** has those abilities plus account management, all uploaded documents, report inbox and a live MySQL dashboard (configuration options live in `.env`). Each `/api/` request passes the server role policy; state-changing requests from signed-in users also require CSRF. Existing RAG retrieval, thresholds and SSE answer behavior are unchanged.

MySQL migrations `004_access_dashboard.sql`, `005_dashboard_views.sql` and `006_artifact_type.sql` add accounts/sessions/audit, actor columns on Q&A/upload logs, anonymous scan events, reports and optional email outbox, settings, curator tasks, a dashboard catalog and read-only views. They are applied at startup when MySQL is available. Scan and report writes use the existing bounded Q&A writer and JSONL fallback. The dashboard uses MySQL aggregates; the live scan feed uses SSE. Visitor session IDs are salted hashes in MySQL; no IP or device ID is recorded. Report screenshots stay in ignored `data/report_screenshots/`.

The dashboard question box recognizes supported intents and executes only exact reviewed `SELECT` templates over an allowlist of views. It has no arbitrary SQL drafting or visitor-supplied SQL execution. Results show the SQL, parameters, date range and rows. A separate `museum_readonly@localhost` account must be provisioned once with `.\scripts\mysql_readonly_setup.ps1`; until then the web UI explains that this feature is unavailable. Questions it cannot map receive an explicit “cannot answer” response. SMTP is disabled unless explicitly configured; the outbox retries failures in the background.

## One-time setup and manual role check

Use a **PowerShell** terminal in `C:\Users\ayush\.codex\worktrees\museum-next\museum`. The normal actions after setup are all available in the browser.

1. Start the existing app: `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev.ps1 -Port 5174 -BackendPort 8001`. Check `Invoke-WebRequest http://127.0.0.1:8001/api/health -UseBasicParsing` in another terminal.
2. On this PC only, open `Start-Process http://localhost:5174/setup`; create the first **MANAGER** with a new password typed into the page. The page is unavailable once any account exists. If staff sign-in reports MySQL unavailable, check the local MySQL service and `.env` without exposing its credentials.
3. Manager: open `Start-Process http://localhost:5174/login`, sign in, check **Overview** (live counters, live scan feed, live Q&A feed), **Users**, **Reports** and **Documents**. Create a curator from **Users**, then sign out. Open the scanner as manager and confirm normal chat still works.
4. Curator: sign in with the curator password (if `PASSWORD_FORCE_CHANGE=true`, change it when prompted; otherwise `/change-password` lets any signed-in user update their password anytime). Open **Add document**, upload a relevant PDF, inspect per-file type/uniqueness result, open/download its QR PDF, and check **My uploads**. Confirm `/manager` is denied. On LAN, the upload requires manager approval before visitors see it.
5. Audience guest: use `Start-Process http://localhost:5174/`, upload/paste/scan a QR, open its artifact, ask a question, inspect the streamed answer/scores, then send a **Report a problem**. Confirm **Add document** and manager navigation are absent. A signed-in audience account is optional; `AUDIENCE_LOGIN_REQUIRED=false` keeps guest access open.
6. Manager: sign back in, confirm the visitor scan appears in the **live feed** and the report in **Reports**; update its status. Check the new document in **Documents** and approve/unpublish it. Use **Ask the dashboard** with “How many visitors today?” and compare the answer against the shown SQL result row. If it says the read-only account is unconfigured, run `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\mysql_readonly_setup.ps1` privately, enter the root password only at the hidden prompt, restart the app, and retry. Do not paste any password into chat or source code.
7. Confirm HTTP denial from a fresh shell: `Invoke-WebRequest http://127.0.0.1:8001/api/manager/dashboard -UseBasicParsing` should return 401; `Invoke-WebRequest http://127.0.0.1:8001/api/curator/uploads -UseBasicParsing` should return 401. A guest `GET /api/health` remains allowed. For a phone, stop the dev instance with `.\scripts\stop.ps1`, run `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\serve_lan.ps1`, then repeat guest scan/chat and staff access over the printed HTTPS URL on the same Wi-Fi. Physical phone reachability requires a second device and was not verified here.

## Verification

- Real HTTP role smoke checked bootstrap, login, generic wrong-password errors, lockout, session expiry, forced password change, CSRF, manager/curator route denial, report inbox, dashboard and logout. The temporary accounts were removed afterward. The first-manager setup is still available.
- A Playwright browser flow exercised manager login, curator PDF upload, guest QR scan/chat/report and manager upload/report/feed views. The scan event reached the manager’s SSE feed in 488 ms in the final run; the mobile and desktop screenshots were inspected in `docs/screenshots/`. Disposable PDF fixtures and reports were removed after the run.
- The 3-minute carry-over run used five concurrent clients: 225 requests, zero errors, p50 25.55 ms, p95 45.77 ms. Three simultaneous uploads all returned 200 as **EXACT_DUPLICATE**; this does not prove simultaneous creation of three new artifacts. See `access_carryover_soak.json`.
- A process kill after the first PDF move left SQLite `integrity_check=ok`, unchanged artifact count and no half-written row. Startup reconciliation removed the one orphan PDF. A simulated MySQL outage buffered an event and replayed it after reconnection. See `access_carryover_crash.json`.
- Held-out RAG results stayed 132/168 answerable, 156/192 decisions, 24/24 correct refusals, 0/12 wrong-attribution leakage and 24/24 canary resistance. The adversarial subset stayed 24/36 decisions. These use the same fixed IDs and source-aware scoring as the prior report; see `access_eval_metrics.json` and `access_eval_heldout.jsonl`.
- In a paired in-process structured-chat check (100 requests per mode, cache off), legacy p50/p95 was 16.630/28.799 ms and guest role policy was 16.240/24.766 ms. This checks the guest policy path, not generated-answer TTFT or physical LAN timing. See `access_latency.json`.

## Merge and local data

Do not run the merge until this branch is reviewed. From the main checkout:

```powershell
Set-Location 'C:\Users\ayush\Desktop\museum only dataset'
git status --short
git switch main
git merge --no-ff feat/lan-hosting
```

The merge carries code, SQL migrations, tests and docs. Copy or back up local ignored `.env`, `data/museum.db`, `data/vectors/`, `data/images/`, `data/qrs/`, `data/documents/`, `data/uploads/`, `data/models/` and any report screenshots separately as appropriate for that checkout. Never commit credentials, vector data, original/uploaded PDFs or screenshots. On the destination, run the MySQL setup helper privately if the read-only dashboard account is missing, then start the app so migrations and catalog sync run.

## Not verified

- The separate read-only MySQL account cannot be created or exercised in this checkout without a hidden root-password prompt. The manager dashboard itself, its predefined SQL planner, and read-only query formatting were verified with MySQL aggregates and a mocked read-only connection; the live **Ask the dashboard** route returns a clear 503 until one-time setup.
- SMTP delivery to an actual mail server and a physical phone over LAN HTTPS were not tested. SMTP retry was tested with a failing transport; reports remain in MySQL with SMTP off.
- Sustained upload load tested three simultaneous exact duplicates. Concurrent publication of three distinct new PDFs, abrupt machine power loss and generated-answer TTFT with staff roles were not measured.
