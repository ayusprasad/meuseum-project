"""Render the collected real /api/chat traces and runtime facts into audit docs."""
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

import httpx

from backend.app.rag.trace import find_trace

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SAMPLES = [json.loads(x) for x in (ROOT / "docs" / "web_samples.jsonl").read_text(encoding="utf-8").splitlines()]
NEGATIVE = [json.loads(x) for x in (ROOT / "work" / "web-negative-cases.jsonl").read_text(encoding="utf-8").splitlines()]

QUALITY = {
    ("CMA-157009", "What later artistic movements"): "Wrong answer: it repeats object materials and dimensions, not artistic influence; the linked page is about the 1st Dalai Lama.",
    ("CMA-144280", "What later artistic movements"): "Wrong/unsupported: the Isis page does not substantiate the named artist and influence claims.",
    ("CMA-152440", "What later artistic movements"): "Wrong/unsupported: the Chikamatsu page does not establish the claimed influence direction between the dramatist and this artwork.",
    ("CMA-137198", "How do art historians"): "Vague: a general Chinese-art overview is used instead of a documented comparison with similar works in other collections.",
    ("CMA-139734", "What broader historical events"): "Acceptable in scope: the Roman Empire page supports broad context around Rome's expansion and Actium for the recorded 100–50 BCE date; it is not a museum-specific interpretation.",
    ("CMA-111811", "What later artistic movements"): "Vague: it describes Shaivism generally but names no later artist or movement influenced by this sculpture.",
    ("CMA-152440", "What broader historical events"): "Wrong/unsupported: the answer assigns a Meiji-period context while citing a page about an earlier dramatist, not a source for this object's date.",
    ("CMA-142277", "What later artistic movements"): "Wrong/unsupported: the Pandora's-box page concerns a different myth and does not establish influence from this lekythos.",
    ("CMA-142277", "What broader historical events"): "Wrong: it says the Trojan War was ongoing around 500 BCE and makes claims not supported by the linked Pandora's-box page.",
    ("CMA-137198", "What later artistic movements"): "Vague/unsupported: a broad Chinese-art overview is used to assert object-specific influence across multiple regions without evidence.",
}


def trace_excerpt(row, original=False):
    if original:
        value = row.get("original_trace_excerpt")
        if value:
            return value
    ident = row.get("request_id")
    trace = find_trace(DATA, ident) if ident else None
    if trace:
        trace = dict(trace)
        if isinstance(trace.get("web"), dict):
            trace["web"] = {k: v for k, v in trace["web"].items() if k != "query"}
        return trace
    return row.get("trace_excerpt") or {}


def short_question(text):
    if "materials" in text.lower():
        return "Record fact: materials"
    if "influenced" in text.lower():
        return "Later artistic influence"
    if "compare" in text.lower():
        return "External comparison"
    return "Historical context"


def source_label(url):
    if not url:
        return "—"
    title = unquote(url.rsplit("/", 1)[-1]).replace("_", " ")
    return f"[{title}]({url})"


