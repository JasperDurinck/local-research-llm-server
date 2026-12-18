"""Model + tools end to end: tools_live.py [think] [off] [question numbers, default all]. Prints tool calls, tokens read and the answer."""
import json, os, sys, time, urllib.request, urllib.error
K = open(os.path.expanduser("~/.config/local-llm/key")).read().strip()
def post(p, b, method="POST"):
    r = urllib.request.Request("http://127.0.0.1:8080" + p, json.dumps(b).encode(), {"Authorization": "Bearer " + K, "Content-Type": "application/json"}, method=method)
    try: return json.load(urllib.request.urlopen(r, timeout=300))
    except urllib.error.HTTPError as e: return {"http": e.code, **json.loads(e.read())}
Q = [("What is 48271 * 9137 + 17% of 88213?", "441,?067,?123\\.21"), ("A stock went from 52.10 to 50.95. What is the percent change?", "2\\.2[01]"),
     ("My account is 50000 dollars, I risk 1%, entry 100, stop 96. How many shares?", "125"), ("How many kg is 187 lbs?", "84\\.8"),
     ("What is Apple stock trading at right now?", "\\d{2,3}\\.\\d"), ("Standard deviation of 12, 15, 11, 19, 22, 13?", "4\\.32")]
if __name__ == "__main__":
    import re
    think, good = "think" in sys.argv, 0
    Q = [Q[int(a)] for a in sys.argv[1:] if a.isdigit()] or Q
    for q, want in Q:
        t = time.time()
        r = post("/v1/chat/completions", {"model": "lfm2.5-8b-a1b", "messages": [{"role": "user", "content": q}], "max_tokens": 700 if think else 220, "temperature": 0,
                 "chat_template_kwargs": {"enable_thinking": think}, **({} if "off" in sys.argv else {"use_tools": "auto"})})
        if "choices" not in r: print("ERROR", q, r); continue
        a = r["choices"][0]["message"]["content"].strip(); ok = bool(re.search(want, a)); good += ok; tm = r["timings"]
        print(("ok   " if ok else "WRONG"), q, f"[{time.time()-t:.0f}s, read {tm['prompt_n']}, wrote {tm['predicted_n']}]")
        for x in r.get("tool_runs", []): print("       ", x["name"], x["arguments"], "->", json.dumps(x["result"])[:130])
        print("       ", a[:230].replace("\n", " "), flush=True)
    print(f"{good}/{len(Q)} correct, think={think}, tools={'off' if 'off' in sys.argv else 'auto'}")
