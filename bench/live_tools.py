"""Real model: a tool that first comes up in message 3 must not make the server read the conversation again, and an answer must
survive a closed connection. live_tools.py [model]   (about a minute)"""
import json, os, sys, time, urllib.request
K = open(os.path.expanduser("~/.config/local-llm/key")).read().strip(); U = "http://127.0.0.1:8080"; M = sys.argv[1] if len(sys.argv) > 1 else "lfm2.5-8b-a1b"
def req(p, b=None, m=None, **h): return urllib.request.urlopen(urllib.request.Request(U + p, json.dumps(b).encode() if b else None, {"Authorization": "Bearer " + K, "Content-Type": "application/json", **h}, method=m), timeout=280)
def read(r, stop=None):
    out = {"text": "", "runs": [], "steps": [], "tm": {}}; t = time.time()
    for l in r:
        if not l.startswith(b"data: {"): continue
        j = json.loads(l[6:]); out["runs"] += j.get("tool_runs", []); out["steps"] += j.get("tool_messages", []); out["tm"] = j.get("timings") or out["tm"]
        if j.get("tool_messages"): out["text"] = ""
        for c in j.get("choices") or []: out["text"] += c["delta"].get("content") or ""
        if stop and len(out["text"]) > stop: r.close(); break
    return out
h = []
for i, q in enumerate(["Hello! In one sentence, what is MALDI?", "And ESI, in one sentence?", "Convert 187 lbs to kg.", "Thanks! Say goodbye in five words."]):
    h.append({"role": "user", "content": q}); t = time.time(); cid = f"bench-{int(t)}"
    b = {"model": M, "messages": h, "use_tools": "auto", "stream": True, "temperature": 0, "max_tokens": 120, "timings_per_token": True, "chat_template_kwargs": {"enable_thinking": False}}
    r = read(req("/v1/chat/completions", b, **{"X-Client-Id": cid, "X-Keep-Running": "1"}), stop=15 if i == 1 else None)
    if i == 1:
        part = r["text"]; time.sleep(2); r = read(req("/v1/live/" + cid)); print(f"   left after {len(part)} characters, came back: {len(r['text'])} characters, same start: {r['text'].startswith(part)}")
    req("/v1/live/" + cid, m="DELETE"); tm = r["tm"]; h += r["steps"] + [{"role": "assistant", "content": r["text"]}]
    print(f"{i+1}. read {tm.get('prompt_n')}, from memory {tm.get('cache_n')}, {time.time()-t:.0f} s  {[x['name'] + ' ' + str(x['result'])[:60] for x in r['runs']]}  {r['text'][:110]!r}", flush=True)
