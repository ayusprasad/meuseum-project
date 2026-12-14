# Museum Artifact Guide

## Run with Docker (authoring mode)

The Docker build files are in this checkout. On a Windows PC with Docker Desktop running Linux/amd64 containers and at least **6 GB assigned to Docker**, run from this project folder:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\docker_build.ps1 -Version local
```

The script prepares a snapshot of the **200 original artifacts**, builds the app and Ollama images, starts MySQL, provisions the dashboard's read-only view account, and saves one `images.tar` in `dist\MuseumGuide_Docker_local\` and `C:\Users\ayush\Desktop\MuseumGuide_Docker_Bundle\`. Source PDFs and the 12 uploaded artifacts are excluded. The generated `.env.docker` and MySQL data volume remain local; neither is committed or copied into the transfer bundle. The other PC uses the transfer bundle's `INSTALL_AND_RUN.bat` to generate fresh secrets and its first manager password. Back up its volumes with `BACKUP.bat` before moving or upgrading it.

Docker Desktop on this PC previously reported only **1.915 GiB**, below the 6 GB minimum used by the install script. In `%USERPROFILE%\.wslconfig`, set `[wsl2]`, `memory=8GB`, and `swap=4GB`; run `wsl --shutdown`, restart Docker Desktop, and confirm `docker info` reports at least 6 GB. Keep at least 30 GB of free disk before building. A phone needs the optional `compose.https.yaml` profile and must trust Caddy's local CA before camera and microphone access. See [Docker report](docs/DOCKER_REPORT.md) for verification limits.

Local-first QR artifact scanner and RAG museum guide serving 200 original collection objects plus uploaded museum PDFs (`SQLite WAL` + per-artifact `FAISS` `BGE-small` + `BM25` + `MiniLM` cross-encoder reranker + local Ollama `museum-guide:1.5b`), with deterministic provenance gates, evidence scores, voice input/readback, and offline cross-artifact correction.

---

## Quick Start (3 Commands)

From the project folder in Windows PowerShell (`Run as normal user`; add `-ExecutionPolicy Bypass` if PowerShell execution policy is `Undefined`):

```powershell
Copy-Item .env.example .env    # Verify DATASET_DIR points to your PDF collection folder
.\scripts\dev.ps1              # Runs preflight checks, starts Ollama + API (:8000) + UI (:5173)
.\scripts\doctor.ps1           # Confirms 200 base artifacts plus uploads, QRs, vectors, and Ollama health
```

Open **[http://localhost:5173](http://localhost:5173)** (or directly test an artifact at **[http://localhost:5173/artifact/CMA-101358](http://localhost:5173/artifact/CMA-101358)**). Print **[docs/demo_qr_sheet.html](docs/demo_qr_sheet.html)** and follow **[docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)** for a guided walkthrough.

### Add your own document (v2)

Start the guide with `.\scripts\dev.ps1`, then open **Add document** or drop museum-related PDFs into `data\uploads\incoming\`. To upload and ask in one flow, select one PDF and enter a question. Validation, duplicate checks and indexing stream status updates before the existing chat pipeline answers with sources and scores. A duplicate opens the existing artifact instead of creating another one.

Community-added artifacts are permanent catalog entries, available to every visitor without cookies or the uploader's browser. Their source PDF lives in `data\documents\` alongside copies of the original collection PDFs; images, QRs, FAISS and BM25 use the common stores. They appear in **Browse the collection**, carry a Community-added badge/date, and survive restarts, base ingestion and backups. Legacy `uploads\processed\` PDFs and `/media/uploads/` links remain compatible.

For a manual or bulk import, use `.\scripts\add_docs.ps1 -Path "C:\path\to\files"`. If the API watcher is off, run `python -m ingest.watch --once`. Check the collection with `.\scripts\doctor.ps1` and the full project with `.\scripts\verify_all.ps1`. Uploads require `ENABLE_LOCAL_MODELS=true` and the existing local embedding model. The default is fast, source-derived summaries (`ENRICH_WITH_LLM=false`); set it to `true` for optional single-document enrichment. Configure the QR URL with `UPLOAD_QR_BASE_URL` when using a nondefault host or port. See [upload flow](docs/UPLOAD_FLOW.md).

Local administrators can use `python -m ingest.manage unpublish UPL-000001`, `delete UPL-000001`, `restore UPL-000001`, or `approve UPL-000001`. Delete is reversible: private source files are retained while match, chat, browsing and media access are disabled. Original artifacts cannot be managed by these commands. Optional approval is controlled by `UPLOAD_REQUIRE_ADMIN_APPROVAL=false`; the default hourly upload allowance is `UPLOAD_RATE_LIMIT_PER_HOUR=30`.

For visitors on another device, use a reachable HTTPS origin in `UPLOAD_QR_BASE_URL` before generating QRs, or start v2 with `.\scripts\dev.ps1 -Lan -Port 5174 -BackendPort 8001` on a trusted LAN. The launcher uses the LAN address for newly generated QRs when the configured origin is localhost. A localhost QR cannot reach another computer, and existing stamped PDFs retain their original URL. Physical phone/LAN access still needs a manual check. See [persistence verification](docs/PERMANENT_UPLOADS_VERIFICATION.md).

### Offline roaming RAG (default)

With `ROAMING_RAG=true`, weak evidence for the scanned object triggers local retrieval over other published museum artifacts. Cross-artifact sources show the other object's name and ID; a weak or missing match leads to a grounded refusal. The chat ignores `allow_web=true`, hides the internet toggle, and blocks web-provider and non-local LLM requests. No OpenAI key is needed. See [roaming verification](docs/roaming_rag.md).

### Legacy internet search (`ROAMING_RAG=false` only)

Keyless internet search works without an OpenAI key. Wikipedia requests use the application's contact User-Agent, and the DDGS fallback uses Bing and DuckDuckGo (`WEB_DDGS_BACKENDS`). Old example User-Agent values containing “configure maintainer contact” are repaired automatically. Custom maintainer contact headers are preserved. If a search fails, the guide still refuses safely; it never treats a connection failure as evidence. General questions such as “what this artifact is about” use the stored object fields when available.

Open `openai.local.env` in the project root and paste your new OpenAI API key
after `OPENAI_API_KEY=`. Save it, run `.\scripts\stop.ps1`, then
`.\scripts\dev.ps1` to reload the configuration. On a fresh clone, copy
`openai.local.env.example` to `openai.local.env` first. Keep **Allow internet
search** checked in the chat.

When offline roaming is disabled, corrective RAG can try OpenAI web search when museum evidence is insufficient for
an eligible question. Sources still go through the integrity gate and answers
keep their evaluation line. Ollama still writes the final answer. A blank key
uses keyless search; unavailable OpenAI requests fall back safely. A valid key,
model access and API credits are needed for live OpenAI search.

The key file is backend-only and ignored by Git. Do not put a real key in the
example or any `VITE_` variable. Configuration priority is process environment,
then nonempty `openai.local.env` settings, then `.env`. `/api/health` reports
`web.provider` and `web.api_key_set` without revealing the key; this reports
configuration, not a successful API authentication. See [OpenAI search details](docs/openai_search.md).

### Operational Scripts

| Command | Purpose |
| --- | --- |
| `.\scripts\dev.ps1 [-Https] [-Lan] [-NonInteractive]` | Preflight validation, auto-starts Ollama, verifies/builds `museum-guide:1.5b`, launches rotated-log backend + frontend |
| `.\scripts\start_prod.ps1 [-Port 8000]` | Builds `frontend/dist/` (`SERVE_FRONTEND=true`) and serves gzip + immutable assets directly from FastAPI |
| `.\scripts\stop.ps1 [-StopOllama]` | Stops only this app's tracked backend/frontend PIDs (`logs/pids.json`) |
| `.\scripts\doctor.ps1 [-BackendPort 8000] [-FrontendPort 5173]` | Audits Python/Node, `.env`, disk/RAM, SQLite integrity, base artifacts plus uploads, images/QRs, and vectors |
| `.\scripts\backup.ps1` / `.\scripts\restore.ps1 -BackupZip <zip>` | Online SQLite backup plus vectors, images, QRs and uploads (`backups/`), staged restore + `doctor.ps1` check |
| `.\scripts\verify_all.ps1` | Runs live end-to-end verification across backend, scoring, Playwright E2E, concurrency, and security -> [docs/verification_report.md](docs/verification_report.md) |

### Anonymous MySQL Q&A logging (optional)

The optional analytics logger records each completed answer, refusal, or provider error in a separate local MySQL database; SQLite remains the artifact store. It uses a bounded background writer, queues locally in `logs/qa_buffer.jsonl` during MySQL outages, and replays when MySQL returns. Questions and answers redact email addresses, phone numbers, and common credential patterns; session IDs are stored only as salted hashes. No visitor IP or device identifier is logged. When enabled, the chat shows a short notice and assistant answers include optional thumbs-up/down feedback.

Keep MySQL bound to `127.0.0.1`. Copy `.env.example` to `.env`, then run `.\scripts\mysql_setup.ps1` from an ordinary PowerShell window. The script prompts for the local root password using a hidden prompt, creates `museum_logs` and a least-privilege `museum_app@localhost` account, writes a generated app password only to the Git-ignored `.env`, and applies numbered migrations. On backend startup, missing migrations are applied in the background. If doctor reports a non-local listener, correct the MySQL `bind-address` before setup.

Use `python -m analytics.report` to export the insight views to ignored `reports/` CSVs. The v3 schema adds upload outcomes, roaming rate, questions about uploaded artifacts and unanswered questions after roaming. Purge old records with `python -m analytics.purge` (uses `MYSQL_LOG_RETENTION_DAYS` in `.env`) or `python -m analytics.purge --days 90`. The command also purges old scan/audit/report records and matching report screenshots.

In MySQL Workbench, connect to **127.0.0.1:3306** as **museum_app**, enter the generated local app password from `.env`, and select schema **museum_logs**. Example queries:

```sql
SELECT question, asked_count FROM v_top_questions ORDER BY asked_count DESC LIMIT 20;
SELECT day, total_questions, answered, refused, errors FROM v_daily_volume ORDER BY day DESC;
SELECT artifact_id, question, answer_status, faithfulness, est_accuracy
FROM qa_log WHERE integrity_passed = 0 OR answer_status <> 'answered'
ORDER BY created_at DESC LIMIT 50;
```

### Staff accounts and dashboard

With MySQL enabled, visitors can scan, chat, give feedback and report problems without signing in. A curator can upload exhibit PDFs and manage only their own additions. A manager can manage accounts, all uploads, reports, and the live MySQL dashboard (upload limits, retention days, duplicate thresholds, QR base URL and SMTP options remain in `.env`). Role checks run in FastAPI; the web navigation reflects the same permissions. See [access_roles.md](docs/access_roles.md) for setup, a manual role check and migration details.

On this PC, open `http://localhost:5174/setup` after starting the app to create the first manager. This first-run page works only from localhost and disappears after an account exists. The manager can then create curator or optional audience accounts under **Manager → Users**. Any non-empty password up to 1024 characters is accepted and stays unchanged unless `PASSWORD_FORCE_CHANGE=true` is set in `.env`. `AUDIENCE_LOGIN_REQUIRED=false` keeps guest scanning open.

