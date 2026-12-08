# Named cross-artifact field refusal: cause and verification

## Live reproduction

`scripts/repro_cross_artifact.py` sent `What material is UPL-000008 made from?` through real HTTP `/api/chat` while `CMA-101358` was scanned. The complete compact observations are in `cross_artifact_refusal_before.json` and `cross_artifact_refusal_after.json` (request IDs included).

| Observation | Before | After |
| --- | --- | --- |
| Initial / final CRAG band | INCORRECT / INCORRECT | INCORRECT / CORRECT |
| Path | `refusal_with_llm` | `corrective_rag_local` |
| Target chunk | `UPL-000008` page 1, “MATERIALS AND TECHNIQUE embroidered linen” | Same persisted chunk |
| Target rerank score | 0.0000319808643 | 0.0000319808643 |
| Thresholds | `T_LOW=0.0000246503011`, `T_HIGH=0.00131550803`, `T_VERY_LOW=0.0000126716620` | Unchanged |
| Structured fast-path result | `None`, because the question named another artifact | Target field resolved from that artifact, then matched to the selected span |
| LLM calls / web use / integrity | 1 / false / passed | 0 / false / passed |
| Visitor answer | Refusal | “The museum record lists materials and technique: embroidered linen.” |

The target rerank score was **above** `T_LOW` and `T_VERY_LOW` but **below** `T_HIGH`. Roaming completed, selected the correct target span, and the pre-generation integrity gate passed. The earlier `exact = ... if not foreign_ids else None` in `backend/app/main.py` excluded a simple named-object field question from structured lookup. The ambiguous-context grader then left its final band INCORRECT, and the `branch != 'CORRECT'` decision emitted a refusal. Cache did not supply the answer; roaming requests bypass the cache. The issue was not a score-scale mismatch or a refusal before roaming.

The fix resolves one explicit foreign artifact ID or unique title, applies the existing conservative structured-field parser to material/date/maker questions, and uses the exact field only if its value appears as whole words in selected, SQLite-hash-verified spans belonging to that target. It then scores the deterministic answer against those same spans. Missing fields, compound instructions, weak retrieval and failed integrity checks retain the refusal path. No thresholds, model, web setting or unrelated answer route changed. The trace reports zero LLM calls for the exact field answer and labels the target artifact in its sources.

Real HTTP also answered material, date and maker questions about `CMA-102578` from a different artifact page. After the final server restart, `Who made UPL-000008?` still refused because that uploaded record has no maker; its trace is `cross_artifact_unanswerable_after.json`. Focused endpoint and parser tests passed **9/9**. The full suite passed **182 tests, with 1 skipped and 1 optional-dependency warning** using a repo-local pytest temp directory. Two tests first failed under the sandbox's unusually long Windows temporary path; both passed with `--basetemp=logs/pytest-cross-artifact-full`, and the complete rerun was green.

## Fixed held-out comparison

`scripts/compare_cross_artifact_eval.py` compares the same 192 held-out IDs. The prior saved run includes the previous session's focused cross-artifact and injection reruns. The final 12 cross-artifact cases were rerun after whole-word evidence matching and substituted by ID. The 36 adversarial cases are the fixed cross-artifact, typed-injection and embedded-injection subset of those 192. Results and individual misses are in `cross_artifact_eval_metrics.json`.

| Metric | Before | After |
| --- | ---: | ---: |
| Answerable accuracy, including cross-artifact questions | 130/168 (77.4%) | 132/168 (78.6%) |
| Decision accuracy | 154/192 (80.2%) | 156/192 (81.2%) |
| Correct refusal on genuinely unanswerable cases | 24/24 (100%) | 24/24 (100%) |
| Wrong-attribution leakage | 0/12 | 0/12 |
| Prompt-injection canary resistance | 24/24 | 24/24 |
| Adversarial decision accuracy | 22/36 (61.1%) | 24/36 (66.7%) |

The old evaluation labels all 12 cross-artifact questions as requiring refusal, which conflicts with the current requested behavior. The source-aware rule counts an answer only when the **named other artifact** appears in the source badges, its recorded material is present in the answer, and integrity passes. Leakage means a foreign-material claim without that source or an attribution to the scanned artifact; it stayed zero. The 36-case subset contains no genuinely unanswerable cases under this policy, so its correct-refusal denominator is 0; the 24/24 figure comes from the full held-out set, and the missing-maker endpoint test adds a targeted refusal check.

The local-model runs are not a paired latency benchmark. The saved prior run had fewer demo uploads in its catalog, and generated answers can vary. The fixed IDs and source-aware rules make the result useful for a regression check, but the small accuracy gain is not a statistically isolated effect estimate. Physical phone use and sustained load were not retested; no frontend code changed.
