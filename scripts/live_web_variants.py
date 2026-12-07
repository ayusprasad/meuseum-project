"""Exercise alternate held-out questions and retain real web-path traces."""
import json
from pathlib import Path

import httpx

from backend.app.rag.trace import find_trace
from scripts.live_web_task_proof import chat

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work" / "web_variants.jsonl"
ATTEMPTED = {
    ("CMA-157009", 1), ("CMA-109541", 1), ("CMA-144280", 1), ("CMA-152440", 1),
    ("CMA-142277", 2), ("CMA-137198", 2), ("CMA-146117", 2), ("CMA-139734", 3),
    ("CMA-143165", 3), ("CMA-149037", 3),
}


def main():
    OUT.unlink(missing_ok=True)
    seen = set()
    rows = []
    items = [json.loads(line) for line in (ROOT / "data" / "web_eval_dataset.jsonl").read_text(encoding="utf-8").splitlines()]
    with httpx.Client(follow_redirects=False) as client:
        for item in items:
            pair = (item["artifact_id"], int(item["id"].rsplit("-", 1)[1]))
            if item["artifact_id"] not in {x[0] for x in ATTEMPTED} or pair in ATTEMPTED or pair in seen:
                continue
            seen.add(pair)
            result = chat(client, "B", item["artifact_id"], item["question"], True)
            score = result.get("scores", {})
            source_trace = result.get("trace_excerpt", {}).get("web", {})
            original_id = source_trace.get("original_request_id")
            original_trace = find_trace(ROOT / "data", original_id) if original_id else None
            original_web = (original_trace or {}).get("web", {})
            fresh = result.get("provider_calls", 0) > 0 and result.get("cache_hit") is False
            cached_real = bool(original_id and original_web.get("used") and original_web.get("provider_calls", 0) > 0)
            passed = (
                result.get("path") == "corrective_rag_web" and result.get("web_used") is True
                and bool(result.get("urls")) and result.get("integrity", {}).get("passed") is True
                and result.get("answer", "").startswith("This isn't in the museum's records; based on web sources:")
                and score.get("status") == "ready" and isinstance(score.get("faithfulness"), (int, float))
                and bool(score.get("sources", {}).get("web")) and (fresh or cached_real)
            )
            if passed:
                result["verified"] = True
                result["cached_real_provenance"] = cached_real and not fresh
                result["original_provider"] = original_web.get("provider") if cached_real else result.get("provider")
                result["original_provider_calls"] = original_web.get("provider_calls") if cached_real else result.get("provider_calls")
                result["evaluation_id"] = item["id"]
                rows.append(result)
                with OUT.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
                print("PASS", item["id"], result["path"], result.get("provider"), "cached=" + str(result["cached_real_provenance"]), "faithfulness=" + str(score.get("faithfulness")), flush=True)
            else:
                print("MISS", item["id"], result.get("path"), result.get("provider"), "faithfulness=" + str(score.get("faithfulness")), flush=True)
            if len(rows) >= 5:
                break
    print("SAVED", len(rows), OUT, flush=True)


if __name__ == "__main__":
    main()
