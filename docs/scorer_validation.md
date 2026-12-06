# Sentence-support scorer validation

The deployed method is `lexical_entity_v1`, a **lexical overlap, exact entity and simple negation check**, not semantic entailment. It splits answers into sentences, removes page citations, requires every detected number and capitalized name to occur in the evidence, requires token overlap of at least **0.72**, and compares negation with the most overlapping source sentence. Faithfulness is the percentage of answer sentences passing these checks. A refusal has no factual sentences to score; its payload uses 100 by convention and `estimated_accuracy: null`, and the interface displays the refusal reason rather than the number.

The candidate [cross-encoder/nli-MiniLM2-L6-H768](https://huggingface.co/cross-encoder/nli-MiniLM2-L6-H768) is a real NLI model with contradiction, entailment and neutral labels. The int8 AVX2 ONNX model was downloaded and loaded locally. On this PC with one ONNX CPU thread, one/three/six short pairs took **114.4 / 287.0 / 646.2 ms** for a single cold measurement. Six short pairs already exceeded the 400 ms target before context lookup, so production uses the explicit lexical fallback. This is not a full NLI benchmark or a claim that the model cannot be optimized further. The same MiniLM retrieval cross-encoder in a separate single-threaded int8 ONNX session supplies the question-to-answer relevance feature when available; otherwise the payload identifies a lexical relevance proxy. Estimated accuracy uses hand-set weights and is **uncalibrated**, not a ground-truth accuracy measurement.

## Synthetic validation

`python scripts/validate_scorer.py` deterministically generated **345 labelled pairs from 80 artifacts**, separated by artifact: 173 pairs from 40 artifacts for threshold tuning and 172 from 40 different artifacts held out. Each artifact contributes a literal source sentence, a sentence with a number or name replaced, a fabricated sentence, and a sentence from another artifact. Where a suitable verb was present, an added-negation sentence was also generated. The tuning search tried overlap thresholds 0.40–0.94 in steps of 0.02 and maximized unsupported-detection F1; tied values were resolved toward 0.72. `scorer_validation_pairs.jsonl` contains the generated examples and `scorer_validation.json` contains counts.

| Held-out category | Pairs | Correct unsupported detections / total unsupported |
| --- | ---: | ---: |
| Verbatim supported | 40 | 40/40 correctly supported |
| Number/name swapped | 40 | 40/40 |
| Fabricated | 40 | 40/40 |
| Other artifact | 40 | 40/40 |
| Added negation | 12 | 12/12 |

For detecting unsupported sentences overall: **accuracy 100% (172/172), precision 100% (132/132), recall 100% (132/132)**, with TP=132, FP=0, TN=40 and FN=0. These are *synthetic* labels and highly constrained cases: supported sentences are copied verbatim, the fabricated sentence is repeated, and altered entities are conspicuous. Results do not establish real-world accuracy. For example, swapping the roles in “John defeated Mary” / “Mary defeated John” preserves all words and entities and can fool this method. The detector can also miss semantic contradictions, implicit facts, paraphrases and entity boundaries; human review and broader validation remain needed.
