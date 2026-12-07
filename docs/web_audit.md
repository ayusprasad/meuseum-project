# Internet fallback audit

Updated: 2026-12-07 09:44 India Standard Time. This records the values returned by the running backend and real requests made from this PC; no `.env` values or credentials are included.

## Runtime configuration

`GET http://127.0.0.1:8000/api/health` reported:

| Field | Observed value |
| --- | --- |
| Enabled / configured provider | `True` / `auto` |
| Active provider / chain | `wikipedia` / `wikipedia -> ddgs` |
| API key configured | `False` |
| Visitor web consent default | `True` |
| Daily quota remaining | `52/80` |
| Total provider budget / per-fetch timeout | `5.0 s` / `3.0 s` |
| Maximum result pages | `5` |
| Health message | `No API key set - using Wikipedia (keyless)` |

The chat checkbox is on by default because `allowWeb` reads `localStorage.getItem('museum-allow-web') !== 'false'`; each `/api/chat` request sends that value as `allow_web`. The backend request model also defaults it to `true`. A visitor can turn it off.

## Route and safeguards

1. `/api/chat` runs artifact-scoped retrieval and CRAG grading. Web is eligible only for `INCORRECT`/`AMBIGUOUS`, on-topic questions with a nonempty vector query, when both master switch and visitor consent are on. `INCORRECT` first gets a rewrite and same-PDF Tier-2 retrieval; `AMBIGUOUS` launches Tier-2 and web search concurrently.
2. `search_web()` checks its per-artifact cache, applies the daily quota, and selects the configured provider chain. With `auto` and no key the chain is Wikipedia then DDGS. Wikipedia uses the official MediaWiki Action API (`list=search`, then plaintext `extracts`) with `WEB_USER_AGENT` and a 1-second request interval; it does not scrape HTML.
3. URLs are checked against the public-host allowlist and blocked-domain list. Text is extracted, injection-like passages are removed, passages are checked by `wrong_entity_guard`, reranked against the visitor question, registered with URL and text hash, then inserted into the prompt.
4. The pre-generation integrity gate verifies museum chunks and registered web passages against the exact prompt. The generation prompt treats web material as untrusted; generated citations are checked against registered URLs and post-generation checks validate the model/answer. The UI shows the Internet badge, provider, source links, and automatic faithfulness result.

The live branch was exercised through `POST /api/chat`, not a test double. The 12-row SSE sample set has 1 structured fast-path row, 10 web-path responses from 7 artifacts, and 1 off-topic refusal. All 10 web rows have a URL, a ready faithfulness score and `integrity.passed=true`; all began `AMBIGUOUS`, which exercises the concurrent Tier-2/web path. On the final 12-row run all ten passage lookups used the SQLite web cache (`provider=cache`, current request `provider_calls=0`); each references an original trace with real Wikipedia `provider_calls=2`. There are 7 unique original Wikipedia requests across the rows. See [web_proof.md](web_proof.md) and [web_samples.jsonl](web_samples.jsonl).

## What caused the previous skip

The earlier release run documented `ddgs` 9.16.1 returning `DDGSException: No results found`; separate DuckDuckGo backend attempts timed out at 5.15 s and 20.07 s. At that time no Tavily or Brave key was configured. The old result establishes a provider/backend failure, but the logs do not identify a geographic region or prove that this PC's entire network was offline.

The active keyless Wikipedia path now returned real pages on this PC (including `1st_Dalai_Lama`, `Isis`, `Chikamatsu_Monzaemon`, `Chinese_art`, `Roman_Empire`, `Shiva`, and `Pandora's_box`). A live forced-DDGS `/api/chat` request still ended in `web_unreachable`, with one real DDGS provider attempt and a safe refusal. Wikipedia reachability shows that no-key status is not the reason Wikipedia works; the DDGS failure is specific to that provider/backend/query or its network route. The available evidence cannot isolate which of those caused it.

Tavily's documented keyless mode was probed from this PC without an account or key. It returned only Facebook URLs, all rejected by the configured block/allowlist policy, so it was removed from the selectable provider list. A mocked interface test is not evidence of live service quality. Keyed Tavily and Brave remain optional; no key was created or read for this task.

## Live negative checks

| Scenario | Live result | Calls / refusal |
| --- | --- | --- |
| Visitor sends `allow_web=false` | `refusal_with_llm` | provider calls `0`, reason `allow_web_disabled` |
| Server starts with `ENABLE_WEB_FALLBACK=false` | `refusal_with_llm` | provider calls `0`, reason `web_fallback_disabled` |
| Real DDGS provider forced, cache bypassed for the test, cache row restored afterward | `refusal_no_llm` | provider attempts `1`, reason `web_unreachable` |

