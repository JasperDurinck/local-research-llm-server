"""Short check of the running server with the real model: load, cache, tools, context, queue while a long prompt is read, job.
   live.py [queue]   queue: only that part"""
import json, os, sys, threading, time, urllib.request, urllib.error
K = open(os.path.expanduser("~/.config/local-llm/key")).read().strip(); M = "lfm2.5-8b-a1b"
def call(m, p, b=None, stream=False):
    r = urllib.request.Request("http://127.0.0.1:8080" + p, json.dumps(b).encode() if b is not None else None, {"Authorization": "Bearer " + K, "Content-Type": "application/json"}, method=m)
    try: f = urllib.request.urlopen(r, timeout=100); return f if stream else json.load(f)
    except urllib.error.HTTPError as e: return {"http": e.code, **json.loads(e.read())}
T0 = time.time(); say = lambda *a: print(f"[{time.time()-T0:5.1f}s]", *a, flush=True)
s = call("POST", "/admin/load", {"model": M}); say("loaded", [(x["model"], x["slots"], x["rss_gb"]) for x in s.get("loaded", [])] or s)
off = {"enable_thinking": False}; body = lambda t, **k: {"model": M, "messages": [{"role": "user", "content": t}], "temperature": 0, "chat_template_kwargs": off, **k}
if "queue" not in sys.argv:
    say("context", call("POST", "/v1/context", {"model": M, "messages": [{"role": "user", "content": "Hello there"}]}))
    r = call("POST", "/v1/chat/completions", body("What is 48271 * 9137?", use_tools=["calculator"], max_tokens=80)); say("tool", [x["result"].get("result") for x in r["tool_runs"]], r["choices"][0]["message"]["content"].strip()[:90])
    j = call("POST", "/v1/jobs", {"request": body("Say one word.", max_tokens=8)}); d = call("GET", f"/v1/jobs/{j['id']}?wait=40"); say("job", d["status"], (d["result"] or {}).get("choices", [{}])[0].get("message", {}).get("content", d["error"]))
long = " ".join(f"Item {i} of {int(time.time()) % 9973} costs {i * 7 % 93} euro." for i in range(45)); out = {}
def slow(): t = time.time(); r = call("POST", "/v1/chat/completions", body(long + " Which item is first?", max_tokens=5)); out["long"] = (round(time.time() - t, 1), r["timings"]["prompt_n"], round(r["timings"]["prompt_per_second"], 1))
th = threading.Thread(target=slow); th.start(); time.sleep(2); t = time.time(); gaps, last, n = [], None, 0
for l in call("POST", "/v1/chat/completions", body("Count from 1 to 12.", max_tokens=30, stream=True), True):
    if b'"content"' in l: now = time.time(); last and gaps.append(now - last); n += 1; out.setdefault("first", round(now - t, 1)); last = now
th.join(); say(f"while reading {out['long'][1]} tokens ({out['long'][0]} s, {out['long'][2]} tok/s): short request first word after {out['first']} s, longest pause {max(gaps):.1f} s, done in {last - t:.1f} s"); say("queue", call("GET", "/v1/queue"))