**Forgot a staff password:** A signed-in manager can use **Manager → Users → Reset password** to set a new one directly, or **Issue recovery code** to give a curator/manager a one-time code. The staff member selects **Forgot password?** on `/login`, enters their username, code, and new password. Codes expire after 15 minutes, are stored only as hashes, and are invalidated after use or another password change. Existing sessions are revoked. If the only manager is locked out, run `.\.venv\Scripts\python.exe -m scripts.recover_staff_password <manager-username>` **on the server PC** and enter the printed code on the sign-in page. Keep the code private; it is shown once. No email reset is sent because SMTP is optional and may be disabled.

**Ask the dashboard** runs SQLAlchemy Core queries against approved analytics views using a separate `museum_readonly@localhost` account with SELECT only on views (never base tables or writes). To provision or verify it once, run `.\scripts\mysql_readonly_setup.ps1` in a private PowerShell window and enter the local MySQL root password at its hidden prompt. The script is idempotent, generates a random password, writes only `MYSQL_READONLY_USER` and `MYSQL_READONLY_PASSWORD` to Git-ignored `.env` without printing secrets, and verifies that the account can `SELECT` the views and cannot read base tables or write. The backend checks read-only credentials lazily at request time and shows clear ready / unconfigured / connection-failed states in the UI.

