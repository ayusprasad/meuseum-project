# Docker packaging report

Date: 2026-12-11. Canonical checkout: `C:\Users\ayush\.codex\worktrees\museum-next\museum` (`feat/lan-hosting`). The Desktop `main` checkout is the frozen v1 and has no manager dashboard source. The canonical checkout has a SQLite database with 200 original and 12 uploaded artifacts, plus vector indexes, images, QR codes, and local model snapshots. Only the originals enter `docker/build-content/`.

| Check | Result | Evidence |
| --- | --- | --- |
| Docker in the user's PowerShell | PASS, user reported | Docker Desktop 4.101.0, Linux/amd64, Compose 5.8.1, 16 CPUs, 1.915 GiB assigned. |
| Docker from Codex's command environment | BLOCKED | `docker` is not on PATH; the standard Docker Desktop executable path is absent, including in elevated execution. Desktop control initialization failed. |
| Original collection snapshot | PASS | `scripts/docker_prepare.py` produced exactly 200 original artifact rows and 200 vector index entries with 880 hashed content files; local uploaded records, web caches, and runtime traces were excluded. |
| Docker image build and application startup | UNVERIFIED | This workspace cannot reach Docker Desktop's CLI or daemon. `images.tar` and the Desktop transfer folder have not been created. |
| MySQL dashboard views and manager bootstrap in containers | UNVERIFIED | Docker services could not run. MySQL is required by the current manager dashboard, so Compose includes a database service. |
| Clean-room transfer, offline mode, fault injection, parity and memory use | UNVERIFIED | These require running containers. No results or timings are claimed. |
| Static PowerShell/Python parse | PASS | PowerShell parser reported 0 errors for the authored scripts; Python AST parse passed. |
| Existing manager test file | FAIL (unrelated worktree edits) | `pytest tests/test_access_dashboard.py -q -x --tb=short`: 21 passed, then `test_dashboard_validator_and_seeded_intents_exact_sql` failed because the query expected a copper answer but the uncommitted dashboard planner returned a bronze material list. The Docker package did not modify this planner. |

The Linux image uses `requirements.txt` because the existing `requirements.lock` contains a Windows wheel file URL and omits Linux-only inference packages. Dependency and base image revisions need a real Docker build before portability can be claimed. The copied SQLite snapshot starts as mutable state in a named volume; the image holds the immutable seed. The optional HTTPS and GPU overrides have not been tested. The Compose app accepts MySQL host `db` only when `DOCKER_CONTAINER=true`; native localhost-only behavior remains unchanged.
