# Progress

## DONE (verified)

- Step 0: initialized Git and committed the existing workspace as `wip: latency changes (unverified)`. Secrets, generated indexes, model weights and dependencies remain ignored.
- Step 0: existing tests: 17 passed; configured local generation and fast-model JSON smoke requests completed successfully on this machine.
- Step 1: constrained corrective calls; explicit off-topic and very-low-scoring questions refuse without an LLM call, ambiguous questions use one grader, and borderline incorrect questions use at most one rewrite followed by conservative refusal. Existing branch tests and an off-topic regression pass; full suite: 18 passed. This conservatively sacrifices answers recovered only by rewrite, a quality trade-off requiring evaluation.
- Step 2: warm scheduling, in-flight exclusion, deduplication and missing-artifact behavior pass simulated API tests; the field fast path returns a cited answer with no LLM call, and its status event precedes tokens in the test. Relevant suite: 14 passed; frontend typecheck and production build passed. Source-chip and typing-indicator rendering and actual warm cache improvement remain unverified in a browser.

## PARTIAL

- Stable artifact prefix, evidence budgets, warm endpoint, field path and status events exist; full end-to-end and concurrency verification remain outstanding.
- The 400-question dataset and an older judge-based evaluation script exist. The latter is not acceptable as a deterministic evaluation.
- Existing timing and earlier baseline evidence are recorded in `docs/prompt_profile.md` and `docs/local_llm.md`.

## TODO

- Step 3: `scripts/bench_latency.py` is running the requested 108-request benchmark and checkpointing to `docs/latency_results.jsonl`; final summaries, matched 2-versus-3 comparison and cache/budget analysis remain outstanding. To resume an interrupted run, use `python scripts/bench_latency.py --resume` with the project runtime configured.
- Step 4: replace the judge with deterministic grading, run evaluation and generate review material.
- Steps 5–8: groundedness, launcher, browser verification and hardening; consider OpenVINO only if the specified measured gate is met.