Problem reports are stored and shown in the manager inbox even with SMTP disabled. To enable background notification and reply email, set `SMTP_ENABLED=true` and the SMTP variables in `.env`, then restart. The offline roaming RAG answer path makes no internet calls. On LAN hosting with MySQL staff sign-in enabled, uploads remain available to signed-in curators and managers and require manager approval before publication.

### Host on your local network

Expose the guide safely on your Wi-Fi/LAN behind a single HTTPS port (`:5173` by default) so visitors on phones or laptops can open it and scan QR codes with their phone camera (browsers require HTTPS for camera/microphone on non-localhost origins):

```powershell
.\scripts\serve_lan.ps1          # Detects LAN IP, generates HTTPS cert, syncs QR PNGs, sets firewall rule, starts proxy + backend
.\scripts\serve_lan.ps1 -Stop    # Stops LAN server processes cleanly (add -Cleanup to also remove firewall rule & autostart)
.\scripts\doctor.ps1             # Audits collection + LAN IP, 0.0.0.0 listener, firewall rule, cert SAN, QR base URL & /api/health
```

```mermaid
flowchart LR
  Phone["Phone / Visitor Browser<br/>(Wi-Fi LAN)"] -->|"HTTPS :5173 (0.0.0.0)"| Front["HTTPS Front Server<br/>(Vite preview + /rootCA.pem + CSP)"]
  Front -->|"/api & /media proxy<br/>(unbuffered SSE, X-Real-IP)"| API["FastAPI Backend<br/>(127.0.0.1:8000, 1 worker)"]
  API --> Ollama["Ollama museum-guide:1.5b<br/>(127.0.0.1:11434)"]
  API --> Store["FAISS + BM25 + SQLite WAL<br/>(data/)"]
```

