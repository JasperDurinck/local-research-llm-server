"""Real model with tools on "auto" and the standard chat instruction: plain questions must get plain answers, calculations a tool.
plain_live.py   (about a minute or two). Prints what was read, the tools used and the answer; judges only what can be judged by rule."""
import json, os, re, sys, time, urllib.request
K = open(os.path.expanduser("~/.config/local-llm/key")).read().strip()
def get(p, b=None): return json.load(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8080" + p, json.dumps(b).encode() if b else None, {"Authorization": "Bearer " + K, "Content-Type": "application/json"}), timeout=280))
P, TALK = get("/v1/me")["chat_prompt"], re.compile(r"\btools?\b|calculator|numeric|cannot calculate", re.I)
def ask(h):
    t = time.time(); r = get("/v1/chat/completions", {"model": "lfm2.5-8b-a1b", "messages": [{"role": "system", "content": P}] + h, "use_tools": "auto", "temperature": 0, "max_tokens": 130, "chat_template_kwargs": {"enable_thinking": False}})
    return r["choices"][0]["message"]["content"].strip(), [x["name"] for x in r["tool_runs"]], r["tool_messages"], r["timings"], time.time() - t
good = n = 0
for talk in ([("What is ESI in mass spectrometry?", None), ("And how is it different from MALDI?", None), ("I have 12 plates of 96 wells, how many wells is that?", "1,?152"), ("Thanks. Give me a friendly sentence to open a mail to a colleague.", None)],
             [("Leg kort uit wat een biofilm is.", None), ("Standard deviation of 12, 15, 11, 19, 22, 13?", r"4[.,]32")]):
    h = []
    for q, want in talk:
        h.append({"role": "user", "content": q}); a, used, steps, tm, s = ask(h); h += steps + [{"role": "assistant", "content": a}]
        ok = bool(used and re.search(want, a)) if want else not used and not TALK.search(a); good += ok; n += 1
        print("ok   " if ok else "WRONG", f"{q}  [{s:.0f} s, read {tm['prompt_n']}, from memory {tm['cache_n']}] {used}\n        {a[:260]!r}", flush=True)
print(f"{good}/{n} as expected")
