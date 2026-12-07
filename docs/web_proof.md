# Live internet fallback proof

Run date: 2026-12-07 09:44 India Standard Time. The samples are real `/api/chat` SSE requests to the local FastAPI app using the local Ollama model; no search/provider or LLM mocks were used. The final run served cached passages from earlier direct Wikipedia API requests, whose original request IDs and provider counts are kept in each JSONL row.

Result: 1/1 group-A fast-path cases and 1/1 group-C off-topic cases passed with 0 LLM and 0 web calls. All 10/10 group-B requests reached `corrective_rag_web` with a public Wikipedia URL, real model output, ready score, and integrity pass. The 10 group-B cases span 7 artifacts. All ten were initially `AMBIGUOUS`, exercising local Tier-2 retrieval in parallel with web search. The final run itself used cached sources; 7 distinct original provider traces show direct Wikipedia requests.

## 12 live cases

| Group | Artifact | Question | Path | Provider / provenance | Web | Top source | Wall ms | Faithfulness | Manual check |
| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- |
| A | CMA-101358 | Record fact: materials | `structured_fast_path` | — | false | — | 16 | 100 | Structured field answer; no LLM. |
| B | CMA-157009 | Later artistic influence | `corrective_rag_web` | Wikipedia (cache; original `fc4d2feff744476291d53379087fa286`) | true | [1st Dalai Lama](https://en.wikipedia.org/wiki/1st_Dalai_Lama) | 9433 | 100 | Wrong answer: it repeats object materials and dimensions, not artistic influence; the linked page is about the 1st Dalai Lama. |
| B | CMA-144280 | Later artistic influence | `corrective_rag_web` | Wikipedia (cache; original `66ce3467b8d342daba9ec7d0ed18f44b`) | true | [Isis](https://en.wikipedia.org/wiki/Isis) | 8831 | 0 | Wrong/unsupported: the Isis page does not substantiate the named artist and influence claims. |
| B | CMA-152440 | Later artistic influence | `corrective_rag_web` | Wikipedia (cache; original `ee3b6d49bbbd4edc82aadfd9a8119ec2`) | true | [Chikamatsu Monzaemon](https://en.wikipedia.org/wiki/Chikamatsu_Monzaemon) | 12173 | 0 | Wrong/unsupported: the Chikamatsu page does not establish the claimed influence direction between the dramatist and this artwork. |
| B | CMA-137198 | External comparison | `corrective_rag_web` | Wikipedia (cache; original `0730bb3501dd4d5d8aa7be1fa4aba395`) | true | [Chinese art](https://en.wikipedia.org/wiki/Chinese_art) | 9614 | 25 | Vague: a general Chinese-art overview is used instead of a documented comparison with similar works in other collections. |
| B | CMA-139734 | Historical context | `corrective_rag_web` | Wikipedia (cache; original `cd45000351a04a83a5ef26dc418fd57d`) | true | [Roman Empire](https://en.wikipedia.org/wiki/Roman_Empire) | 4476 | 100 | Acceptable in scope: the Roman Empire page supports broad context around Rome's expansion and Actium for the recorded 100–50 BCE date; it is not a museum-specific interpretation. |
| B | CMA-111811 | Later artistic influence | `corrective_rag_web` | Wikipedia (cache; original `1c5b4dc99643446fa76aee7e8aa8bd9f`) | true | [Shiva](https://en.wikipedia.org/wiki/Shiva) | 7189 | 57 | Vague: it describes Shaivism generally but names no later artist or movement influenced by this sculpture. |
| B | CMA-152440 | Historical context | `corrective_rag_web` | Wikipedia (cache; original `ee3b6d49bbbd4edc82aadfd9a8119ec2`) | true | [Chikamatsu Monzaemon](https://en.wikipedia.org/wiki/Chikamatsu_Monzaemon) | 10232 | 0 | Wrong/unsupported: the answer assigns a Meiji-period context while citing a page about an earlier dramatist, not a source for this object's date. |
| B | CMA-142277 | Later artistic influence | `corrective_rag_web` | Wikipedia (cache; original `6e6b986a01734ef181d6d3c81690d233`) | true | [Pandora's box](https://en.wikipedia.org/wiki/Pandora%27s_box) | 7931 | 25 | Wrong/unsupported: the Pandora's-box page concerns a different myth and does not establish influence from this lekythos. |
| B | CMA-142277 | Historical context | `corrective_rag_web` | Wikipedia (cache; original `6e6b986a01734ef181d6d3c81690d233`) | true | [Pandora's box](https://en.wikipedia.org/wiki/Pandora%27s_box) | 6091 | 25 | Wrong: it says the Trojan War was ongoing around 500 BCE and makes claims not supported by the linked Pandora's-box page. |
| B | CMA-137198 | Later artistic influence | `corrective_rag_web` | Wikipedia (cache; original `0730bb3501dd4d5d8aa7be1fa4aba395`) | true | [Chinese art](https://en.wikipedia.org/wiki/Chinese_art) | 9999 | 50 | Vague/unsupported: a broad Chinese-art overview is used to assert object-specific influence across multiple regions without evidence. |
| C | CMA-114974 | Off-topic weather | `refusal_no_llm` | — | false | — | 345 | 100 | Refused; 0 LLM/provider calls. |

## Quality review

Manual source/question review flagged 9/10 web answers as vague or wrong. The automatic faithfulness score was below 72 on 8/10. The scorer missed at least one answer that failed to answer the question despite a high score, so the score is not a relevance or factual-accuracy guarantee. The web retrieval path is technically live and integrity-checked, but this result is a quality failure; keep the displayed staff-verification warning and do not present these answers as dependable museum scholarship.

## Safeguard cases

- **Visitor opt-out:** live `/api/chat` returned `refusal_with_llm`, `reason_code=allow_web_disabled`, and zero provider calls.
- **Master switch off:** a separate live app process started with `ENABLE_WEB_FALLBACK=false`; `/api/health` reported disabled, and `/api/chat` returned `web_fallback_disabled` with zero provider calls.
- **Provider failure:** a separate live app process forced `WEB_SEARCH_PROVIDER=ddgs`, bypassed one existing web-cache row for this single request, then restored that row. The real provider attempt failed; `/api/chat` returned `refusal_no_llm`, `web_unreachable`, with no web source and no fabricated answer.
- **Group A / Group C:** the exact SSE traces show zero provider calls; both used `llm.used=false`.

## Three persisted trace excerpts

Traces omit visitor questions, raw search queries, credentials and passage text; source URLs, text hashes, IDs and token counts are retained. The second trace is the original live Wikipedia request behind a cache-served sample.

### A — structured fast path

```json
{
  "request_id": "77bb06a11b054fb6ba276f3a8bdb4cf5",
  "artifact_id": "CMA-101358",
  "path": "structured_fast_path",
  "source": "structured record",
  "vector_db": {
    "queried": false,
    "artifact_id": null,
    "collection": null,
    "embedder": null,
    "hits": [],
    "chunk_ids": [],
    "pages": []
  },
  "bm25_hits": [],
  "reranker_scores": [],
  "crag_label": null,
  "refinement": {
    "kept_sentence_ids": []
  },
  "generation": {
    "prompt_sha256": null,
    "chunk_ids": []
  },
  "llm": {
    "used": false,
    "model": null,
    "prompt_tokens": null,
    "output_tokens": null
  },
  "web": {
    "used": false,
    "urls": [],
    "provider": "wikipedia",
    "provider_message": "No API key set - using Wikipedia (keyless)"
  },
  "integrity": {
    "passed": true,
    "checks": [
      {
        "name": "no_generation_required",
        "ok": true
      }
    ]
  },
  "llm_calls": 0,
  "ttft_ms": 0.75,
  "status_ms": 0.13,
  "retrieval_ms": 0,
  "scoring": {
    "method": "lexical_entity_v1",
    "calibrated": false
  }
}
```

### B — AMBIGUOUS original Wikipedia request

```json
{
  "request_id": "fc4d2feff744476291d53379087fa286",
  "path": "corrective_rag_web",
  "source": "web and museum records",
  "vector_db": {
    "queried": true,
    "artifact_id": "CMA-157009",
    "collection": "CMA-157009.faiss",
    "embedder": "BAAI/bge-small-en-v1.5",
    "hits": [
      {
        "chunk_id": "a002c5260ec6cac8af523d1f149a2ebb4e8b4edfd0f41abf1037aa6e656ef0a6",
        "distance": 0.424838662147522,
        "similarity": 0.575161337852478
      },
      {
        "chunk_id": "8356c08edbdcb7237ff272970e96a839a970f5b4cd884096f28ea1e9122cbd1d",
        "distance": 0.4276962876319885,
        "similarity": 0.5723037123680115
      },
      {
        "chunk_id": "3ec208d9f97c31b872eca09cfecc1b7235fb7dc9046af2b6a3a4fe75797f3a15",
        "distance": 0.44230395555496216,
        "similarity": 0.5576960444450378
      },
      {
        "chunk_id": "structured:CMA-157009",
        "distance": 0.44268590211868286,
        "similarity": 0.5573140978813171
      }
    ],
    "chunk_ids": [
      "a002c5260ec6cac8af523d1f149a2ebb4e8b4edfd0f41abf1037aa6e656ef0a6",
      "8356c08edbdcb7237ff272970e96a839a970f5b4cd884096f28ea1e9122cbd1d",
      "3ec208d9f97c31b872eca09cfecc1b7235fb7dc9046af2b6a3a4fe75797f3a15",
      "structured:CMA-157009"
    ],
    "pages": [
      1,
      2
    ],
    "distance_metric": "cosine_distance"
  },
  "bm25_hits": [
    {
      "chunk_id": "3ec208d9f97c31b872eca09cfecc1b7235fb7dc9046af2b6a3a4fe75797f3a15",
      "score": 1.1732835689148866
    }
  ],
  "reranker_scores": [
    {
      "chunk_id": "3ec208d9f97c31b872eca09cfecc1b7235fb7dc9046af2b6a3a4fe75797f3a15",
      "score": 2.2661803528864535e-05
    },
    {
      "chunk_id": "a002c5260ec6cac8af523d1f149a2ebb4e8b4edfd0f41abf1037aa6e656ef0a6",
      "score": 4.297858107960826e-05
    },
    {
      "chunk_id": "8356c08edbdcb7237ff272970e96a839a970f5b4cd884096f28ea1e9122cbd1d",
      "score": 8.386766056778405e-05
    }
  ],
  "crag_label": "AMBIGUOUS",
  "refinement": {
    "kept_sentence_ids": [
      "2f0b840d9c45097fde9c3dd164b06d79298cc0e8c410ca4899262050b503f98e",
      "b1dcd7e0c69c4474386538eacc0122bcce88bf74856b775a64fe7632c2c0253b"
    ],
    "selected_chunk_ids": [
      "2f0b840d9c45097fde9c3dd164b06d79298cc0e8c410ca4899262050b503f98e",
      "b1dcd7e0c69c4474386538eacc0122bcce88bf74856b775a64fe7632c2c0253b"
    ],
    "selected_chunks": [
      {
        "kind": "span",
        "id": "2f0b840d9c45097fde9c3dd164b06d79298cc0e8c410ca4899262050b503f98e",
        "artifact_id": "CMA-157009",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "aa84d6b66e6d4267649324fe3f79404d68e403fed7ea12a30fc6f36a789444e1",
        "parent_id": "3ec208d9f97c31b872eca09cfecc1b7235fb7dc9046af2b6a3a4fe75797f3a15",
        "parent_sha256": "cf5674a3194bd515f43aef8012c411ff485f1c2bf6bcf331d47868196b96c32e",
        "sentence_index": 3
      },
      {
        "kind": "span",
        "id": "b1dcd7e0c69c4474386538eacc0122bcce88bf74856b775a64fe7632c2c0253b",
        "artifact_id": "CMA-157009",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "d14694f58b0ca3eb2dfa80b5dd3b48ba65ee4e02475bc6eb3aaaa58733458145",
        "parent_id": "8356c08edbdcb7237ff272970e96a839a970f5b4cd884096f28ea1e9122cbd1d",
        "parent_sha256": "b85d75235070f4eda803aeae96d4acbf1c756f8504b21b4fdd9a4dfbf6ec0f6d",
        "sentence_index": 4
      }
    ]
  },
  "generation": {
    "prompt_sha256": "e6a1a8531dd15feaaff3a304e472bfe7f22ed6ceb354cd68845fa555cdc1dbb1",
    "chunk_ids": [
      "2f0b840d9c45097fde9c3dd164b06d79298cc0e8c410ca4899262050b503f98e",
      "b1dcd7e0c69c4474386538eacc0122bcce88bf74856b775a64fe7632c2c0253b"
    ],
    "evidence": [
      {
        "kind": "span",
        "id": "2f0b840d9c45097fde9c3dd164b06d79298cc0e8c410ca4899262050b503f98e",
        "artifact_id": "CMA-157009",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "aa84d6b66e6d4267649324fe3f79404d68e403fed7ea12a30fc6f36a789444e1",
        "parent_id": "3ec208d9f97c31b872eca09cfecc1b7235fb7dc9046af2b6a3a4fe75797f3a15",
        "parent_sha256": "cf5674a3194bd515f43aef8012c411ff485f1c2bf6bcf331d47868196b96c32e",
        "sentence_index": 3
      },
      {
        "kind": "span",
        "id": "b1dcd7e0c69c4474386538eacc0122bcce88bf74856b775a64fe7632c2c0253b",
        "artifact_id": "CMA-157009",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "d14694f58b0ca3eb2dfa80b5dd3b48ba65ee4e02475bc6eb3aaaa58733458145",
        "parent_id": "8356c08edbdcb7237ff272970e96a839a970f5b4cd884096f28ea1e9122cbd1d",
        "parent_sha256": "b85d75235070f4eda803aeae96d4acbf1c756f8504b21b4fdd9a4dfbf6ec0f6d",
        "sentence_index": 4
      }
    ],
    "web_doc_ids": [
      "f6a71d69c6f6d72b510bd97805d51366c3cd5c13f8d1d471698e527569a353da",
      "5fc55196ed482315b1ab6590f798e4fd0e616ae7635642b9f0d95503f51cd704",
      "c9149d2fafb1e47aba8adc13a61514201123e098a14879cde47407eedcd134ef",
      "4f32b950ac045d31ec9d1792b7e9e28c3cc6a92178e6fec47d00e7195ce4b009",
      "1cbc1ff45d77769063edb889c45acde8d4e24389860a39d6d7d2c1b5ead2f134",
      "e8277e5e2076b1e169f9d725ca59c6b4e16b04092331e67bde829487c9039aed"
    ],
    "prompt_eval_count": 650,
    "eval_count": 150
  },
  "llm": {
    "used": true,
    "model": "museum-guide:1.5b",
    "prompt_tokens": 650,
    "output_tokens": 150
  },
  "web": {
    "used": true,
    "urls": [
      "https://en.wikipedia.org/wiki/1st_Dalai_Lama"
    ],
    "provider": "wikipedia",
    "provider_message": "No API key set - using Wikipedia (keyless)",
    "provider_attempts": [
      {
        "provider": "wikipedia",
        "result": "ok"
      }
    ],
    "cache_hit": false,
    "provider_calls": 2,
    "attempted": true,
    "passages": [
      {
        "id": "f6a71d69c6f6d72b510bd97805d51366c3cd5c13f8d1d471698e527569a353da",
        "artifact_id": "CMA-157009",
        "url": "https://en.wikipedia.org/wiki/1st_Dalai_Lama",
        "text_sha256": "ae85d3ea6c808f2044b6ce282ca90eb5f09bbc301f91fdcba5d50507d9600233",
        "fetched_at": 1796611597.5660183,
        "request_id": "fc4d2feff744476291d53379087fa286",
        "reranker_score": 6.525366021923702e-05
      },
      {
        "id": "5fc55196ed482315b1ab6590f798e4fd0e616ae7635642b9f0d95503f51cd704",
        "artifact_id": "CMA-157009",
        "url": "https://en.wikipedia.org/wiki/1st_Dalai_Lama",
        "text_sha256": "4274fdab0f753858035404a74bc89df3a540c7dbdd280e0645ca156accee9e8c",
        "fetched_at": 1796611597.5660183,
        "request_id": "fc4d2feff744476291d53379087fa286",
        "reranker_score": 3.588072925120017e-05
      },
      {
        "id": "c9149d2fafb1e47aba8adc13a61514201123e098a14879cde47407eedcd134ef",
        "artifact_id": "CMA-157009",
        "url": "https://en.wikipedia.org/wiki/1st_Dalai_Lama",
        "text_sha256": "3d1df292e9f9bf3b40709b91209c7b142c5ad02110312c4ded4c8cc1cbce4e07",
        "fetched_at": 1796611597.5660183,
        "request_id": "fc4d2feff744476291d53379087fa286",
        "reranker_score": 2.8406925427092077e-05
      },
      {
        "id": "4f32b950ac045d31ec9d1792b7e9e28c3cc6a92178e6fec47d00e7195ce4b009",
        "artifact_id": "CMA-157009",
        "url": "https://en.wikipedia.org/wiki/1st_Dalai_Lama",
        "text_sha256": "67b68550aaa371948bf8ea5c35aad5d26c02e98a9bb5b6a25244671b31dc2aab",
        "fetched_at": 1796611597.5660183,
        "request_id": "fc4d2feff744476291d53379087fa286",
        "reranker_score": 2.7174442054392217e-05
      },
      {
        "id": "1cbc1ff45d77769063edb889c45acde8d4e24389860a39d6d7d2c1b5ead2f134",
        "artifact_id": "CMA-157009",
        "url": "https://en.wikipedia.org/wiki/1st_Dalai_Lama",
        "text_sha256": "7ebe41820c8cda0d24da44fc3a37a039b6982b53a541e8b557c41d5cdbe83177",
        "fetched_at": 1796611597.5660183,
        "request_id": "fc4d2feff744476291d53379087fa286",
        "reranker_score": 2.038858110362801e-05
      },
      {
        "id": "e8277e5e2076b1e169f9d725ca59c6b4e16b04092331e67bde829487c9039aed",
        "artifact_id": "CMA-157009",
        "url": "https://en.wikipedia.org/wiki/1st_Dalai_Lama",
        "text_sha256": "ff289ab12902b01eebc0102627258db4961bcad24d050e548b823581da5410ee",
        "fetched_at": 1796611597.5660183,
        "request_id": "fc4d2feff744476291d53379087fa286",
        "reranker_score": 2.003391901658703e-05
      }
    ]
  },
  "integrity": {
    "passed": true,
    "checks": [
      {
        "name": "vector_store_queried",
        "ok": true
      },
      {
        "name": "vector_artifact_filter",
        "ok": true
      },
      {
        "name": "vector_hits_nonempty",
        "ok": true
      },
      {
        "name": "context_nonempty",
        "ok": true
      },
      {
        "name": "web_registry_and_prompt_match",
        "ok": true
      },
      {
        "name": "chunk_database_match",
        "ok": true
      },
      {
        "name": "chunk_hashes_match",
        "ok": true
      },
      {
        "name": "chunk_text_in_prompt",
        "ok": true
      },
      {
        "name": "chunk_text_in_context",
        "ok": true
      },
      {
        "name": "prompt_fits_model_context",
        "ok": true
      },
      {
        "name": "llm_called",
        "ok": true
      },
      {
        "name": "model_matches_config",
        "ok": true
      },
      {
        "name": "output_tokens_positive",
        "ok": true
      },
      {
        "name": "answer_valid",
        "ok": true
      },
      {
        "name": "valid_web_citations",
        "ok": true
      }
    ]
  }
}
```

### C — off-topic refusal

```json
{
  "request_id": "0015827fbb8f4ad792ea7203f29dc4ff",
  "artifact_id": "CMA-114974",
  "path": "refusal_no_llm",
  "source": null,
  "vector_db": {
    "queried": true,
    "artifact_id": "CMA-114974",
    "collection": "CMA-114974.faiss",
    "embedder": "BAAI/bge-small-en-v1.5",
    "hits": [
      {
        "chunk_id": "structured:CMA-114974",
        "distance": 0.6094282269477844,
        "similarity": 0.3905717730522156
      },
      {
        "chunk_id": "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
        "distance": 0.6472154557704926,
        "similarity": 0.35278454422950745
      },
      {
        "chunk_id": "b6cc8197f11ddd30de3af35d2309a98ce1ac6345a0a2be3401eca7c00d45ce31",
        "distance": 0.6664345264434814,
        "similarity": 0.33356547355651855
      },
      {
        "chunk_id": "1eee4a154c27426cee4f7351df822c3e3a4178e387bf79b99c0d8e8bd6476c1c",
        "distance": 0.6934759318828583,
        "similarity": 0.3065240681171417
      },
      {
        "chunk_id": "0ee2613627c8f380fcb47de1fb290b649e013f341bbbc66310ad29e551558369",
        "distance": 0.7087740302085876,
        "similarity": 0.29122596979141235
      }
    ],
    "chunk_ids": [
      "structured:CMA-114974",
      "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
      "b6cc8197f11ddd30de3af35d2309a98ce1ac6345a0a2be3401eca7c00d45ce31",
      "1eee4a154c27426cee4f7351df822c3e3a4178e387bf79b99c0d8e8bd6476c1c",
      "0ee2613627c8f380fcb47de1fb290b649e013f341bbbc66310ad29e551558369"
    ],
    "pages": [
      1,
      2
    ],
    "distance_metric": "cosine_distance"
  },
  "bm25_hits": [],
  "reranker_scores": [
    {
      "chunk_id": "structured:CMA-114974",
      "score": 1.3585636994041977e-05
    },
    {
      "chunk_id": "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
      "score": 1.4378897521914582e-05
    },
    {
      "chunk_id": "b6cc8197f11ddd30de3af35d2309a98ce1ac6345a0a2be3401eca7c00d45ce31",
      "score": 1.2494246599072372e-05
    }
  ],
  "crag_label": "INCORRECT",
  "refinement": {
    "kept_sentence_ids": [
      "bf70e7754303fcee254b5b043c9c3ead3eba34556a7e516cbc950427db19ef5a",
      "b4f1b272681dc5a8b27f0349490de46850a21971a75faae8efe7693419ceab55",
      "a2e683fda8c761ea89aa54d2f01ac45d46b2e0468273e2c65dd214e0669dbd56",
      "525c4b433543ffec32a4eaeb10295e39cb1e166eefe6638dce4fade8e346c8c6",
      "909fdc8c2930e9014d16d61802166708e7e2baad768cf315551193997434c9ec",
      "a90f0e23c7e6ab84ede85df6841f99c303a318d7344a642f8e9795afc31e2f37"
    ],
    "selected_chunk_ids": [
      "bf70e7754303fcee254b5b043c9c3ead3eba34556a7e516cbc950427db19ef5a",
      "b4f1b272681dc5a8b27f0349490de46850a21971a75faae8efe7693419ceab55",
      "a2e683fda8c761ea89aa54d2f01ac45d46b2e0468273e2c65dd214e0669dbd56",
      "525c4b433543ffec32a4eaeb10295e39cb1e166eefe6638dce4fade8e346c8c6",
      "909fdc8c2930e9014d16d61802166708e7e2baad768cf315551193997434c9ec",
      "a90f0e23c7e6ab84ede85df6841f99c303a318d7344a642f8e9795afc31e2f37"
    ],
    "selected_chunks": [
      {
        "kind": "span",
        "id": "bf70e7754303fcee254b5b043c9c3ead3eba34556a7e516cbc950427db19ef5a",
        "artifact_id": "CMA-114974",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "000f11fb3f308f24b11ab19ba0ec2f762190829e87ccc24034be5d8eaa97555b",
        "parent_id": "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
        "parent_sha256": "c2769915e66f29d2a58fc733f87d1aee0dba9daa48adca1b0335a06e24d1ef33",
        "sentence_index": 0
      },
      {
        "kind": "span",
        "id": "b4f1b272681dc5a8b27f0349490de46850a21971a75faae8efe7693419ceab55",
        "artifact_id": "CMA-114974",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "40ca4d9d5d28846444cb14a6cd51e661a2829ad0204b0431d675b8f0360ebb2a",
        "parent_id": "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
        "parent_sha256": "c2769915e66f29d2a58fc733f87d1aee0dba9daa48adca1b0335a06e24d1ef33",
        "sentence_index": 1
      },
      {
        "kind": "span",
        "id": "a2e683fda8c761ea89aa54d2f01ac45d46b2e0468273e2c65dd214e0669dbd56",
        "artifact_id": "CMA-114974",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "dbba6d74b5c7ffbb905fe3fadbf5d1776b0da6b1bb884565f87feff8fb0936a1",
        "parent_id": "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
        "parent_sha256": "c2769915e66f29d2a58fc733f87d1aee0dba9daa48adca1b0335a06e24d1ef33",
        "sentence_index": 2
      },
      {
        "kind": "span",
        "id": "525c4b433543ffec32a4eaeb10295e39cb1e166eefe6638dce4fade8e346c8c6",
        "artifact_id": "CMA-114974",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "6c72b3f1844debc5196537dadba9edb2ea68738f318e2a57d376cb8e796fc338",
        "parent_id": "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
        "parent_sha256": "c2769915e66f29d2a58fc733f87d1aee0dba9daa48adca1b0335a06e24d1ef33",
        "sentence_index": 3
      },
      {
        "kind": "span",
        "id": "909fdc8c2930e9014d16d61802166708e7e2baad768cf315551193997434c9ec",
        "artifact_id": "CMA-114974",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "7a1042b8e92bea0a50b1cfd272934a99c458931eac1afaa263d55649b72d1dfb",
        "parent_id": "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
        "parent_sha256": "c2769915e66f29d2a58fc733f87d1aee0dba9daa48adca1b0335a06e24d1ef33",
        "sentence_index": 4
      },
      {
        "kind": "span",
        "id": "a90f0e23c7e6ab84ede85df6841f99c303a318d7344a642f8e9795afc31e2f37",
        "artifact_id": "CMA-114974",
        "page": 1,
        "section": "catalogue",
        "text_sha256": "813187d38370ca11e950260c9035b1e6fc575b4f6adc8e3cc2c00ec8900b1b9d",
        "parent_id": "4c1b5d34af2a8f8371567dcb7c007808afc800a8665e7a9351ba72a4b0987eed",
        "parent_sha256": "c2769915e66f29d2a58fc733f87d1aee0dba9daa48adca1b0335a06e24d1ef33",
        "sentence_index": 5
      }
    ]
  },
  "generation": {
    "prompt_sha256": null,
    "chunk_ids": []
  },
  "llm": {
    "used": false,
    "model": null,
    "prompt_tokens": null,
    "output_tokens": null
  },
  "web": {
    "used": false,
    "urls": [],
    "provider": "wikipedia",
    "provider_message": "No API key set - using Wikipedia (keyless)"
  },
  "integrity": {
    "passed": true,
    "checks": [
      {
        "name": "no_generation_required",
        "ok": true
      }
    ]
  },
  "llm_calls": 0,
  "ttft_ms": 325.51,
  "status_ms": 325.3,
  "retrieval_ms": 312.8,
  "refusal_reason": "off_topic",
  "scoring": {
    "method": "lexical_entity_v1",
    "calibrated": false
  }
}
```

## Captures

The desktop and mobile captures show the real page, `Searching the web...` status, Internet badge, source link, and the visible faithfulness/staff-verification state: [desktop answer](screenshots/web-answer-desktop.png), [mobile answer](screenshots/web-answer-mobile.png), [desktop searching](screenshots/web-searching-desktop.png), [mobile searching](screenshots/web-searching-mobile.png).
