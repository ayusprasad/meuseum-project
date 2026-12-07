"""Real /api/chat checks for visitor-off, feature-off, and DDGS failure modes."""
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
from backend.app.rag.trace import find_trace

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
QUESTION = "What later artistic movements or artists were influenced by this artwork or its tradition?"
ARTIFACT = "CMA-144280"


def post_chat(client, base, allow_web=True):
    body = {
        "artifact_id": ARTIFACT,
        "question": QUESTION,
        "history": [],
        "session_id": "web-negative-" + uuid.uuid4().hex,
        "allow_web": allow_web,
    }
    response = client.post(base + "/api/chat", json=body, timeout=httpx.Timeout(180, connect=10))
    response.raise_for_status()
    events = {}
    name = None
    data = []
    for line in response.text.splitlines() + [""]:
        if not line:
            if name and data:
                raw = "\n".join(data)
                try:
                    value = json.loads(raw)
                except json.JSONDecodeError:
                    value = raw
                events.setdefault(name, []).append(value)
            name, data = None, []
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    done = (events.get("done") or [{}])[0]
    pipe = done.get("pipeline", {})
    scores = (events.get("scores") or [{}])[0]
    trace_id = done.get("request_id")
    trace = find_trace(DATA, trace_id) or {}
    result = {
        "artifact_id": ARTIFACT,
        "path": pipe.get("path"),
        "web": pipe.get("web", {}),
        "llm": pipe.get("llm", {}),
        "integrity": pipe.get("integrity", {}),
        "refusal_reason": trace.get("refusal_reason") or scores.get("refusal", {}).get("reason_code"),
        "request_id": trace_id,
        "status_events": events.get("status", []),
        "scores_status": scores.get("status"),
    }
    return result


def start_api(port, env, log_name, expected_web_enabled):
    log = (ROOT / "work" / log_name).open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    client = httpx.Client()
    deadline = time.monotonic() + 180
    health = None
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"temporary API on {port} exited; inspect work/{log_name}")
            try:
                response = client.get(f"http://127.0.0.1:{port}/api/health", timeout=3)
                response.raise_for_status()
                health = response.json()
                if health.get("llm_state") in ("warm", "not configured", "unavailable") and health.get("web", {}).get("enabled") is expected_web_enabled:
                    return process, log, client, health
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise TimeoutError(f"temporary API on {port} did not become ready")
    except Exception:
        client.close()
        process.terminate()
        process.wait(timeout=10)
        log.close()
        raise


def stop_api(process, log, client):
    client.close()
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=15)
    log.close()


def main():
    results = []
    with httpx.Client() as client:
        visitor_off = post_chat(client, "http://127.0.0.1:8000", allow_web=False)
    assert visitor_off["path"] in ("refusal_no_llm", "refusal_with_llm")
    assert visitor_off["web"].get("used") is False and visitor_off["web"].get("provider_calls", 0) == 0
    assert visitor_off["refusal_reason"] == "allow_web_disabled"
    results.append({"case": "allow_web_false", **visitor_off})
    print("PASS allow_web=false", visitor_off["path"], visitor_off["refusal_reason"], flush=True)

    env = os.environ.copy()
    env["ENABLE_WEB_FALLBACK"] = "false"
    process, log, client, health = start_api(8001, env, "web-disabled-backend.log", False)
    try:
        disabled = post_chat(client, "http://127.0.0.1:8001", allow_web=True)
        assert disabled["path"] in ("refusal_no_llm", "refusal_with_llm")
        assert disabled["web"].get("used") is False and disabled["web"].get("provider_calls", 0) == 0
        assert disabled["refusal_reason"] == "web_fallback_disabled"
        results.append({"case": "ENABLE_WEB_FALLBACK=false", "health": health.get("web"), **disabled})
        print("PASS ENABLE_WEB_FALLBACK=false", disabled["path"], disabled["refusal_reason"], flush=True)
    finally:
        stop_api(process, log, client)

    db_path = DATA / "museum.db"
    db = sqlite3.connect(db_path, timeout=10)
    saved = db.execute("SELECT * FROM web_search_cache WHERE artifact_id=?", (ARTIFACT,)).fetchall()
    db.execute("DELETE FROM web_search_cache WHERE artifact_id=?", (ARTIFACT,))
    db.commit()
    env = os.environ.copy()
    env["ENABLE_WEB_FALLBACK"] = "true"
    env["WEB_SEARCH_PROVIDER"] = "ddgs"
    env["WEB_SEARCH_API_KEY"] = ""
    process = log = client = None
    try:
        process, log, client, health = start_api(8002, env, "web-ddgs-backend.log", True)
        down = post_chat(client, "http://127.0.0.1:8002", allow_web=True)
        if down["path"] in ("refusal_no_llm", "refusal_with_llm") and down["web"].get("used") is False and down["refusal_reason"] in ("web_unreachable", "no_web_results"):
            results.append({"case": "provider_down_ddgs", "health": health.get("web"), **down})
            print("PASS live DDGS failure refused safely", down["path"], down["refusal_reason"], down["web"].get("provider_calls"), flush=True)
        else:
            results.append({"case": "provider_down_ddgs", "health": health.get("web"), "verified": False, **down})
            print("NOT REPRODUCED live DDGS provider was reachable", down["path"], down["web"].get("provider_calls"), flush=True)
    finally:
        if process is not None:
            stop_api(process, log, client)
        if saved:
            db.executemany("INSERT OR REPLACE INTO web_search_cache VALUES (?,?,?,?,?)", saved)
            db.commit()
        db.close()

    out = ROOT / "work" / "web-negative-cases.jsonl"
    out.write_text("".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in results), encoding="utf-8")
    print("SAVED", len(results), out, flush=True)
    if any(x.get("verified") is False for x in results):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
