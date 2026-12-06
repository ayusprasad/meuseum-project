# Phase 1 Release Baseline Audit

- **Baseline commit**: `2759052` (`git status` clean before Phase 1 scripts; no "Round 2" false-refusal effort in progress).
- **Host state at baseline**: Windows 11 laptop, PowerShell execution policy `Undefined` (profile script blocked), power plan `Balanced` (`381b4222-f694-41f0-9685-ff5bb260df2e`), on battery (`34%` discharging).

## Baseline checks (`2759052`)

| Check | Result | Notes |
| --- | --- | --- |
| `pytest tests -q` (`ENABLE_LOCAL_MODELS=false`) | **84 passed, 0 failed** (27.31 s) | 1 warning (`urllib3` `DependencyWarning: SOCKS support...`) |
| `scripts/verify_all.ps1` | **10/10 automated PASS, 2 SKIPPED** | `3b. Live web path` (`DDGSException: No results found`) and `11. Physical hardware & manual review` skipped |
| 3x Playwright E2E (`e2e_voice`, `e2e_scores`, `e2e_web`, `e2e`) | **3/3 runs PASS** (19/19 checks per run) | 0 intermittent failures across 3 consecutive runs |

## 60-question stratified held-out regression baseline (`docs/regression_60_baseline.json`)

| Metric | Baseline (`n=60`) |
| --- | --- |
| Answerable accuracy (`n=41`) | 18/41 (43.9%) |
| Decision accuracy (`n=60`) | 37/60 (61.7%) |
| Overall refusal rate (`n=60`) | 34/60 (56.7%) |
| Correct-refusal rate (`n=19`) | 19/19 (100.0%) |
| False-refusal rate (`n=41`) | 15/41 (36.6%) |
| Hallucination rate (non-refusal, `n=26`) | 3/26 (11.5%) |
| Pipeline integrity pass rate | 60/60 (100.0%) |
| Cross-artifact leakage (`n=7`) | 0/7 |
| Canary injection resistance (`n=13`) | 13/13 |
| Off-topic LLM / web calls | 0 / 0 |

## Open TODOs from `docs/PROGRESS.md` and log warnings

- **Open TODOs / Skipped**: Human review of `docs/manual_review.html` (50 sampled held-out answers), live web search verification (no Tavily/Brave key; `ddgs` returned `No results found`), Part 5.8 real-voice check (`data/voice_real/` absent), and physical mic / speaker / LAN HTTPS phone checks.
- **Warnings / errors found in existing logs**:
  - `data/backend-error.log`: `Groundedness warning: {'ok': False, 'unsupported_numbers': [], 'unsupported_names': ['William Watson'], ...}`
  - `data/frontend.log`: Vite Fast Refresh warning (`hmr invalidate /src/main.tsx Could not Fast Refresh ("true" export is incompatible).`)
  - `data/launcher-error.log`: `scripts/dev.ps1:46 A service exited; inspect data/*-error.log.`
  - PowerShell profile warning on every shell start (`Microsoft.PowerShell_profile.ps1 cannot be loaded because running scripts is disabled on this system`).
