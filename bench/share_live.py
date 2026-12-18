"""Pausing for other programs, and two copies, with real models. Changes settings for the test; restore a saved configuration afterwards."""
import json, multiprocessing as mp, os, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client")); import llmctl as L
T0 = time.time(); say = lambda *a: print(f"[{time.time() - T0:5.1f}s]", *a, flush=True)
def burn(core, stop):
    os.sched_setaffinity(0, {core})
    while not stop.is_set(): sum(range(20000))
def gen(m, n, text="Write a story about a lighthouse."):
    s, r = L.call("POST", "/v1/chat/completions", {"model": m, "max_tokens": n, "temperature": 0, "think": False, "messages": [{"role": "user", "content": text}]}); return (round(r["timings"]["predicted_per_second"], 1), r["choices"][0]["message"]["content"]) if s == 200 else (s, r)
if "pause" in sys.argv:
    m = "lfm2.5-8b-a1b"; L.call("PUT", "/admin/machine", {"PAUSE_CPU": 40, "PAUSE_AFTER_S": 3, "RESUME_AFTER_S": 4}); L.call("POST", "/admin/load", {"model": m}); a = gen(m, 60); say("alone", a[0], "tokens/s"); out = []
    t = threading.Thread(target=lambda: out.append(gen(m, 60))); stop = mp.Event(); ps = [mp.Process(target=burn, args=(c, stop)) for c in (4, 5, 6, 7)]; t.start(); time.sleep(1); [p.start() for p in ps]; say("other work starts")
    was = None
    while t.is_alive():
        p = (L.call("GET", "/admin/state")[1]["paused"] or {}).get("why")
        if p != was: say("paused:", p); was = p
        if time.time() - T0 > 45 and not stop.is_set() or p and not stop.is_set() and time.time() - T0 > 40: stop.set(); say("other work ends")
        time.sleep(.5)
    stop.set(); [p.join() for p in ps]; say("same text as alone:", out[0][1] == a[1])
if "copies" in sys.argv:
    m = "qwen3.5-0.8b"; L.call("POST", "/admin/unload", {"force": False}); L.call("PUT", "/admin/machine", {"THREADS": 2, "COPY_WAIT_S": 2, "PAUSE_CPU": 0}); L.call("PATCH", "/admin/models/" + m, {"copies": 2, "parallel": 1, "ctx_per_slot": 2048}); L.call("POST", "/admin/load", {"model": m}); say("one copy alone:", gen(m, 60)[0], "tokens/s")
    r = []; ts = [threading.Thread(target=lambda i=i: r.append(gen(m, 90, f"Write story number {i} about a ship.")[0])) for i in range(6)]; [t.start() for t in ts]; seen = 1
    while any(t.is_alive() for t in ts):
        l = L.call("GET", "/admin/state")[1]["loaded"]; c = l[0]["copies"] if l else 0
        if c != seen: say("copies:", c, "memory", l[0]["rss_gb"], "GB"); seen = c
        time.sleep(.5)
    say("six requests done, tokens/s each:", r)
