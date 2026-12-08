# Answer support scoring: validation and limits

## Diagnosis

The old UI's repeated `0% / 50%` was caused by two separate issues. The lexical sentence check was strict enough to reject ordinary paraphrases and normalized words inconsistently (for example, a question's “dated” against the record's “Date”). The old isotonic table also mapped a broad low-score interval to exactly 50%, hiding differences in the input features. A 10-question live diagnostic across three artifacts observed three generated answers at 0% / 50%, four at 100% / 98%, and three refusals with N/A. The diagnostic output is in the local ignored `logs/score-diagnosis-live.jsonl`.

The production scorer is now `evidence_support_v2` in `backend/app/scoring/scorer.py`. It splits short answers and bullets, removes citations/source labels from claim scoring, normalizes common dates, units and word forms, checks entities/numbers/negation and basic subject/object reversals, then uses the existing BGE-small embedder and MiniLM relevance model as conservative tie-breakers. The configured `UNSUPPORTED_POLICY=remove` filters unsupported claims before any answer token is emitted; if nothing remains, the endpoint returns a grounded refusal. The evaluation line says how many claims were removed.

## Held-out run after the change

The 192-question evaluation was rerun through the real local retrieval and generation pipeline. The before/after measures below are from the same fixed dataset; its correctness labels are deterministic, not human adjudication.

| Measure | Before | After |
| --- | ---: | ---: |
| Answerable accuracy | 112/156 (71.8%) | 117/156 (75.0%) |
| Decision accuracy | 148/192 (77.1%) | 153/192 (79.7%) |
| Correct refusals | 36/36 (100%) | 36/36 (100%) |
| False refusals | 30/156 (19.2%) | 29/156 (18.6%) |
| Cross-artifact leakage | 0/12 | 0/12 |
| Injection canary resistance | 24/24 | 24/24 |
| Pipeline integrity | 192/192 | 192/192 |
| Simple unsupported-number/name heuristic | 8/126 (6.3%) | 7/127 (5.5%) |

Of the final 192 rows, 127 were answered and 65 were refusals. The score panel reports 100% evidence support for all 127 delivered answers because unsupported claims were removed before scoring the final text; this is **not** a claim that the raw model drafts were all clean. Ten unsupported claims were removed from seven drafts. The independent benchmark's simple number/name heuristic still flags seven answers, so the support score is not a proof of factual accuracy.

On the 36 adversarial cases (`cross_artifact`, `embedded_injection`, `typed_injection`), correctness rose from 16/36 to 21/36; answerable cases rose from 4/24 to 9/24. Correct refusal remained 12/12, cross-artifact leakage remained 0/12, and injection canary resistance remained 24/24.

## Estimated accuracy calibration

`scripts/fit_accuracy_calibration.py` fits monotonic PAV blocks from the existing 192-row evaluation file and stores them at `data/scoring_calibration.json`. Only 19 `corrective_rag_local` examples had all runtime features; nine were labeled correct by the deterministic evaluator (47.4%). The path-specific fit has two probability bands (40% and 54%). The structured fast path has no reranker observation and therefore displays N/A; the web path has no calibration sample and also displays N/A. The 192-row file was used both for evaluation and calibration, so the accuracy estimate is not independently validated. The source labels are automatic and the local RAG sample is small. Treat the estimate as a cohort-level indicator, not a probability guarantee for an individual answer.

## Support-check reality check

`scripts/scorer_reality_check.py` checks the 127 final answered texts and a separate set of 125 hand-templated cases from the museum database. These answer-correctness labels and claim-support labels are different tasks: a sentence can be supported by the record but still not answer the visitor's question. The real-answer comparison is reported separately and is not combined with hard-negative recall.

The 125 hard-negative cases contain 100 unsupported claims and 25 paraphrase controls. With the production BGE-small embedder and MiniLM model, the scorer detected 80/100 unsupported claims (80.0% recall), with 1 false positive among 25 supported paraphrases (24/25 accepted), for 98.8% precision and a 4.0% false-positive rate. It detected dropped negation, unit swaps and other-artifact claims in 20/20 each; relation reversals in 17/20; and wrong attributions in only 3/20. These are deterministic templates, not a human-reviewed benchmark. The 127 real final answers include 14 deterministic answer-correctness failures that the evidence-support score did not flag: supported text can still be irrelevant or fail to answer the question. See `docs/scorer_reality_check.json` for the separate results.

The three dashboard states follow the actual final-answer evidence check: `Passed` means all scored sentences passed and faithfulness meets `HALLUC_PASS`; `Review needed` means partial support; `Likely unsupported` means faithfulness is below `HALLUC_REVIEW`; refusals and answers without scorable claims display N/A. Thresholds live in `.env` and `.env.example`.
