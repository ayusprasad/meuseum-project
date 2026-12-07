# OpenAI internet-search integration

## Status

The code supports a dedicated, ignored `openai.local.env` file in the project root. Paste a replacement key after `OPENAI_API_KEY=` there and restart the app with `scripts/stop.ps1` followed by `scripts/dev.ps1`. Keep the chat's **Allow internet search** toggle on. On a fresh clone, copy `openai.local.env.example` to `openai.local.env` first. No Codex account reconnection is needed for this local-file method.

The local file starts with a blank key; **live OpenAI authentication/search remains unverified** until a valid key, model access and API credits are supplied. No key pasted into chat was saved, used, printed or committed. The earlier Platform connector setup was unavailable; this file-based configuration does not depend on that connector.

Process environment values take priority over nonempty local-file values, which take priority over `.env`. A blank local key preserves a key already configured in `.env`. Only `OPENAI_API_KEY`, `OPENAI_WEB_MODEL`, `OPENAI_WEB_TIMEOUT_S`, `WEB_SEARCH_PROVIDER`, and `ENABLE_WEB_FALLBACK` are accepted from the dedicated file. Windows BOM/CRLF, quoted keys and trailing comments are supported. Git ignores the real file and its backup copies; Vite explicitly denies serving it. Never put a key in the example file or a `VITE_` variable.

## Behavior

- The backend reads `OPENAI_API_KEY`; it is never a frontend/Vite variable. `OPENAI_WEB_MODEL` defaults to `gpt-6.1-terra`, with an 18-second provider timeout configurable via `OPENAI_WEB_TIMEOUT_S`.
- When `WEB_SEARCH_PROVIDER=auto` and an OpenAI key is present, the search chain is OpenAI → Wikipedia → DDGS. Explicit `openai` selection uses the same chain; no key means keyless fallback without an OpenAI call.
- The existing CRAG/visitor-consent rules determine whether search runs. Record answers and off-topic questions retain their existing zero-search paths. Ollama remains the answer generator; this change adds OpenAI internet search rather than replacing local generation.
- `backend/app/rag/openai_search.py` calls the Responses API with the hosted `web_search` tool, required tool use, one maximum tool call, and `store=false`. The model must report a completed search. Official citation/source URLs are collected; generated prose is discarded.
- URLs are allowlist-checked and actual pages are fetched through existing public-IP pinning and SSRF guards. The source text then passes entity checking, reranking, refinement, hash registration, the pre-generation integrity gate, generation and per-answer scoring. No model-written search summary is treated as original source evidence.
- The active cloud-search budget includes time for fetching pages and is used for both AMBIGUOUS parallel retrieval and the search stage. Health output exposes provider, fallback chain, budget and a key-present boolean, never the key.
- OpenAI model/search requests are billable and send the artifact search topic to OpenAI. The existing visitor internet toggle and daily quota remain in force. `store=false` does not imply that all provider-side retention is disabled.

## Verification

- Full `pytest tests -q` with `ENABLE_LOCAL_MODELS=false`: **124 passed**, one existing optional urllib3 SOCKS dependency warning. Log: `work/api-key-file-tests.log` (local only).
- TypeScript and Vite production build: **passed**.
- Real Vite HTTP request for `openai.local.env` via `/@fs`: **403 forbidden**, including with the project root explicitly allowed. Git ignore checks passed for the key file and a backup; the empty example remains trackable. Configuration check with the blank local file passed and selected Wikipedia without an OpenAI call.
- Local-file tests cover Windows BOM/CRLF, quotes/comments, empty and malformed entries, environment precedence, restricted keys and real config-module loading. The `/api/chat` success test reads a temporary local key file and exercises the real OpenAI request/parser with an HTTP test double; endpoint failure tests cover 401/429/500 and timeouts without key/error-body disclosure.
- Tests cover request tool configuration, citation-only URL discovery, rejection of credential/private/blocked URLs, missing credentials, HTTP 401/429/500 failures, sanitized errors, incomplete search, health configuration, and the live `/api/chat` code path with test doubles. The latter verifies source URLs, scoring and integrity while consent/off-topic checks keep provider calls at zero.
- No actual OpenAI API request was made, and billing/model entitlement/real provider latency are unverified pending local key setup. Existing local model scores do not establish web answer quality; see `web_proof.md`.

Implementation references: `backend/app/rag/openai_search.py`, `backend/app/rag/web_fallback.py`, `backend/app/config.py`, `backend/app/main.py`, `tests/test_openai_search.py`.

Official API references checked during implementation: [Web search](https://developers.openai.com/api/docs/guides/tools-web-search), [GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra).
