# Progress

## DONE (verified)

- Step 0: initialized Git and committed the existing workspace as `wip: latency changes (unverified)`. Secrets, generated indexes, model weights and dependencies remain ignored.
- Step 0: existing tests: 17 passed; configured local generation and fast-model JSON smoke requests completed successfully on this machine.

## PARTIAL

- Stable artifact prefix, evidence budgets, warm endpoint, field path and status events exist; full end-to-end and concurrency verification remain outstanding.
- The 400-question dataset and an older judge-based evaluation script exist. The latter is not acceptable as a deterministic evaluation.
- Existing timing and earlier baseline evidence are recorded in `docs/prompt_profile.md` and `docs/local_llm.md`.

## TODO

- Step 1: bound corrective LLM calls and regression-test each branch.
- Step 2: verify warm deduplication, field path and status UI.
- Step 3: run the specified latency and retrieval comparison benchmarks.
- Step 4: replace the judge with deterministic grading, run evaluation and generate review material.
- Steps 5–8: groundedness, launcher, browser verification and hardening; consider OpenVINO only if the specified measured gate is met.
