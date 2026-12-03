# Baseline prompt profile

Measured before the prompt and context changes, with the local model resident. Prompt-token counts and prefill/load durations are Ollama's reported values; multiple numbers are consecutive rewrite/grading calls. A dash would indicate no generation, but the three refusal rows still made two fast calls. Queue time is not directly exposed by these fields, and must not be inferred as a measured value from the remainder.

| Case | Artifact | Prompt tokens per call | Prefill ms per call | Load ms per call | Retrieval ms | First-token ms |
| --- | --- | --- | --- | --- | ---: | ---: |
| Factual | CMA-159840 | 181 | 743 | 5.5 | 110.81 | 1131.8 |
| Factual | CMA-101358 | 212 | 1017 | 7.8 | 131.01 | 1169.3 |
| Factual | CMA-102578 | 265 | 49 | 7.6 | 127.88 | 200.9 |
| Factual | CMA-103669 | 207 | 68 | 16.3 | 324.35 | 434.3 |
| Factual | CMA-105998 | 159 | 48 | 4.7 | 407.34 | 483.4 |
| Narrative | CMA-159840 | 751 | 51 | 13.2 | 155.70 | 246.5 |
| Narrative | CMA-101358 | 72, 786 | 132, 54 | 7.9, 8.6 | 142.55 | 1307.8 |
| Narrative | CMA-102578 | 73, 659 | 141, 53 | 9.2, 6.3 | 166.41 | 1323.6 |
| Narrative | CMA-103669 | 624 | 51 | 7.6 | 154.02 | 242.8 |
| Narrative | CMA-105998 | 71, 618 | 128, 52 | 10.0, 7.0 | 142.52 | 1264.6 |

The three two-call narrative cases refused rather than answering, so their timings are not successful-answer latency. The first pass, saved separately in `prompt_profile_before_generation_only.json`, showed an uncached CMA-103669 narrative request with 624 reported prompt tokens, 4,294 ms of prompt evaluation and 4,492 ms to first token. The second pass above reported the same 624 prompt tokens but only 51 ms of prompt evaluation and 243 ms to first token. This supports prefill and cache state as major causes of slow requests, but Ollama did **not** show a drop in `prompt_eval_count` for that repeated request. Both profiles showed the same model resident before and after; the per-call reported load durations were small, so there is no evidence of a model reload in these samples.

## Small evidence-budget sweep

Five PDF-derived questions were run once at each budget with a rotated order. Required-fact containment is an automatic proxy, not a factuality audit. Latencies include measured retrieval but are strongly affected by prefix/context cache reuse, so these five observations per budget are not a reliable comparison of uncached latency.

| Evidence budget | Median first-token ms | Required facts present in evidence | Required facts present in answer | Length-limit stops |
| ---: | ---: | ---: | ---: | ---: |
| 250 | 786 | 5/5 | 5/5 | 0/5 |
| 350 | 1474 | 5/5 | 5/5 | 0/5 |
| 500 | 244 | 5/5 | 5/5 | 0/5 |
| 800 | 235 | 5/5 | 5/5 | 0/5 |

All budgets retained the hand-selected facts in this small set; the cache effects prevent identifying a defensible latency knee. The implementation therefore uses a provisional 350-token ordinary budget and 500-token budget for explicitly broad questions, rather than claiming a proven optimum. The Qwen tokenizer enforces the evidence cap; if the tokenizer is absent the code uses a conservative UTF-8 byte bound. See `context_budget_sweep.json` for individual prompts, answers, model timing and finish reasons.
