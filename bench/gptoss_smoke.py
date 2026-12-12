"""Smoke test for gpt-oss-20b through the gateway: cold load, one streamed chat message per reasoning effort,
reasoning and answer in the right fields, peak RSS. Writes bench/results/gptoss_smoke.json."""
import json, sys, time
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parent.parent
KEY = (Path.home() / ".config/local-llm/key").read_text().strip()
c = httpx.Client(base_url="http://127.0.0.1:8080", headers={"Authorization": f"Bearer {KEY}"}, timeout=1200)
Q = "A bat and a ball cost 1.10 in total. The bat costs 1.00 more than the ball. How much does the ball cost? Answer in one sentence."
out = {}
c.post("/admin/unload", json={"force": True})
for effort in sys.argv[1:] or ["low"]:
    body = {"model": "gpt-oss-20b", "messages": [{"role": "user", "content": Q}], "stream": True, "max_tokens": 700,
            "reasoning_effort": effort, "chat_template_kwargs": {"reasoning_effort": effort}}
    t0 = time.time(); t_first = t_ans = None; reasoning = answer = ""; tm = {}
    with c.stream("POST", "/v1/chat/completions", json=body) as r:
        assert r.status_code == 200, r.read()
        for line in r.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            j = json.loads(line[6:]); tm = j.get("timings") or tm
            d = (j.get("choices") or [{}])[0].get("delta", {})
            if d.get("reasoning_content"):
                t_first = t_first or time.time() - t0; reasoning += d["reasoning_content"]
            if d.get("content"):
                t_first = t_first or time.time() - t0; t_ans = t_ans or time.time() - t0; answer += d["content"]
    s = c.get("/admin/state").json()
    pid = (ROOT / "run" / "server.pid").read_text().strip()
    hwm = [int(l.split()[1]) / 1048576 for l in open(f"/proc/{pid}/status") if l.startswith("VmHWM")][0]
    rec = {"effort": effort, "load_s": s["last_load_s"] if not out else None, "first_token_s": round(t_first, 1),
           "first_answer_token_s": round(t_ans, 1) if t_ans else None, "total_s": round(time.time() - t0, 1),
           "prompt_tokens": tm.get("prompt_n"), "output_tokens": tm.get("predicted_n"),
           "prefill_tps": round(tm.get("prompt_per_second", 0), 1), "decode_tps": round(tm.get("predicted_per_second", 0), 2),
           "reasoning_chars": len(reasoning), "answer": answer.strip(), "reasoning_start": reasoning[:120],
           "harmony_markers_in_answer": any(m in answer for m in ("<|channel|>", "<|start|>", "<|message|>", "analysis")),
           "rss_gb": s["rss_backend_gb"], "peak_rss_gb": round(hwm, 2), "slots": c.get("/stats?seconds=1").json()["backend"]["slots_total"]}
    out[effort] = rec; print(json.dumps(rec), flush=True)
(ROOT / "bench" / "results" / "gptoss_smoke.json").write_text(json.dumps(out, indent=1))
