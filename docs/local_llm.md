# Local LLM hardware and setup

## Follow-up latency benchmark (108 requests)

Measured in-process with 12 held-out artifacts, three question types and three repeats; warm and cold prefix conditions were alternated. Numbers are request-to-first-token except total, and include responses that were refusals. They are not browser or network latency.

| Branch | Sample | Prompt tokens, median | TTFT p50 / p95 | Total p50 / p95 | LLM calls |
| --- | ---: | ---: | ---: | ---: | --- |
| structured fast path | 36 | 0 | 0.8 / 1.15 ms | 15.4 / 19.2 ms | 0 |
| CORRECT | 22 | See raw JSONL | 2753 / 4312 ms | 9338 ms p50 | 1 |
| INCORRECT | 50 | Not meaningful for static refusals | 307 / 2883 ms | 322 ms p50 | 0 or 1 |
| AMBIGUOUS (final) | 0 | Not measured | Not measured | Not measured | Not measured |

The fast-path field values matched exactly in 36/36 cases. The narrative sample (which includes both generated answers and refusals) had 2551 / 4312 ms TTFT p50 / p95 and status-event p95 394 ms. Pre-warmed narrative requests (18) measured 2712 / 4528 ms; cold-prefix requests (18) measured 2126 / 4312 ms. The warm condition was slower in this small alternating sample; artifact and branch effects are confounders, so it does not demonstrate a cache benefit. The first-token targets and 300 ms feedback target were missed in these measurements. Earlier baseline comparisons used different questions and configuration; the five factual baseline calls had 0.20–1.17 s TTFT and the five narrative baseline calls 0.24–1.32 s (three were refusals), so a matched before/after branch comparison is unavailable.

The original 108-request benchmark unintentionally assigned one budget to each question type. A separate corrected 36-request narrative sweep balanced warm and cold across 250/350/500 budgets: median TTFT 1802/1787/1377 ms, with 8/8/6 generated CORRECT answers out of 12 respectively, and 1/3/1 length-limit stops. Refusals and different artifacts confound the timing; no answer-accuracy equivalence was established. The 350/500 defaults remain provisional. Two and three reranker candidates agreed on 21/24 matched non-field labels (87.5%); three remains the default. The benchmark is not a quality evaluation. Raw data: `latency_results.jsonl` and `latency_budget_results.jsonl`; summary: `latency_analysis.json`.

Hardware observed on 3 December 2026, before downloading a model:

| Item | Observed |
| --- | --- |
| CPU | Intel Core i5-12500H; 12 cores, 16 logical processors |
| RAM | 16,463,196 KiB total (15.70 GiB); approximately 4,108,956 KiB free (3.92 GiB) at measurement time |
| Graphics | Intel Iris Xe integrated graphics; Windows reports `AdapterRAM` 2,147,479,552 bytes (about 2 GiB). This is not proof of dedicated VRAM; no separate NVIDIA or AMD adapter was reported. |
| C: drive | 60,953,088,000 bytes free (56.77 GiB), before the pull |
| Windows | Windows 11 Home Single Language, version 10.0.26300 |
| Ollama | 0.40.19 installed; local `/api/tags` responded with no models |

