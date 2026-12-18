"""One agent asks another, with the real model."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client")); import llmctl as L
M = "lfm2.5-8b-a1b"; P = {"bench-statistician": {"agent": True, "description": "Calculates statistics of numbers", "use_tools": ["list_statistics", "calculator"], "system": "You calculate with your tools and answer in one sentence.", "model": M, "temperature": 0}}
try:
    for n, d in P.items(): print(n, L.call("PUT", "/v1/profiles/" + n, d)[0])
    t = time.time(); s, r = L.call("POST", "/v1/chat/completions", {"model": M, "temperature": 0, "think": False, "max_tokens": 200, "use_tools": ["ask_agent"], "messages": [{"role": "user", "content": "Ask the statistician for the standard deviation of 12, 15, 11, 19, 22 and 13, then tell me the result."}]})
    print(s, round(time.time() - t), "s"); print(json.dumps(r.get("tool_runs", r), indent=1)[:900]); print(r["choices"][0]["message"]["content"][:300])
finally:
    for n in P: L.call("DELETE", "/v1/profiles/" + n)
