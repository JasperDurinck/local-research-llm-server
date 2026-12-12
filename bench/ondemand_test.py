"""On-demand serving tests (gateway must be running). Uses a short idle timeout, restores config.env at the end.

  ondemand_test.py     -> prints one line per check, writes bench/results/ondemand.json, exit 1 on failure
"""
import concurrent.futures as cf, json, re, sys, threading, time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
KEY = (Path.home() / ".config/local-llm/key").read_text().strip()
c = httpx.Client(base_url="http://127.0.0.1:8080", headers={"Authorization": f"Bearer {KEY}"}, timeout=600)
CFG = ROOT / "config.env"
IDLE_TEST_MIN = 0.25          # 15 s
NOTHINK = {"chat_template_kwargs": {"enable_thinking": False}}
results, failed = {}, []


def set_idle(v):
    CFG.write_text(re.sub(r"^IDLE_UNLOAD_MIN=\S+", f"IDLE_UNLOAD_MIN={v}", CFG.read_text(), flags=re.M))


def state():
    return c.get("/admin/state").json()


def check(name, ok, detail):
    results[name] = {"ok": bool(ok), **detail}
    print(("PASS " if ok else "FAIL ") + name + " " + json.dumps(detail), flush=True)
    if not ok:
        failed.append(name)


def unload():
    c.post("/admin/unload", json={"force": True})
    assert state()["state"] == "off"


def ask(text="Reply with exactly: pong", max_tokens=8, **extra):
    return c.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": text}], "max_tokens": max_tokens,
                                                "temperature": 0, **NOTHINK, **extra})


def stream(text, max_tokens, on_chunk=None, **extra):
    t0 = time.time(); ttft = None; n = 0; finish = None
    with c.stream("POST", "/v1/chat/completions", json={"messages": [{"role": "user", "content": text}], "stream": True,
                                                         "max_tokens": max_tokens, "temperature": 0, **NOTHINK, **extra}) as r:
        if r.status_code != 200:
            return {"status": r.status_code, "body": r.read().decode()[:300]}
        for line in r.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            ch = (json.loads(line[6:]).get("choices") or [{}])[0]
            finish = ch.get("finish_reason") or finish
            if ch.get("delta", {}).get("content"):
                n += 1; ttft = ttft or time.time() - t0
                if on_chunk: on_chunk()
    return {"status": 200, "ttft_s": round(ttft, 2) if ttft else None, "chunks": n, "total_s": round(time.time() - t0, 2), "finish": finish}


