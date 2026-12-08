# Anonymous MySQL Q&A logging

MySQL analytics are separate from the SQLite artifact catalog and disabled by default in `.env.example`. The local setup helper generates a dedicated app password, applies the numbered migrations, and stores the app credentials and session salt only in the Git-ignored `.env`. Root authentication is accepted only from a temporary environment variable or a hidden prompt; it is never written to the project.

The `/api/chat` generator queues a single row after its final answer and scores are available. A bounded background thread performs MySQL writes and schema migration. When MySQL is unavailable, sanitized events are appended to `logs/qa_buffer.jsonl`; the worker retries and replays them. Email addresses, phone numbers, and common credential patterns are redacted before either database or buffer persistence. Session IDs are HMAC-SHA256 hashes using the local salt. IP addresses and device identifiers are not included.

`POST /api/feedback` queues thumbs-up/down feedback against the Q&A ID returned in the `scores` event. The chat shows the anonymous-storage notice only when `MYSQL_ENABLED=true`. Migration v3 records whether a question queried other artifacts, the actual artifact for every source, and one `upload_log` event per processed file. `python -m analytics.report` exports CSVs from all eleven insight views; `python -m analytics.purge` applies the configured retention period (default 365 days) to MySQL and buffered events.

## Verification

- Unit and live-endpoint tests cover redaction, sources and score fields, chat success while MySQL is unavailable, local buffering/replay, feedback, retention, and the required view definitions.
- A 100-request foreground micro-measurement with a simulated 250 ms database connect delay measured row preparation at **0.090 ms p50 / 0.147 ms p95**, preparation plus enqueue at **0.113 ms p50 / 0.177 ms p95**, and incremental enqueue cost at **0.022 ms p50 / 0.035 ms p95**. These measure the nonblocking logging work, not full model TTFT.
- Live MySQL is bound to localhost and the dedicated account connects. Schema version 3 and all four new views were applied and queried. Three real chats on original artifacts produced one Q&A row each with sources. A runtime upload produced `upload_log` and a subsequent answer produced Q&A and source rows; a cross-artifact answer produced `roamed=1` and a source row for the other artifact. See [roaming verification](roaming_rag.md).