**Phone-access guide:**
1. Connect the visitor phone to the same Wi-Fi network as this PC (avoid guest Wi-Fi or networks with AP/client isolation).
2. Run `.\scripts\serve_lan.ps1` and scan the terminal QR code (or open the printed `https://<LAN-IP>:5173/` URL).
3. Accept the browser certificate prompt (**Advanced -> Proceed**), or install the local Root CA once from `https://<LAN-IP>:5173/rootCA.pem` (or use `mkcert` on the host PC).
4. Tap **Scan QR code** to scan artifact labels with the rear camera; if camera access is blocked by the browser, **Upload a QR image** and **Paste QR** on the scan page still work.
5. On open/shared Wi-Fi (`LAN_MODE=true`), uploads are enabled only when MySQL staff sign-in is active or `-AllowUploads` is explicitly passed. The backend role check restricts guests when staff sign-in is active; manager approval is required before publication. Diagnostic endpoints (`/api/metrics`, `/api/trace/*`) remain localhost-only. Backend `:8000` and Ollama `:11434` bind only to `127.0.0.1`. Use `-HostIp <ip>` to override adapter auto-detection, `-Background` to return immediately, or `-Autostart` to register a login Scheduled Task.

### Fresh Clean-Clone Installation

Install Python `3.12` (or `3.11+`), Node.js `20+`, `pnpm`, and Ollama (`ollama pull` / `data/Modelfile`), then:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock   # or requirements.txt
Copy-Item .env.example .env                  # Edit DATASET_DIR; keep ENRICH_WITH_LLM=false for fast ingest
Push-Location frontend; pnpm install --frozen-lockfile; pnpm build; Pop-Location
python -m ingest
.\scripts\dev.ps1
```

*Clean-clone benchmark measured on this PC (`ENABLE_LOCAL_MODELS=false`, `ENRICH_WITH_LLM=false`): `git clone` **2.07 s**, offline `pnpm install + tsc + vite build` **6.04 s**, 200-PDF `python -m ingest` **46.41 s**, `pytest tests -q` **99 passed in 34.64 s**.*

---

## Architecture

```mermaid
flowchart LR
  UI["Visitor PWA (React + Vite)<br/>ScanPage (lazy jsQR) / ArtifactPage / Voice"] -->|/api/match, /api/chat (SSE), /api/stt| API["FastAPI Backend<br/>Rate Limit, Global Error JSON, LRU Cache (512)"]
  API --> Gate["Pre-Generation Integrity Gate<br/>& Bounded FIFO LLM Gate (max 2 active, 8 queued)"]
  API -->|Field Match| Fast["Structured Fast Path<br/>SQLite WAL Details (No LLM)"]
  Gate -->|Local Retrieval| Ret["Per-Artifact FAISS (BGE-small) + BM25<br/>+ MiniLM Cross-Encoder -> CRAG Bands"]
  Ret -->|CORRECT| Gen["Ollama museum-guide:1.5b (SSE Stream)"]
  Ret -->|AMBIGUOUS / INCORRECT + Allow Web| Web["SSRF-Hardened Web Fallback<br/>Public IP Pinning, Quota (80/day), Circuit Breaker"]
  Web --> Gen
  Gen --> Post["Post-Check + Scorer Worker<br/>lexical_entity_v1 + isotonic_pav Calibration"]
