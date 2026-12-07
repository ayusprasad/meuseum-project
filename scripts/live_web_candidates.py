"""Find additional real web-path rows from the held-out artifact questions."""
import json
from pathlib import Path

import httpx

from scripts.live_web_task_proof import chat

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work" / "web_candidates.jsonl"
SKIP = {"CMA-157009", "CMA-109541", "CMA-144280", "CMA-152440", "CMA-142277", "CMA-137198", "CMA-146117", "CMA-139734", "CMA-143165", "CMA-149037"}


def main():
    rows = []
    artifacts = []
    for line in (ROOT / "data" / "web_eval_dataset.jsonl").read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if item["artifact_id"] in SKIP or item["artifact_id"] in {x["artifact_id"] for x in artifacts}:
            continue
        artifacts.append(item)

    questions = [
        "What later artistic movements or artists were influenced by this artwork or its tradition?",
        "How do art historians outside this museum compare this object to similar works in other collections?",
        "What broader historical events were happening in this culture around the time the object was made?",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=False) as client:
        for item in artifacts:
            success = None
            for question in questions:
                result = chat(client, "B", item["artifact_id"], question, True)
                score = result.get("scores", {})
                passed = (
                    result.get("path") == "corrective_rag_web"
                    and result.get("web_used") is True
                    and bool(result.get("urls"))
                    and result.get("integrity", {}).get("passed") is True
                    and result.get("answer", "").startswith("This isn't in the museum's records; based on web sources:")
                    and score.get("status") == "ready"
                    and isinstance(score.get("faithfulness"), (int, float))
                    and bool(score.get("sources", {}).get("web"))
                )
                print(("PASS" if passed else "MISS"), item["artifact_id"], question[:28], result.get("path"), result.get("provider"), result.get("web_used"), score.get("faithfulness"), result.get("total_ms"), flush=True)
                if passed:
                    result["verified"] = True
                    result["evaluation_id"] = item["artifact_id"] + "-live-web"
                    success = result
                    break
            if success:
                rows.append(success)
                with OUT.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(success, ensure_ascii=False, separators=(",", ":")) + "\n")
                if len(rows) >= 8:
                    break
    print("SAVED", len(rows), OUT, flush=True)


if __name__ == "__main__":
    main()
