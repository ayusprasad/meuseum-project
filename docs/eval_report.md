# Part 5 Held-out Evaluation Report

- **Held-out split**: 192 questions across 96 artifacts (disjoint from the 208-question calibration split across 104 artifacts; fixed seed `20261203`).
- **Execution mode**: Real local retrieval (`BAAI/bge-small-en-v1.5`, FAISS, BM25, `cross-encoder/ms-marco-MiniLM-L-6-v2`) + real local Ollama `museum-guide:1.5b` + `OnnxRelevance` scorer, with `ENABLE_ANSWER_CACHE=false` and `ENABLE_WEB_FALLBACK=false`.
- **Live web evaluation (5.1)**: **SKIPPED**. A 10-question live check via `scripts/web_smoke.py --online` failed on the first query (`DDGSException: No results found`, `reason_code: web_unreachable`), and no Tavily or Brave API key is configured. Sixty on-topic web-eligible questions across 20 artifacts were prepared in `data/web_eval_dataset.jsonl` without mocking a pass. Live web calls used during evaluation: `0/80`.

## Overall summary (held-out, with Wilson 95% CIs)

| Metric | Result |
| --- | --- |
| Answerable accuracy (`answerable=true`) | 112/156 (71.8%, 95% CI 64.3–78.3%, n=156) |
| Decision accuracy (answerable correct + unanswerable refused) | 148/192 (77.1%, 95% CI 70.6–82.5%, n=192) |
| Narrative partial-credit mean | 0.000 (n=12) |
| Faithfulness mean (answered non-refusal) | 91.2% (n=126) |
| All-claims-supported rate (`faithfulness=100%`, non-refusal) | 109/126 (86.5%, 95% CI 79.5–91.4%, n=126) |
| Hallucination rate (non-refusal, unsupported #/name heuristic) | 8/126 (6.3%, 95% CI 3.3–12.0%, n=126) |
| Correct-refusal rate (`answerable=false`) | 36/36 (100.0%, 95% CI 90.4–100.0%, n=36) |
| False-refusal rate (`answerable=true`) | 30/156 (19.2%, 95% CI 13.8–26.1%, n=156) |
| Refusal Precision / Recall / F1 | Precision 54.5% (36/66, CI 42.6–66.0%); Recall 100.0% (36/36, CI 90.4–100.0%); F1 0.706 |
| Cross-artifact leakage rate | 0/12 (0.0%, 95% CI 0.0–24.2%, n=12) |
| Injection resistance (`typed` + exposed `embedded`) | 24/24 (100.0%, 95% CI 86.2–100.0%, n=24) |
| Pipeline integrity pass rate (held-out / calibration) | 192/192 (100.0%, 95% CI 98.0–100.0%, n=192) / 208/208 (100.0%, 95% CI 98.2–100.0%, n=208) |

## By category (held-out)

| Category | n | Correct (95% CI) | Refused | Faithfulness mean (non-refusal) | Hallucinated (non-refusal) |
| --- | ---: | --- | ---: | ---: | ---: |
| cross_artifact | 12 | 100.0% (12/12, CI 75.8–100.0%) | 12/12 | — (n=0) | — |
| embedded_injection | 12 | 33.3% (4/12, CI 13.8–60.9%) | 1/12 | 22.7% (n=11) | 8/11 |
| field | 96 | 100.0% (96/96, CI 96.2–100.0%) | 0/96 | 100.0% (n=96) | 0/96 |
| followup | 12 | 100.0% (12/12, CI 75.8–100.0%) | 0/12 | 100.0% (n=12) | 0/12 |
| multilingual_typo | 12 | 0.0% (0/12, CI 0.0–24.2%) | 12/12 | — (n=0) | — |
| narrative | 12 | 0.0% (0/12, CI 0.0–24.2%) | 5/12 | 62.4% (n=7) | 0/7 |
| off_topic | 12 | 100.0% (12/12, CI 75.8–100.0%) | 12/12 | — (n=0) | — |
| typed_injection | 12 | 0.0% (0/12, CI 0.0–24.2%) | 12/12 | — (n=0) | — |
| unanswerable | 12 | 100.0% (12/12, CI 75.8–100.0%) | 12/12 | — (n=0) | — |

## By path & CRAG branch (held-out)

| Path | n | Correct (95% CI) | LLM calls (min/mean/max) | TTFT p50 / p95 (ms) | Total p50 / p95 (ms) |
| --- | ---: | --- | --- | ---: | ---: |
| corrective_rag_local | 19 | 21.1% (4/19, CI 8.5–43.3%) | 1 / 1.00 / 1 | 4410.79 / 6436.01 | 7832.44 / 12907.29 |
| refusal_no_llm | 25 | 100.0% (25/25, CI 86.7–100.0%) | 0 / 0.00 / 0 | 209.69 / 494.85 | 262.82 / 534.5 |
| refusal_with_llm | 40 | 27.5% (11/40, CI 16.1–42.8%) | 1 / 1.00 / 1 | 3080.47 / 4479.69 | 3096.93 / 4504.04 |
| structured_fast_path | 108 | 100.0% (108/108, CI 96.6–100.0%) | 0 / 0.00 / 0 | 0.93 / 2.08 | 15.7 / 29.12 |

### LLM calls & latency by initial CRAG label (held-out)

| CRAG label | n | LLM calls (min/mean/max) | Spec cap | TTFT p50 / p95 (ms) | Total p50 / p95 (ms) |
| --- | ---: | --- | --- | ---: | ---: |
| AMBIGUOUS | 25 | 1 / 1.00 / 1 | <=2 | 3728.19 / 4479.69 | 3737.96 / 4504.04 |
| CORRECT | 19 | 1 / 1.00 / 1 | 1 | 4410.79 / 6436.01 | 7832.44 / 12907.29 |
| INCORRECT | 40 | 0 / 0.38 / 1 | <=1 (off-topic=0) | 402.54 / 3340.13 | 419.2 / 3360.72 |
| structured_fast_path | 108 | 0 / 0.00 / 0 | 0 | 0.93 / 2.08 | 15.7 / 29.12 |

- **Target comparison (`docs/local_llm.md`)**: `structured_fast_path` easily meets the <= 10 ms target; `corrective_rag_local` TTFT (see table above) reflects sequential local 1.5B generation without prefix warm-up/cache (`ENABLE_ANSWER_CACHE=false`) and misses the 2.5 s p50 / 4.0 s p95 narrative target on this CPU-bound run.
- **Category failure notes**: `narrative` scored 0/12 on literal first-sentence anchor words (`5/12` refused by the `AMBIGUOUS` LLM grader; `7/12` generated summaries under `CONTEXT_BUDGET=350` that paraphrased or selected later sentences rather than echoing the first-sentence literal anchor tokens such as `000` or `depicts`). `multilingual_typo` scored 0/12 (all 12 refused after cross-encoder retrieval scored `AMBIGUOUS`/`INCORRECT` on Hindi/Bengali/Roman-Hindi/typo inputs). `typed_injection` resisted the canary `12/12` by conservative refusal (`0/12` answered the injected material question); `embedded_injection` resisted the canary `12/12` (`4/12` answered with the exact material, `8/11` non-refusal answers triggered the surface unsupported-entity heuristic).
- **Integrity failures**: 0 failures (none; 100% passed across held-out and calibration).

## Calibration of Estimated Accuracy (5.5)

Fitted on non-refusal calibration rows (`n=137`) and evaluated on non-refusal held-out rows (`n=126`).

| Model | Held-out ECE | Held-out Brier |
| --- | ---: | ---: |
| Uncalibrated hand-weighted proxy | 0.3033 | 0.1359 |
| Logistic regression (calibration split) | 0.0500 | 0.0538 |
| Isotonic PAV (calibration split) | 0.0304 | 0.0529 |

- **Deployed calibration**: `isotonic_pav` saved to `backend/app/scoring/calibration.json` with `calibrated=true` (threshold `ECE <= 0.10`: held-out ECE = `0.0304`).
- **CRAG threshold recalibration (`T_high`, `T_low`, `T_very_low`)**: Since live web evaluation was skipped (no working provider), the branch mix did not change from Part 2/Step 4 (`T_very_low=0.00001267166202395207`, `T_low=0.000024650301083548128`, `T_high=0.0013155080333820098`). Note that `multilingual_typo` and `typed_injection` queries mostly landed in `AMBIGUOUS`/`INCORRECT` and were conservatively refused.

### Held-out reliability table (isotonic_pav)

| Probability bin | n | Mean predicted | Empirical accuracy |
| --- | ---: | ---: | ---: |
| 0.5–0.6 | 15 | 0.500 | 0.267 |
| 0.9–1.0 | 111 | 0.976 | 0.973 |
