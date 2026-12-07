"""Exercise the live /api/chat web path and save a compact, real SSE evidence set."""
import argparse
import json
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from backend.app.rag.trace import find_trace

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8000"
CASES = [
    ("A", "CMA-101358", "What materials were used?", True),
    ("B", "CMA-157009", "What later artistic movements or artists were influenced by this artwork or its tradition?", True),
    ("B", "CMA-144280", "What later artistic movements or artists were influenced by this artwork or its tradition?", True),
    ("B", "CMA-152440", "What later artistic movements or artists were influenced by this artwork or its tradition?", True),
    ("B", "CMA-137198", "How do art historians outside this museum compare this object to similar works in other collections?", True),
    ("B", "CMA-139734", "What broader historical events were happening in this culture around the time the object was made?", True),
    ("B", "CMA-111811", "What later artistic movements or artists were influenced by this artwork or its tradition?", True),
    ("B", "CMA-152440", "What broader historical events were happening in this culture around the time the object was made?", True),
    ("B", "CMA-142277", "What later artistic movements or artists were influenced by this artwork or its tradition?", True),
    ("B", "CMA-142277", "What broader historical events were happening in this culture around the time the object was made?", True),
    ("B", "CMA-137198", "What later artistic movements or artists were influenced by this artwork or its tradition?", True),
    ("C", "CMA-114974", "What is the weather forecast for Paris today?", True),
]


def parse_event(event, data):
    if not event or not data:
        return None
    value = "\n".join(data)
    try:
        value = json.loads(value)
    except json.JSONDecodeError:
        pass
    return event, value


def chat(client, group, artifact_id, question, allow_web=True):
    t0 = time.perf_counter()
    events = []
    event_name = None
    data_lines = []
    body = {
        "artifact_id": artifact_id,
        "question": question,
        "history": [],
        "session_id": "live-web-proof-" + uuid.uuid4().hex,
        "allow_web": allow_web,
    }
    with client.stream("POST", BASE + "/api/chat", json=body, timeout=httpx.Timeout(180, connect=10)) as response:
        if response.status_code != 200:
            raise RuntimeError(f"/api/chat returned HTTP {response.status_code}")
        for line in response.iter_lines():
            if line == "":
                parsed = parse_event(event_name, data_lines)
                if parsed:
                    events.append(parsed)
                event_name, data_lines = None, []
            elif line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        parsed = parse_event(event_name, data_lines)
        if parsed:
            events.append(parsed)
    wall_ms = round((time.perf_counter() - t0) * 1000, 2)
    payloads = {name: value for name, value in events if name != "token"}
    tokens = [value for name, value in events if name == "token" and isinstance(value, str)]
    done = payloads.get("done", {})
    trace_event = payloads.get("trace", {})
    pipeline = done.get("pipeline") or trace_event.get("pipeline") or {}
    score = payloads.get("scores", {})
    web = pipeline.get("web", {})
    urls = web.get("urls", [])
    answer = "".join(tokens)
    request_id = done.get("request_id") or trace_event.get("request_id")
    full_trace = find_trace(ROOT / "data", request_id) if request_id else None
    trace_web = dict((full_trace or {}).get("web", web))
    trace_web.pop("query", None)
    original_id = trace_web.get("original_request_id")
    original_trace = find_trace(ROOT / "data", original_id) if original_id else None
    original_web = (original_trace or {}).get("web", {})
    original_web = dict(original_web)
    original_web.pop("query", None)
    statuses = [value for name, value in events if name == "status"]
    initial_branch = (full_trace or {}).get("crag_label") or next((value.get("branch") for value in statuses if value.get("branch") != "searching_web"), None)
    result = {
        "group": group,
        "artifact_id": artifact_id,
        "question": question,
        "answer": answer,
        "path": pipeline.get("path"),
        "initial_branch": initial_branch,
        "provider": web.get("provider"),
        "provider_calls": web.get("provider_calls", 0),
        "original_provider": original_web.get("provider") if original_web.get("used") else None,
        "original_provider_calls": original_web.get("provider_calls", 0) if original_web.get("used") else 0,
        "cached_real_provenance": bool(original_web.get("used") and original_web.get("provider_calls", 0) > 0),
        "provider_attempts": web.get("provider_attempts", []),
        "web_used": web.get("used", False),
        "urls": urls,
        "domains": list(dict.fromkeys(urlsplit(url).hostname or "" for url in urls)),
        "cache_hit": web.get("cache_hit", False),
        "integrity": pipeline.get("integrity", {}),
        "llm": pipeline.get("llm", {}),
        "scores": score,
        "total_ms": wall_ms,
        "server_total_ms": trace_event.get("total_ms"),
        "request_id": request_id,
        "refusal_reason": trace_event.get("refusal_reason") or score.get("refusal", {}).get("reason_code"),
        "error_events": [value for name, value in events if name == "error"],
        "status_events": statuses,
        "event_order": [name for name, _ in events],
        "trace_excerpt": {
            key: (trace_web if key == "web" else (full_trace or {}).get(key))
            for key in ("request_id", "artifact_id", "path", "source", "vector_db", "bm25_hits", "reranker_scores", "crag_label", "refinement", "generation", "llm", "web", "integrity")
        } if full_trace else {
            "request_id": request_id, "path": pipeline.get("path"), "source": pipeline.get("source"),
            "vector_db": pipeline.get("vector_db"), "llm": pipeline.get("llm"), "web": trace_web, "integrity": pipeline.get("integrity"),
        },
        "original_trace_excerpt": {
            key: (original_web if key == "web" else (original_trace or {}).get(key))
            for key in ("request_id", "path", "source", "vector_db", "bm25_hits", "reranker_scores", "crag_label", "refinement", "generation", "llm", "web", "integrity")
        } if original_trace else None,
    }
    return result