The model directory is the default Ollama directory on the user's C: drive. The integrated GPU means the brief's no-dedicated-GPU tier applies. Because free RAM is limited, the initial selection is one model shared between generation and grading, `qwen2.5:1.5b-instruct-q4_K_M`. The [Ollama model tag](https://ollama.com/library/qwen2.5:1.5b-instruct-q4_K_M) is listed as a 986 MB download. Generation speed and model quality are not assumed; they must be measured below.

The download completed successfully. A short streaming sanity prompt measured a cold-or-resident 3.30 s to first token and 30.89 output tokens/s; an immediately repeated warm prompt measured 0.06 s to first token and 31.05 output tokens/s. Neither response contained `<think>` tags. These measurements are for a short direct Ollama request, not the complete museum chat path.

Ollama's [OpenAI compatibility documentation](https://docs.ollama.com/api/openai-compatibility) says context size cannot be set through the OpenAI API. The local `data/Modelfile` therefore creates an alias with a 2,048-token context and temperature 0.1 without changing the provider-agnostic backend API. This is one set of weights, not a second model to keep resident.

The alias `museum-guide:1.5b` is configured in `.env` for both roles. Its own sanity check measured warm time to first token 0.07 s and 28.15 tokens/s. The full local `/api/chat` SSE path was tested with materials questions for five different records; all five generated answers matched the relevant material fields, sent token, sources and done events, and used one model call. Across those five CORRECT requests, first-token latency was 1.36–2.36 s and total latency was 1.99–3.17 s. Detailed individual observations are in `live_chat_measurements.json`.

One AMBIGUOUS query was rewritten into CORRECT and answered in 3.18 s to first token, 3.65 s total, using two LLM calls; its answer matched the record's Italy/Roman culture field. One INCORRECT off-topic query was refused in 1.35 s total after one rewrite call; it produced a static refusal, so generation tokens/s does not apply. These are individual checks, not a representative latency distribution.

`OLLAMA_KEEP_ALIVE=24h` was set for the current Windows user. The current model was explicitly loaded with a 24-hour keep-alive, and `/api/ps` confirmed its expiry approximately 24 hours later. A future Ollama app restart is needed for the persistent Windows user setting to affect the server process. `OLLAMA_FLASH_ATTENTION` was not enabled because support on the observed integrated graphics has not been verified.

The initial thresholds were recalibrated using the 208-question calibration split in `data/eval_dataset.jsonl`: `T_LOW=0.000024650301083548128` and `T_HIGH=0.0013155080333820098`. Labels are template-generated, and the artifacts used for held-out evaluation are separate. On calibration data at the *previous* high threshold, three rerank candidates achieved 140 true positives, 8 false positives and 29 false negatives; six candidates achieved 141, 8 and 28 respectively. This small apparent trade-off must not be interpreted as a human-reviewed accuracy result. See `docs/eval_calibration.json`.

## Stop condition reached

In the subsequent held-out pilot, the warm end-to-end chat request “What does the museum record say about this work?” for CMA-159840 took **6.123 s to first token**, including retrieval and provider prefill. This exceeds the task's 5-second example stop threshold. The pilot was stopped after seven of nine planned cases. Its 20.12-second recorded total also includes a separate LLM judge call and is not the chat response time alone. The initial five short factual questions were faster, at 1.36–2.36 s to first token, and the separate direct model sanity check produced about 28 tokens/s. One slow warm end-to-end example does not establish a distribution, but it satisfies the specified stop condition.

The local judge marked a plainly supported answer about schist as unsupported and as not answering the question; therefore its pilot accuracy and hallucination labels cannot be treated as reliable. No complete held-out answer accuracy, hallucination rate, leakage rate, or injection-resistance rate was measured. `docs/eval_pilot.jsonl` contains the seven completed rows. The evaluation set was regenerated after one injection question was revised, so the earlier calibration file and configured thresholds must be recalculated before being treated as calibration for the final dataset.

## Pipeline integrity latency (Part 1)

The final `scripts/bench_latency.py --limit 36` run used the same first 12 held-out artifacts, warm/cold scheduling, question types and reranker settings as a new 36-request run of pre-change commit `9eafb90`. Runs were sequential, not randomized or concurrent; the machine and Ollama cache can change between them. Raw samples are `part1_latency_results.jsonl` and `part1_baseline_matched.jsonl`. Seven narrative requests took the generated CORRECT path in both runs: TTFT p50/p95 were **2529.58 / 2858.89 ms before** and **2710.54 / 2962.16 ms after**. The matched p50 rose 180.96 ms and p95 rose 103.27 ms. Seven pairs are too few, and cache and machine load too variable, to establish whether the observed difference is a durable regression. The current values are also below the earlier 108-request CORRECT p50/p95 of 2753 / 4312 ms, but those samples are not identical. Do not claim a statistically demonstrated absence of regression.

The gate itself, including fresh SQLite evidence/parent reads and prompt-window token counting, measured **3.584 ms p50 / 5.180 ms p95** over 300 in-process checks on the three actual smoke-test prompts; max 18.341 ms (`part1_gate_measurement.json`). In the 36-request benchmark, 12 gated requests measured **7.643 ms p50 / 8.491 ms p95**; this is a very small operational sample. Sentence-sized passages are persisted with their source-chunk hashes to preserve verbatim checking without the larger full-chunk prompts observed in the initial implementation. This is a provenance and latency check, not an answer-quality evaluation.

## Interleaved Part 1 latency re-measurement

`scripts/bench_interleaved.py --pairs 30` compared the exact pre-Part-1 commit `67b3ab8` (the requested `wip: latency changes` commit) in a separate worktree with the current gated pipeline. Thirty pairs used the same narrative question, the same seven artifacts, disabled answer caches and an artifact-prefix warm-up before each request. Order was balanced: 15 baseline-first and 15 current-first. All 30 pairs generated on both paths. Servers shared the same Ollama service and machine; this is a short local test, not a production load test. The current process included the Part 2 scorer. Raw timing-only records are in `part2_interleaved.jsonl`.

| Measurement | Baseline p50 / p95 | Current p50 / p95 |
| --- | ---: | ---: |
| HTTP request to first SSE token | 1977.99 / 3097.80 ms | 1994.92 / 2972.36 ms |
| Retrieval | 231.28 / 260.86 ms | 225.71 / 256.03 ms |
| Integrity gate | not present | 5.27 / 5.56 ms |
| Ollama prompt evaluation | 1728.73 / 2818.04 ms | 1724.52 / 2694.89 ms |
| Ollama output generation | 4978.93 / 5776.91 ms | 4940.46 / 6001.15 ms |

The observed TTFT median increased **16.93 ms** and p95 decreased **125.44 ms** in this sample. The separately timed gate accounts for roughly 5 ms at the median; retrieval and model prefill fluctuated in the opposite direction. Stage medians are not additive and these samples do not prove that a small latency regression is absent under all workloads or future machine conditions. The earlier full-chunk experiment is not the current sentence-span implementation.

## Next-question scoring overlap

A separate four-artifact paired check alternated a generated narrative question started immediately after a preceding structured answer's `done` event with the same generated question after a two-second idle period. A single-thread int8 ONNX relevance model and low-priority scoring worker were active. Scoring was still running at all four immediate request starts; the previous score appeared 17.52–290.69 ms after `done`. Immediate TTFT p50/p95 was **2367.03 / 3199.91 ms**; idle was **2306.64 / 2863.53 ms**. One idle request benefited from an unusually short 330.87 ms TTFT, consistent with prompt cache variation, so the four-pair sample cannot isolate scoring cost or prove no slowdown. Raw rows are in `part2_score_impact.jsonl`.

## Part 3 local-only latency subset

The existing `scripts/bench_latency.py --limit 18` was run once with web disabled on both the exact pre-Part-3 commit `092667b` and the updated code. Six matched questions per type produced these request-to-first-token medians: field **0.40 → 0.34 ms**, narrative **1820.62 → 1910.64 ms**, and off-topic **183.95 → 176.68 ms**. All paired initial branches matched. These sequential, small samples are confounded by CPU and model cache state; they do not establish a stable speedup or absence of regression. Raw JSONL and summaries are in `docs/part3_baseline_latency_results.jsonl`, `docs/part3_baseline_latency_summary.json`, `docs/part3_local_latency_results.jsonl`, and `docs/part3_local_latency_summary.json`.

## Voice model residency check

Four matched narrative requests before lazy Whisper loading had TTFT p50 **3166.03 ms**; four after loading tiny.en had p50 **3245.15 ms**. Loading and transcribing the first synthetic WAV took **1973.54 ms**. All eight chat requests used the local generated-answer path. The small sequential sample is insufficient to establish whether Whisper has no effect on chat latency; see `voice_ttft_results.jsonl` and `voice_report.md`.

## Answer-score overhead and live panel check (2026-12-08)

The app was restarted on v2 at `localhost:5174` / API `127.0.0.1:8001`, with Ollama warm. Twenty real `/api/chat` SSE questions were sent across five artifacts (two catalogue-field questions and two narrative questions per artifact; web disabled). Twelve returned a local RAG answer and eight returned a refusal. The score values varied: local answers showed faithfulness **100%** and estimated accuracy **40% or 54%**; refusals correctly showed N/A. The current path had no structured fast-path responses in this sample.

The additive `scores.scoring_ms` timing includes each answer's support checks and any retry/filter rescoring. Across all 20 requests, median/p95 scoring time was **4.75 / 26.43 ms**; for the 12 local RAG answers it was **7.64 / 116.89 ms** (max **241.26 ms**). The measured local-RAG median is below the **150 ms** target; the one high outlier means a strict all-request latency guarantee is not established. The per-request records are in the ignored local file `logs/live-20-scoring.jsonl`.

Request-to-first-token latency for those 12 live local RAG answers had p50/p95 **4.28 / 10.98 s** (max **16.29 s**). The new 192-row held-out run and its previous run had local-RAG p50/p95 **8.03 / 24.08 s** and **4.41 / 6.44 s** respectively, but those sequential samples were not paired and machine load differed. The 20-request sample's p50 is close to the prior 4.41 s baseline, while its p95 still has a long tail. These measurements do not establish that there is no end-to-end TTFT regression.