def wait_state(want, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if state()["state"] == want:
            return round(time.time() - t0, 1)
        time.sleep(1)
    return None


try:
    c.post("/admin/keepalive", json={"minutes": 0}); set_idle(5)

    # 1. cold start through the API
    unload(); s0 = state()["starts"]
    r = stream("Reply with exactly: pong", 8)
    s = state()
    check("cold_start", r["status"] == 200 and r["chunks"] > 0 and s["starts"] == s0 + 1 and s["state"] == "ready",
          {"model": s["model"], "ttft_from_cold_s": r.get("ttft_s"), "model_load_s": s["last_load_s"], "rss_gb": s["rss_backend_gb"]})

    # 2. four concurrent requests during a cold start -> one start, all answered
    unload(); s0 = state()["starts"]; t0 = time.time()
    with cf.ThreadPoolExecutor(4) as ex:
        rs = list(ex.map(lambda i: ask(f"Reply with exactly: pong{i}").status_code, range(4)))
    check("concurrent_cold_start", rs == [200] * 4 and state()["starts"] == s0 + 1,
          {"statuses": rs, "starts": state()["starts"] - s0, "wall_s": round(time.time() - t0, 1)})

    # 3. idle unload after the timeout (15 s here), measured from the end of the last request
    set_idle(IDLE_TEST_MIN); ask(); t_end = time.time(); u = state()["unload_in_s"]
    w = wait_state("off", 40)
    check("idle_unload", w is not None and 10 <= time.time() - t_end <= 25 and u is not None,
          {"idle_timeout_s": IDLE_TEST_MIN * 60, "unload_in_s_after_request": u, "off_after_s": round(time.time() - t_end, 1),
           "reason": state()["last_unload_reason"], "rss_gb_after": state()["rss_backend_gb"]})

    # 4a. /admin/keepalive prevents the unload; 4b. per-request keep_alive does too; then 0 restores the idle rule
    ask(); c.post("/admin/keepalive", json={"minutes": 60}); time.sleep(32); s = state()
    check("keepalive_api_prevents_unload", s["state"] == "ready" and s["keep_alive"]["mode"] == "timed",
          {"waited_s": 32, "idle_timeout_s": 15, "state": s["state"], "keep_alive": s["keep_alive"], "unload_in_s": s["unload_in_s"]})
    c.post("/admin/keepalive", json={"minutes": -1}); ka = state()["keep_alive"]["mode"]
    c.post("/admin/keepalive", json={"minutes": 0}); w = wait_state("off", 15)
    check("keepalive_zero_restores_idle_rule", ka == "until_changed" and w is not None, {"until_changed_mode": ka, "off_after_s": w})
    r = ask(keep_alive=1); time.sleep(28); s = state()
    check("per_request_keep_alive", r.status_code == 200 and s["state"] == "ready" and s["keep_alive"]["mode"] == "timed"
          and 20 < s["keep_alive"]["remaining_s"] < 40, {"waited_s": 28, "state": s["state"], "keep_alive": s["keep_alive"]})
    c.post("/admin/keepalive", json={"minutes": 0}); wait_state("off", 15)

    # 5. no unload during a stream longer than the idle timeout
    seen = {"states": set(), "unload_in": set(), "n": 0}; stop = threading.Event(); streaming = threading.Event()
    def watch():                                 # sample the state only while tokens are streaming
        while not stop.is_set():
            before = streaming.is_set(); s = state()
            if before and streaming.is_set():
                seen["states"].add(s["state"]); seen["unload_in"].add(s["unload_in_s"]); seen["n"] += 1
            time.sleep(2)
    ask()                                        # load first, so the stream time is pure generation
    th = threading.Thread(target=watch); th.start()
    r = stream("Count from 1 to 120, one number per line, nothing else.", 200, on_chunk=streaming.set)
    streaming.clear(); stop.set(); t_end = time.time(); th.join(); w = wait_state("off", 40)
    check("no_unload_during_long_stream", r["status"] == 200 and r["total_s"] > 20 and r["finish"] in ("stop", "length")
          and seen["states"] == {"ready"} and seen["unload_in"] == {None} and seen["n"] > 5 and w is not None,
          {"stream_s": r["total_s"], "idle_timeout_s": 15, "chunks": r["chunks"], "finish": r["finish"], "state_samples": seen["n"],
           "states_seen_during_stream": sorted(seen["states"]), "unload_timer_during_stream": sorted(map(str, seen["unload_in"])),
           "off_after_stream_s": round(time.time() - t_end, 1), "reason": state()["last_unload_reason"]})

    # 6. model selection by request; switching is refused while another request is being served
    set_idle(5)
    r = ask(model="qwen3.5-2b"); s = state()
    check("model_switch_by_request", r.status_code == 200 and s["model"] == "qwen3.5-2b" and r.json()["model"] == "qwen3.5-2b",
          {"loaded": s["model"], "load_s": s["last_load_s"]})
    busy = {}
    def other():
        time.sleep(4); rr = ask(model="qwen3.5-4b"); busy.update(status=rr.status_code, body=rr.json())
    th = threading.Thread(target=other); th.start()
    r = stream("Count from 1 to 60, one number per line.", 120, model="qwen3.5-2b"); th.join()
    check("switch_refused_while_busy", busy.get("status") == 409 and busy["body"]["error"]["type"] == "model_busy" and r["status"] == 200,
          {"status": busy.get("status"), "message": busy.get("body", {}).get("error", {}).get("message"), "stream_ok": r["status"] == 200})
    r = ask(model="gpt-4o")                       # unknown name -> the loaded model answers
    check("unknown_model_name_uses_loaded", r.status_code == 200 and r.json()["model"] == "qwen3.5-2b", {"answered_by": r.json().get("model")})
finally:
    set_idle(5)
    c.post("/admin/keepalive", json={"minutes": 0})
    c.post("/admin/unload", json={"force": True})
    print("final:", json.dumps({k: state()[k] for k in ("state", "model", "idle_unload_min", "keep_alive", "rss_backend_gb")}))
(ROOT / "bench" / "results" / "ondemand.json").write_text(json.dumps(results, indent=1))
print("ALL PASS" if not failed else f"FAILED: {failed}")
sys.exit(1 if failed else 0)