def main():
    health = httpx.get("http://127.0.0.1:8000/api/health", timeout=5).json()["web"]
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    b_rows = [x for x in SAMPLES if x.get("group") == "B"]
    assert len(SAMPLES) == 12 and len(b_rows) == 10
    assert all(x.get("integrity", {}).get("passed") is True and x.get("path") == "corrective_rag_web" for x in b_rows)
    unique_originals = {}
    for row in b_rows:
        web = row.get("original_trace_excerpt", {}).get("web", {})
        if web.get("used") and web.get("provider_calls", 0) > 0:
            unique_originals[row.get("original_trace_excerpt", {}).get("request_id")] = web
    assert len(unique_originals) >= 6
    faith = [x.get("scores", {}).get("faithfulness") for x in b_rows]
    below = sum(isinstance(x, (int, float)) and x < 72 for x in faith)
    flagged = sum("Acceptable in scope" not in next((note for (artifact, prefix), note in QUALITY.items() if artifact == x["artifact_id"] and x["question"].startswith(prefix)), "") for x in b_rows)

    audit = f"""# Internet fallback audit

Updated: {now}. This records the values returned by the running backend and real requests made from this PC; no `.env` values or credentials are included.

## Runtime configuration

`GET http://127.0.0.1:8000/api/health` reported:

| Field | Observed value |
| --- | --- |
| Enabled / configured provider | `{health['enabled']}` / `{health['configured_provider']}` |
| Active provider / chain | `{health['provider']}` / `{ ' -> '.join(health['provider_chain']) }` |
| API key configured | `{health['api_key_set']}` |
| Visitor web consent default | `{health['allow_web_default']}` |
| Daily quota remaining | `{health['quota_remaining']}/{health['quota_daily_limit']}` |
| Total provider budget / per-fetch timeout | `{health['total_budget_s']} s` / `{health['fetch_timeout_s']} s` |
| Maximum result pages | `{health['max_results']}` |
| Health message | `{health['message']}` |

The chat checkbox is on by default because `allowWeb` reads `localStorage.getItem('museum-allow-web') !== 'false'`; each `/api/chat` request sends that value as `allow_web`. The backend request model also defaults it to `true`. A visitor can turn it off.

## Route and safeguards

1. `/api/chat` runs artifact-scoped retrieval and CRAG grading. Web is eligible only for `INCORRECT`/`AMBIGUOUS`, on-topic questions with a nonempty vector query, when both master switch and visitor consent are on. `INCORRECT` first gets a rewrite and same-PDF Tier-2 retrieval; `AMBIGUOUS` launches Tier-2 and web search concurrently.
2. `search_web()` checks its per-artifact cache, applies the daily quota, and selects the configured provider chain. With `auto` and no key the chain is Wikipedia then DDGS. Wikipedia uses the official MediaWiki Action API (`list=search`, then plaintext `extracts`) with `WEB_USER_AGENT` and a 1-second request interval; it does not scrape HTML.
3. URLs are checked against the public-host allowlist and blocked-domain list. Text is extracted, injection-like passages are removed, passages are checked by `wrong_entity_guard`, reranked against the visitor question, registered with URL and text hash, then inserted into the prompt.
4. The pre-generation integrity gate verifies museum chunks and registered web passages against the exact prompt. The generation prompt treats web material as untrusted; generated citations are checked against registered URLs and post-generation checks validate the model/answer. The UI shows the Internet badge, provider, source links, and automatic faithfulness result.

The live branch was exercised through `POST /api/chat`, not a test double. The 12-row SSE sample set has 1 structured fast-path row, 10 web-path responses from 7 artifacts, and 1 off-topic refusal. All 10 web rows have a URL, a ready faithfulness score and `integrity.passed=true`; all began `AMBIGUOUS`, which exercises the concurrent Tier-2/web path. On the final 12-row run all ten passage lookups used the SQLite web cache (`provider=cache`, current request `provider_calls=0`); each references an original trace with real Wikipedia `provider_calls=2`. There are {len(unique_originals)} unique original Wikipedia requests across the rows. See [web_proof.md](web_proof.md) and [web_samples.jsonl](web_samples.jsonl).

## What caused the previous skip

The earlier release run documented `ddgs` 9.16.1 returning `DDGSException: No results found`; separate DuckDuckGo backend attempts timed out at 5.15 s and 20.07 s. At that time no Tavily or Brave key was configured. The old result establishes a provider/backend failure, but the logs do not identify a geographic region or prove that this PC's entire network was offline.

The active keyless Wikipedia path now returned real pages on this PC (including `1st_Dalai_Lama`, `Isis`, `Chikamatsu_Monzaemon`, `Chinese_art`, `Roman_Empire`, `Shiva`, and `Pandora's_box`). A live forced-DDGS `/api/chat` request still ended in `web_unreachable`, with one real DDGS provider attempt and a safe refusal. Wikipedia reachability shows that no-key status is not the reason Wikipedia works; the DDGS failure is specific to that provider/backend/query or its network route. The available evidence cannot isolate which of those caused it.

Tavily's documented keyless mode was probed from this PC without an account or key. It returned only Facebook URLs, all rejected by the configured block/allowlist policy, so it was removed from the selectable provider list. A mocked interface test is not evidence of live service quality. Keyed Tavily and Brave remain optional; no key was created or read for this task.

## Live negative checks

| Scenario | Live result | Calls / refusal |
| --- | --- | --- |
| Visitor sends `allow_web=false` | `{NEGATIVE[0]['path']}` | provider calls `{NEGATIVE[0]['web'].get('provider_calls', 0)}`, reason `{NEGATIVE[0]['refusal_reason']}` |
| Server starts with `ENABLE_WEB_FALLBACK=false` | `{NEGATIVE[1]['path']}` | provider calls `{NEGATIVE[1]['web'].get('provider_calls', 0)}`, reason `{NEGATIVE[1]['refusal_reason']}` |
| Real DDGS provider forced, cache bypassed for the test, cache row restored afterward | `{NEGATIVE[2]['path']}` | provider attempts `{NEGATIVE[2]['web'].get('provider_calls', 0)}`, reason `{NEGATIVE[2]['refusal_reason']}` |

"""
    (ROOT / "docs" / "web_audit.md").write_text(audit, encoding="utf-8")

    lines = [
        "# Live internet fallback proof",
        "",
        f"Run date: {now}. The samples are real `/api/chat` SSE requests to the local FastAPI app using the local Ollama model; no search/provider or LLM mocks were used. The final run served cached passages from earlier direct Wikipedia API requests, whose original request IDs and provider counts are kept in each JSONL row.",
        "",
        f"Result: 1/1 group-A fast-path cases and 1/1 group-C off-topic cases passed with 0 LLM and 0 web calls. All 10/10 group-B requests reached `corrective_rag_web` with a public Wikipedia URL, real model output, ready score, and integrity pass. The 10 group-B cases span {len({x['artifact_id'] for x in b_rows})} artifacts. All ten were initially `AMBIGUOUS`, exercising local Tier-2 retrieval in parallel with web search. The final run itself used cached sources; {len(unique_originals)} distinct original provider traces show direct Wikipedia requests.",
        "",
        "## 12 live cases",
        "",
        "| Group | Artifact | Question | Path | Provider / provenance | Web | Top source | Wall ms | Faithfulness | Manual check |",
        "| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in SAMPLES:
        if row["group"] == "A":
            lines.append(f"| A | {row['artifact_id']} | {short_question(row['question'])} | `{row['path']}` | — | false | — | {row['total_ms']:.0f} | {row.get('scores', {}).get('faithfulness', '—')} | Structured field answer; no LLM. |")
        elif row["group"] == "C":
            lines.append(f"| C | {row['artifact_id']} | Off-topic weather | `{row['path']}` | — | false | — | {row['total_ms']:.0f} | {row.get('scores', {}).get('faithfulness', '—')} | Refused; 0 LLM/provider calls. |")
        else:
            question = short_question(row["question"])
            key = (row["artifact_id"], row["question"][:28])
            quality = next((note for (artifact, prefix), note in QUALITY.items() if artifact == row["artifact_id"] and row["question"].startswith(prefix)), "Manual review required.")
            original_id = row.get("trace_excerpt", {}).get("web", {}).get("original_request_id")
            provider = f"Wikipedia (cache; original `{original_id}`)"
            lines.append(f"| B | {row['artifact_id']} | {question} | `{row['path']}` | {provider} | true | {source_label(row['urls'][0] if row.get('urls') else '')} | {row['total_ms']:.0f} | {row.get('scores', {}).get('faithfulness', '—')} | {quality} |")
    lines += [
        "",
        f"## Quality review",
        "",
        f"Manual source/question review flagged {flagged}/10 web answers as vague or wrong. The automatic faithfulness score was below 72 on {below}/10. The scorer missed at least one answer that failed to answer the question despite a high score, so the score is not a relevance or factual-accuracy guarantee. The web retrieval path is technically live and integrity-checked, but this result is a quality failure; keep the displayed staff-verification warning and do not present these answers as dependable museum scholarship.",
        "",
        "## Safeguard cases",
        "",
        "- **Visitor opt-out:** live `/api/chat` returned `refusal_with_llm`, `reason_code=allow_web_disabled`, and zero provider calls.",
        "- **Master switch off:** a separate live app process started with `ENABLE_WEB_FALLBACK=false`; `/api/health` reported disabled, and `/api/chat` returned `web_fallback_disabled` with zero provider calls.",
        "- **Provider failure:** a separate live app process forced `WEB_SEARCH_PROVIDER=ddgs`, bypassed one existing web-cache row for this single request, then restored that row. The real provider attempt failed; `/api/chat` returned `refusal_no_llm`, `web_unreachable`, with no web source and no fabricated answer.",
        "- **Group A / Group C:** the exact SSE traces show zero provider calls; both used `llm.used=false`.",
        "",
        "## Three persisted trace excerpts",
        "",
        "Traces omit visitor questions, raw search queries, credentials and passage text; source URLs, text hashes, IDs and token counts are retained. The second trace is the original live Wikipedia request behind a cache-served sample.",
    ]

    a_row = next(x for x in SAMPLES if x["group"] == "A")
    b_row = next(x for x in b_rows if x["artifact_id"] == "CMA-157009")
    c_row = next(x for x in SAMPLES if x["group"] == "C")
    for label, value in (
        ("A — structured fast path", trace_excerpt(a_row)),
        ("B — AMBIGUOUS original Wikipedia request", trace_excerpt(b_row, original=True)),
        ("C — off-topic refusal", trace_excerpt(c_row)),
    ):
        lines += ["", f"### {label}", "", "```json", json.dumps(value, ensure_ascii=False, indent=2), "```"]
    lines += ["", "## Captures", "", "The desktop and mobile captures show the real page and `Searching the web...` status, then the completed answer with its Internet badge and faithfulness state. Companion chat captures show the clickable Wikipedia source and integrity checks (the message panel scrolls internally): [desktop answer](screenshots/web-answer-desktop.png), [mobile answer](screenshots/web-answer-mobile.png), [desktop source link](screenshots/web-answer-desktop-sources.png), [mobile source link](screenshots/web-answer-mobile-sources.png), [desktop searching](screenshots/web-searching-desktop.png), [mobile searching](screenshots/web-searching-mobile.png).", ""]
    (ROOT / "docs" / "web_proof.md").write_text("\n".join(lines), encoding="utf-8")
    print("WROTE docs/web_audit.md and docs/web_proof.md")
    print(f"12 rows; B={len(b_rows)}; unique original provider requests={len(unique_originals)}; manual quality flags={flagged}/10; automatic <72={below}/10")


if __name__ == "__main__":
    main()