def verify(result):
    group = result["group"]
    if group == "A":
        assert result["path"] == "structured_fast_path", result
        assert result["llm"].get("used") is False, result
        assert result["web_used"] is False and result["provider_calls"] == 0, result
    elif group == "C":
        assert result["web_used"] is False and result["provider_calls"] == 0, result
        assert result["llm"].get("used") is False, result
        assert result["refusal_reason"] == "off_topic", result
    else:
        assert result["path"] == "corrective_rag_web", result
        assert result["initial_branch"] in ("INCORRECT", "AMBIGUOUS"), result
        assert any(x.get("branch") == "searching_web" for x in result["status_events"]), result
        assert result["web_used"] is True and result["urls"], result
        assert (result["provider_calls"] > 0 and result["cache_hit"] is False) or result["cached_real_provenance"], result
        assert result["integrity"].get("passed") is True, result
        assert result["answer"].startswith("This isn't in the museum's records; based on web sources:"), result
        assert result["llm"].get("used") is True, result
        score = result["scores"]
        assert score.get("status") == "ready" and isinstance(score.get("faithfulness"), (int, float)), result
        assert result["urls"] and score.get("sources", {}).get("web"), result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "web_samples.jsonl")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    results = []
    with httpx.Client(follow_redirects=False) as client:
        health = client.get(BASE + "/api/health", timeout=10).json()
        print("RUNTIME", json.dumps(health.get("web", {}), sort_keys=True))
        for group, artifact_id, question, allow_web in CASES:
            result = chat(client, group, artifact_id, question, allow_web)
            try:
                verify(result)
                result["verified"] = True
                print("PASS", group, artifact_id, result["path"], result["provider"], result["web_used"], result["total_ms"])
            except AssertionError as exc:
                result["verified"] = False
                result["verification_error"] = str(exc) or "assertion failed"
                print("FAIL", group, artifact_id, result["path"], result["provider"], result["web_used"], result["total_ms"])
            results.append(result)
    args.output.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in results), encoding="utf-8")
    print(f"SAVED {len(results)} real /api/chat rows to {args.output}")
    print("group | question | path | provider | web.used | domains | total ms | faithfulness")
    for row in results:
        score = row.get("scores", {})
        print(" | ".join((row["group"], row["question"], str(row["path"]), str(row["provider"]), str(row["web_used"]), ",".join(row["domains"]), str(row["total_ms"]), str(score.get("faithfulness", "—")))))
    if not all(row["verified"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
