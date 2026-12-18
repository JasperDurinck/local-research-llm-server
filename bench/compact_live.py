"""Does the real model write a usable summary, and is the history read from the cache?"""
import json, os, re, time, urllib.request, urllib.error
K = open(os.path.expanduser("~/.config/local-llm/key")).read().strip(); M = "lfm2.5-8b-a1b"; off = {"enable_thinking": False}
def call(m, p, b=None):
    r = urllib.request.Request("http://127.0.0.1:8080" + p, json.dumps(b).encode() if b is not None else None, {"Authorization": "Bearer " + K}, method=m)
    try: return json.load(urllib.request.urlopen(r, timeout=90))
    except urllib.error.HTTPError as e: return {"http": e.code, **json.loads(e.read())}
H = [("My name is Tom. I have an account of 42500 euro and I never risk more than 0.8% per trade.", "Noted: 42,500 euro, at most 0.8% risk per trade."), ("I bought 120 shares of ASML at 705.40 with a stop at 688.", "Clear. Your risk on that trade is the distance to the stop times 120 shares."),
     ("I do not trade on Fridays, and I hate options.", "Understood: no Friday trades and no options."), ("I am thinking about adding Melexis below 61 euro, but I have not decided.", "OK, that is still open: Melexis below 61 euro.")]
c = call("POST", "/v1/chats", {"model": M, "system": "You are a careful trading assistant. Answer in one or two sentences.", "settings": {"temperature": 0, "max_tokens": 120}}); p = f"/v1/chats/{c['id']}"
try:
    call("PUT", p + "/messages", {"messages": [m for q, a in H for m in ({"role": "user", "content": q}, {"role": "assistant", "content": a})]})
    r = call("POST", p + "/messages", {"content": "Which day do I not trade?"}); print("before:", r["reply"], r["tokens"])
    t = time.time(); r = call("POST", p + "/compact", {"keep": 0}); print(f"compact {time.time() - t:.1f} s, numbers missing: {r['missing_numbers']}\n{r['summary']}\n"); print("log:", {k: v for k, v in call("GET", "/v1/requests?limit=1")["requests"][0].items() if k in ("prompt_tokens", "cached_tokens", "output_tokens")})
    for q, w in (("What is my stop on ASML?", "688"), ("How much may I risk per trade, in percent?", "0.8"), ("Which share am I still undecided about, and at what price?", "61")):
        r = call("POST", p + "/messages", {"content": q, "save": False}); print("ok   " if re.search(rf"(?<![\d.]){re.escape(w)}(?![.,]?\d)", r["reply"]) else "WRONG", q, "->", r["reply"][:150], flush=True)
finally: call("DELETE", p, {})
