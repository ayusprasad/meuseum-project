# OpenAI internet-search integration

## Status

Code prepared and tested with mocked OpenAI responses; **live OpenAI search is not activated or verified**. The secure OpenAI Platform setup and dashboard tools both returned `UNAUTHORIZED`, requiring the account owner to sign in again. No key pasted into chat was saved, used, printed or committed. Revoke that exposed key and complete secure setup with a replacement. The running app continues using its existing local generator and Wikipedia search.

## Behavior

- The backend reads `OPENAI_API_KEY`; it is never a frontend/Vite variable. `OPENAI_WEB_MODEL` defaults to `gpt-6.1-terra`, with an 18-second provider timeout configurable via `OPENAI_WEB_TIMEOUT_S`.
- When `WEB_SEARCH_PROVIDER=auto` and an OpenAI key is present, the search chain is OpenAI → Wikipedia → DDGS. Explicit `openai` selection uses the same chain; no key means keyless fallback without an OpenAI call.
- The existing CRAG/visitor-consent rules determine whether search runs. Record answers and off-topic questions retain their existing zero-search paths. Ollama remains the answer generator; this change adds OpenAI internet search rather than replacing local generation.
- `backend/app/rag/openai_search.py` calls the Responses API with the hosted `web_search` tool, required tool use, one maximum tool call, and `store=false`. The model must report a completed search. Official citation/source URLs are collected; generated prose is discarded.
- URLs are allowlist-checked and actual pages are fetched through existing public-IP pinning and SSRF guards. The source text then passes entity checking, reranking, refinement, hash registration, the pre-generation integrity gate, generation and per-answer scoring. No model-written search summary is treated as original source evidence.
- The active cloud-search budget includes time for fetching pages and is used for both AMBIGUOUS parallel retrieval and the search stage. Health output exposes provider, fallback chain, budget and a key-present boolean, never the key.
- OpenAI model/search requests are billable and send the artifact search topic to OpenAI. The existing visitor internet toggle and daily quota remain in force. `store=false` does not imply that all provider-side retention is disabled.

## Verification

- `pytest tests/test_openai_search.py tests/test_web_fallback.py -q`: **34 passed**, one existing optional urllib3 SOCKS dependency warning.
- TypeScript and Vite production build: **passed**.
- Tests cover request tool configuration, citation-only URL discovery, rejection of credential/private/blocked URLs, missing credentials, HTTP 401/429/500 failures, sanitized errors, incomplete search, health configuration, and the live `/api/chat` code path with test doubles. The latter verifies source URLs, scoring and integrity while consent/off-topic checks keep provider calls at zero.
- No actual OpenAI API request was made, and billing/model entitlement/real provider latency are unverified pending secure key setup. Existing local model scores do not establish web answer quality; see `web_proof.md`.

Implementation references: `backend/app/rag/openai_search.py`, `backend/app/rag/web_fallback.py`, `backend/app/config.py`, `backend/app/main.py`, `tests/test_openai_search.py`.

Official API references checked during implementation: [Web search](https://developers.openai.com/api/docs/guides/tools-web-search), [GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra).
