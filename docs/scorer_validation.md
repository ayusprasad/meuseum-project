# Sentence-support scorer validation

The deployed method is `lexical_entity_v1`, a **lexical overlap, exact entity and simple negation check**, not semantic entailment. It splits answers into sentences, removes page citations, requires every detected number and capitalized name to occur in the evidence, requires token overlap of at least **0.72**, and compares negation with the most overlapping source sentence. Faithfulness is the percentage of answer sentences passing these checks. A refusal has no factual sentences to score; its payload uses 100 by convention and `estimated_accuracy: null`, and the interface displays the refusal reason rather than the number.

The UI labels the score **"Faithfulness (automatic check)"** to avoid implying validated semantic entailment.

## Synthetic validation (Part 2 baseline)

`python scripts/validate_scorer.py` deterministically generated **345 labelled pairs from 80 artifacts**, separated by artifact: 173 pairs from 40 artifacts for threshold tuning and 172 from 40 different artifacts held out.

| Held-out category | Pairs | Correct unsupported detections / total unsupported |
| --- | ---: | ---: |
| Verbatim supported | 40 | 40/40 correctly supported |
| Number/name swapped | 40 | 40/40 |
| Fabricated | 40 | 40/40 |
| Other artifact | 40 | 40/40 |
| Added negation | 12 | 12/12 |

For detecting unsupported sentences on this synthetic swap set: **accuracy 100% (172/172), precision 100% (132/132), recall 100% (132/132)** (TP=132, FP=0, TN=40, FN=0). These synthetic cases do not establish real-world accuracy.

## Scorer reality check (Part 5.6)

`python scripts/scorer_reality_check.py` tested `lexical_entity_v1` separately on **(a)** real non-refusal held-out answers (`n=126`, 18 deterministic wrong/hallucinated failures vs 108 correct non-hallucinated answers) and **(b)** 125 hand-templated cases from `data/museum.db` (`docs/scorer_hard_negatives.jsonl`: 100 hard negatives across 5 failure classes + 25 true paraphrases).

### (a) Real held-out answers (`n=126`)

| Threshold | TP | FP | TN | FN | Precision | Recall | False-positive rate | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Any unsupported claim (`faithfulness < 100%`) | 17 | 0 | 108 | 1 | 100.0% | 94.4% | 0.0% | 0.971 |
| UI/voice cutoff (`faithfulness < 72%`) | 15 | 0 | 108 | 3 | 100.0% | 83.3% | 0.0% | 0.909 |

### (b) Hand-templated hard negatives + true paraphrases (`n=125`)

| Category | Flagged / Total | Expected |
| --- | ---: | --- |
| `wrong_relation` (context words only, e.g., inverted buyer/seller) | 0/20 | Unsupported (hard negative) |
| `dropped_negation` (dropped `not`/`never` from real sentences) | 20/20 | Unsupported (hard negative) |
| `wrong_attribution` (swapped real entities within same artifact) | 0/20 | Unsupported (hard negative) |
| `unit_or_magnitude` (`cm` ↔ `m`) | 20/20 | Unsupported (hard negative) |
| `other_artifact` (claim from another artifact) | 20/20 | Unsupported (hard negative) |
| `true_paraphrase` (faithful reworded details) | 4/25 | Supported (false positives) |

Overall on `(b)`: **TP=60, FP=4, TN=21, FN=40** -> **Precision 93.8% (60/64), Recall 60.0% (60/100), False-positive rate 16.0% (4/25), F1 0.732**.

Combined recall across `(a) + (b)` was **65.3% (77/118)**, below the 70% threshold. `lexical_entity_v1` completely missed **wrong-relation (0/20)** and **wrong-attribution (0/20)** errors whenever all words and entities appeared somewhere in the artifact's context.

### Time-boxed NLI second-pass experiment (rejected)

Because combined recall was 65.3% (<70%), we evaluated adding an int8 quantized `cross-encoder/nli-MiniLM2-L6-H768` (`onnx/model_quint8_avx2.onnx`, 1 CPU thread) second pass only on sentences that passed `lexical_entity_v1`, matching against top-2/top-3 lexically overlapping context sentences:

1. **Entailment + contradiction (`contra >= 0.45 or entail < 0.35`, top-2)**: raised combined `(a)+(b)` recall to **97.5%** (detecting 18/20 `wrong_relation` and 19/20 `wrong_attribution`), mean/max second-pass latency `294.3 / 1068.1 ms`, **but increased false positives by +100.0 pp on real answers (108/108 FP) and +36.0 pp on true paraphrases (13/25 FP)** because structured record templates and condensed sentences scored as neutral rather than strictly entailed.
2. **Contradiction-only (`contra >= 0.70` and `contra > entail`, top-3)**: detected 14/20 `wrong_relation` and 11/20 `wrong_attribution` (hard-negative recall **85.0%**, real-answer recall **100.0%**), **but still increased false positives by +6.5 pp on real answers (7/108 FP) and +32.0 pp on true paraphrases (12/25 FP)**.

Both NLI variants exceeded the **+5 percentage point false-positive limit**, so the NLI second pass was **not shipped**. Production retains `lexical_entity_v1` with its explicit limitations documented here and in the UI (`"Faithfulness (automatic check)"`): it catches missing entities, unit swaps, dropped negations, and off-artifact claims, **but does not catch inverted relations or swapped attributions among entities already present in the context**.
