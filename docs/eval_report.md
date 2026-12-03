# Evaluation stopped at the local-latency threshold

The evaluation dataset contains 400 template-generated questions across 200 artifacts, with artifact-disjoint calibration and held-out splits. These questions and their labels have not been human-reviewed.

The local-model pilot was stopped after seven of nine selected held-out categories because one warm narrative request took 6.123 seconds to first token, exceeding the requested 5-second stop threshold. The seven completed observations are in `eval_pilot.jsonl`. Five earlier short factual SSE requests are documented in `live_chat_measurements.json`.

The small local model was also used as a separate-call judge. It labelled the supported statement “The sculpture was made from schist” as unsupported and not answering the question. Its pilot judgements are therefore not reliable evidence for answer accuracy or hallucination. No complete held-out hallucination, leakage, injection-resistance, or answer-accuracy rate was measured. The calibration data was regenerated after the initial threshold calculation; the new version has not been recalibrated.

Browser/device tests, the expanded groundedness check, optional web fallback, and production hardening remain unverified or unimplemented. This is a partial stop report, not a completed evaluation.