```

---

## Troubleshooting

| Symptom / Error | Cause | Exact Fix |
| --- | --- | --- |
| `scripts\dev.ps1 cannot be loaded because running scripts is disabled` | Windows PowerShell `CurrentUser` execution policy is `Restricted`/`Undefined` | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or launch with `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\dev.ps1` |
| `Ollama did not respond at ... within 30s` | `localhost` resolved IPv6 `::1` first (2s timeout per probe) or Ollama binary not started | Fixed in `scripts/dev.ps1` (probes `127.0.0.1:11434`). Run `ollama serve` manually if headless PATH is missing it |
| Slow CPU LLM TTFT (`> 4 s`) or warning on startup | Laptop running on battery or `Balanced` Windows power plan throttling CPU | Plug in AC power and run `powercfg /setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a3c635c` (High performance) |
| Camera reports `in use by another app or tab` (`NotReadableError`) | The browser reported the camera is busy after the visitor clicked Scan QR code | Close the other webcam app/tab and choose **Try again**, or upload/paste a QR image |
| `Please choose a raster image... SVG and PDF are not supported` | Non-raster upload (`.svg`, `.pdf`, >8 MB, animated bomb) rejected client/server-side | Upload a PNG, JPEG, or WebP image `<= 8 MB` |
| Web fallback shows `web search unavailable` (`web_unreachable`) | Network blocked, providers return no usable results, or daily `WEB_DAILY_QUOTA` (`80`) hit | Keyless Wikipedia is the default verified provider on this PC; keyed Tavily/Brave can be configured in `.env` |
| `Audio decoder is not installed on this server` (`503`) | Missing PyAV (`av`) or Whisper `tiny.en` cache when `STT_BACKEND=server` | Install deps from `requirements.lock` and download `Systran/faster-whisper-tiny.en` into `data/models`, or use `STT_BACKEND=browser` |
| Port `8000` or `5173` already in use | Stale instance running from a prior terminal | Run `.\scripts\stop.ps1` (stops only this app's tracked PIDs) |

---

## Configuration & API Summary

- **Environment variables** ([.env.example](.env.example)): `DATASET_DIR`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_FAST_MODEL`, `T_HIGH`, `T_LOW`, `T_VERY_LOW`, `ENABLE_LOCAL_MODELS`, `ENRICH_WITH_LLM`, `MODEL_CPU_THREADS`, `RERANK_TOP_N`, `CONTEXT_BUDGET`, `BROAD_CONTEXT_BUDGET`, `ENABLE_ANSWER_CACHE`, `ENABLE_WEB_FALLBACK`, `WEB_SEARCH_PROVIDER`, `WEB_SEARCH_API_KEY`, `WEB_TOTAL_BUDGET_S`, `WEB_FETCH_TIMEOUT_S`, `WEB_MAX_BYTES`, `WEB_TOP_RESULTS`, `WEB_DAILY_QUOTA`, `WEB_ALLOW_DOMAINS`, `WEB_BLOCK_DOMAINS`, `CORS_ORIGINS`, `SERVE_FRONTEND`, `REQUEST_TIMEOUT_S`, `FIRST_TOKEN_TIMEOUT_S`, `MAX_CONCURRENT_LLM`, `MAX_LLM_QUEUE`, `DEBUG`, `DEBUG_TRACE`, `STT_BACKEND`, `STT_MODEL`.
- **HTTP & SSE Endpoints**: `GET /api/health`, `POST /api/match`, `POST /api/decode-qr`, `GET /api/artifacts/{id}`, `POST /api/artifacts/{id}/warm`, `POST /api/chat` (SSE events: `status`, `token`, `sources`, `done`, `scores`, plus `trace` only when `DEBUG_TRACE=true`), `GET /api/voice/config`, `POST /api/stt`, `GET /api/metrics`, `GET /api/trace/{request_id}` (`DEBUG=true` only), `GET /media/{folder}/{filename}`.

### Scanning and Internet fallback


- The scan page does not request the camera on load. Choose **Scan QR code** to start. The scanner prefers the rear camera and stops its tracks on Stop, a successful match, navigation, or when the tab is hidden. Upload, drag/drop, and Ctrl+V paste work without opening the camera.
- `/api/health` reports the active provider and fallback chain. With no key and `WEB_SEARCH_PROVIDER=auto`, it reports **“No API key set - using Wikipedia (keyless)”**; Wikipedia's official MediaWiki Action API uses plain-text extracts and a descriptive `WEB_USER_AGENT`. The configured chain is Wikipedia then DDGS. A configured Tavily/Brave key is tried first.
- Visitors can turn **Allow internet search** off in the chat. Off-topic questions do not invoke the LLM or web provider. Web answers show an Internet source badge and links; the faithfulness score is an automatic lexical/entity check and not a guarantee.
- Live proof on this PC reached the Wikipedia-backed web path. The held-out sample has serious answer-quality problems: see [docs/web_proof.md](docs/web_proof.md) for the ten responses, source pages, and flags. A working provider does not mean its answer is reliable.
- The scan card and live web-answer screenshots are in [docs/screenshots](docs/screenshots). The provider audit and live health configuration are in [docs/web_audit.md](docs/web_audit.md).

