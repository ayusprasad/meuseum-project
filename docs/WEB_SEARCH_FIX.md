# Web search availability repair — 7 December 2026

The active v2 instance had no OpenAI key configured and used Wikipedia → DDGS. Its example User-Agent still contained “configure maintainer contact”; Wikipedia rejected requests with HTTP 403. The DuckDuckGo-only fallback returned no results on this connection.

The default User-Agent now identifies Museum Guide and supplies its project URL, following [Wikimedia's User-Agent policy](https://foundation.wikimedia.org/wiki/Policy%3AWikimedia_Foundation_User-Agent_Policy). The loader repairs the old placeholder while preserving a custom maintainer header. Search API requests and source-page fetching use the same identity. DDGS can use Bing and DuckDuckGo through `WEB_DDGS_BACKENDS`. The existing timeouts, URL restrictions, SSRF checks, source registry and integrity gates remain active. No OpenAI credential was copied, created or used.

The screenshot's uploaded record was explicitly fictional and contained sufficient structured fields. Exact generic overview questions such as “what this artifact is about” now return those stored fields through `structured_fast_path`; compound questions and instructions are excluded. The actual uploaded artifact answered that question with `web.used=false`, `llm.used=false`, integrity passed and ready scores.

Verification:

- Full suite: **146 passed**, with the existing optional PySocks warning. After isolating web fixtures from persisted live search caches, the affected web/live-pipeline tests also passed: **50 passed**.
- A fresh `/api/chat` request, with its disposable search cache invalidated, made **two Wikipedia API calls** and completed on `corrective_rag_web`. `web.used=true`, `cache_hit=false`, integrity passed and scores were ready. Evidence: `web_search_fix_proof.json`.
- This is an availability repair. The fresh web answer scored **50 faithfulness**, so its content still requires review. This test does not establish factual accuracy or repair the known web-answer quality limitation in `web_proof.md`.
- V2 was restarted at localhost:5174. Existing declined messages remain in conversation history; refresh the page and ask again to receive a new response.
