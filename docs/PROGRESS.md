# Progress

## DONE (verified)

- Step 0: initialized Git and committed the existing workspace as `wip: latency changes (unverified)`. Secrets, generated indexes, model weights and dependencies remain ignored.
- Step 0: existing tests: 17 passed; configured local generation and fast-model JSON smoke requests completed successfully on this machine.
- Step 1: constrained corrective calls; explicit off-topic and very-low-scoring questions refuse without an LLM call, ambiguous questions use one grader, and borderline incorrect questions use at most one rewrite followed by conservative refusal. Existing branch tests and an off-topic regression pass; full suite: 18 passed. This conservatively sacrifices answers recovered only by rewrite, a quality trade-off requiring evaluation.
- Step 2: warm scheduling, in-flight exclusion, deduplication and missing-artifact behavior pass simulated API tests; the field fast path returns a cited answer with no LLM call, and its status event precedes tokens in the test. Relevant suite: 14 passed; frontend typecheck and production build passed. Source-chip and typing-indicator rendering and actual warm cache improvement remain unverified in a browser.
- Step 3: 108-request latency benchmark and corrected 36-request budget sweep completed. Fast-path p95 1.15 ms in-process; warm narrative p50/p95 2712/4528 ms and feedback p95 419.5 ms missed requested targets. Three-candidate reranking retained: paired 2-vs-3 initial-label agreement was 21/24, below 99%. See `docs/local_llm.md`, `docs/latency_analysis.json` and JSONL data. The initial budget assignment was confounded; the separately corrected sweep is also confounded by refusals and does not establish accuracy equivalence.
- Step 4: regenerated the 400-question dataset with automatically extracted narrative anchor words, recalibrated on 208 calibration questions (`T_very_low=0.00001267166202395207`, `T_low=0.000024650301083548128`, `T_high=0.0013155080333820098`), replaced the model judge with deterministic heuristics, and passed 3 scorer tests. The stratified 80-question held-out pilot is running in the background, checkpointing to `docs/deterministic_heldout.jsonl`; its results and human review are not yet available. Resume with `python scripts/eval.py --pilot --resume`, then `python scripts/eval.py --resume` and `python scripts/eval.py --split calibration` for remaining cases. Anchor and capitalized-name checks are proxies requiring human review.
- Step 5: added an after-stream number and capitalized-name surface check in a worker thread, a groundedness object in `done` and the debug trace, and a conditional frontend warning. Five focused tests and the frontend build pass. False-positive and false-negative rates are unmeasured and require labelled reviews; surface matching cannot establish semantic grounding. The currently running pilot started before this change and cannot validate it.
- Step 6: `./scripts/dev.ps1` checked local Ollama, started both services, waited for model warm-up, and served the guide and proxied API successfully. Production Vite preview served an artifact route and proxied its API. HTTPS configuration and documentation exist but a physical phone test has not been run.
- Step 7: 10/10 headless Chromium checks passed, including fake camera scan, denied camera/upload, drag/drop, clipboard paste, unknown QR with active camera, artifact details, field and narrative chat, scan reset and desktop/iPhone/Android viewports. Screenshots inspected; the mobile detail table spacing was fixed. This is simulated hardware, not a physical phone test. The scripted narrative check verifies the answer appears, not per-token paint timing.

## PARTIAL

- Stable artifact prefix, evidence budgets, warm endpoint, field path and status events exist; full end-to-end and concurrency verification remain outstanding.
- The deterministic held-out pilot and full evaluation are incomplete; no final hallucination or leakage rate or human-review agreement has been established.
- Existing timing and earlier baseline evidence are recorded in `docs/prompt_profile.md` and `docs/local_llm.md`.

## TODO

- Step 4: complete and inspect pilot, run remaining chunks, and review the generated manual-review page.
- Steps 5–8: measure groundedness errors and complete hardening; the OpenVINO gate is triggered by the measured latency miss, but the spike has not been run.