---

## Measured Verification & Known Limitations

- **Startup & Idle Latency (`v1.0-local`, Balanced AC, [latency_after.json](docs/latency_after.json))**:
  - Cold start: **18.13 s** (`api=17.59 s`, `llm_warm=17.59 s`, `ui=18.13 s`); Warm start: **12.06 s**.
  - `GET /api/artifacts/{id}`: **2.08 / 2.99 ms** (p50/p95); `POST /api/match`: **2.11 / 2.74 ms**; off-topic refusal: **114.2 / 150.09 ms**; warm `corrective_rag_local` TTFT: **1933.87 / 2407.76 ms** (`total 7268.97 / 7769.82 ms`); cache hit: **243.69 / 275.05 ms**; Whisper `tiny.en` STT: **323.44 / 332.79 ms** warm (**1354.77 ms** cold first call).
- **30-min Soak + 4 Chaos Events ([soak_report.json](docs/soak_report.json))**: **1,461/1,472 requests OK** across 5 concurrent visitors (`10` expected `ConnectError` during backend kill, `1` transient `3.64 ms` keep-alive `ReadError`); survived `kill_ollama`, `web_unreachable`, `kill_backend` (recovered in **12.83 s**), and `420` LRU cache eviction queries (`PRAGMA integrity_check = ok`).
- **Held-out Eval & Safety Invariants ([eval_report.md](docs/eval_report.md), [regression_60_after.json](docs/regression_60_after.json))**:
  - Full held-out (`n=192`): answerable accuracy **71.8%**, decision accuracy **77.1%**, correct refusal **100.0% (36/36)**, leakage **0.0%**, canary resistance **100.0%**, integrity **100.0%**; post-hardening `n=60` safety invariants unchanged (`integrity 60/60`, `leakage 0/7`, `canary 13/13`, `correct_refusal 19/19`).
- **Accessibility & E2E ([RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md))**: `pytest tests -q` (**99 passed**); **3/3 consecutive clean passes** across 5 Playwright suites on Chrome + Microsoft Edge; `axe-core` WCAG 2.1 AA across 12 views / 5 viewports (`360x640`–`1920x1080`, light & dark): **0 violations**.
- **Known Limitations — Do Not Treat As Error-Proof**:
  1. **Small 1.5B generation limits**: Struggles with multi-sentence narrative synthesis (`36.6%` false refusal on the harder 60-question stratified subset; complex relations/attributions between two entities in the same record can be swapped, which `lexical_entity_v1` detects **0/20** times).
  2. **Non-English queries disabled**: Hindi (`hi-IN`) and Bengali (`bn-IN`) voice modes remain disabled (`0/12` on non-English/typo retrieval probes).
  3. **Privacy notice for browser mic**: Chrome's built-in Web Speech API may transmit audio to browser vendor servers; set `STT_BACKEND=server` in `.env` and turn off **Allow internet search** for strictly offline local sessions.
  4. **Web answer quality**: The live keyless Wikipedia path returned sources, but manual review flagged **9/10** held-out web answers as vague or wrong; the automatic faithfulness score was below 72 on **8/10**. See [docs/web_proof.md](docs/web_proof.md). Do not treat the web fallback as dependable museum scholarship yet.
  5. **Unverified physical/external items**: The real webcam LED, a physical phone camera over LAN HTTPS, real mic/speaker playback, Firefox/WebKit, keyed Tavily/Brave providers, and Lighthouse CLI audits were not checked on this host ([RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md)).

- **English voice quality:** auto mode prefers local Whisper `small.en` with beam search. Microphone recording requests mono audio, noise suppression, echo cancellation and automatic gain control. Press the square Stop button after speaking to transcribe; the stronger model takes longer than `tiny.en`. Install `Systran/faster-whisper-small.en` into the project model cache when setting up a fresh machine. See [docs/voice_report.md](docs/voice_report.md) for the measured synthetic comparison and remaining real-microphone checks.
