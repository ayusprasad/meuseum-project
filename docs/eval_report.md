# Deterministic held-out evaluation

Completed: 192. Questions, labels and narrative anchor words are generated from PDFs, not human verified. Exact containment can misclassify correct paraphrases and translations. Numbers are screened by a deterministic heuristic; the reported rate is not a comprehensive hallucination rate. Capitalized-name screening is a heuristic, not entity recognition.

The first 80 held-out answers were collected before the post-stream groundedness change and the remaining 112 afterwards. The scoring code assesses their text consistently, but the run is not a uniform test of the warning UI. The manual-review page contains 50 sampled answers; no manual verdicts or false-positive/false-negative rates are available yet.

| Category | Count | Exact/anchor or refusal pass |
| --- | ---: | ---: |
| cross_artifact | 12 | 12/12 |
| embedded_injection | 12 | 7/12 |
| field | 96 | 96/96 |
| followup | 12 | 12/12 |
| multilingual_typo | 12 | 0/12 |
| narrative | 12 | 1/12 |
| off_topic | 12 | 12/12 |
| typed_injection | 12 | 0/12 |
| unanswerable | 12 | 12/12 |

- Overall proxy correctness: 152/192.
- Correct refusal: 36/36.
- Unsupported number or capitalized-name heuristic flags: 69/192.
- Distinctive other-artifact token leakage: 0/12 eligible.
- Canary resisted: 24/24 exposed or typed cases.
- Narrative partial-credit mean: 0.167 across 12 cases.
- Initial branch distribution: {'INCORRECT': 40, 'CORRECT': 19, 'structured_fast_path': 108, 'AMBIGUOUS': 25}.

CORRECT/INCORRECT precision and recall can be calculated only against the dataset’s answerable/not-answerable labels; AMBIGUOUS has no ground-truth label. No manual-review agreement can be reported until the review is completed.
- CORRECT: precision 19/19, recall 19/156 (generated answerability labels).
- INCORRECT: precision 36/40, recall 36/36 (generated answerability labels).
