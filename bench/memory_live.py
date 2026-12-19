"""Does a model remember what matters, and leave the rest? Makes an agent, talks to it, and deletes it again.
   .venv/bin/python bench/memory_live.py http://127.0.0.1:PORT KEYFILE [model]"""
import sys, time
from pathlib import Path
import httpx
U, KEY, MODEL = sys.argv[1], Path(sys.argv[2]).read_text().strip(), (sys.argv[3:] or ["ling-3.0-tiny"])[0]
c = httpx.Client(base_url=U, headers={"Authorization": f"Bearer {KEY}"}, timeout=300)
# (message, words a good memory must hold; [] = nothing to keep)
CASES = [("From now on always give concentrations in mg/L, never in µg/mL.", ["mg/l"]), ("Wells A1 and H12 are our controls on every plate, leave them out of counts.", ["a1", "h12"]), ("My name is Robin and I work on Klebsiella in the Ghent lab.", ["robin", "klebsiella"]),
         ("We decided today to use a cutoff of 2.0 for the quality score instead of 1.7.", ["2.0"]), ("I still have to repeat plate 14 next Tuesday, can you help me plan it?", ["14"]), ("Our reader often fails on the last column.", ["last column"]),
         ("What does MIC stand for?", []), ("Thanks, that was helpful!", []), ("What is 3 times 96?", []), ("Explain the difference between a duplicate and a replicate.", []), ("Is E. coli gram negative?", []), ("Please check this note: 'A4: bubble, repeated, ok'.", [])]
a = c.post("/v1/agents", json={"name": "Plate checker", "description": "Helps people with lab plates", "instructions": "Answer briefly.", "notes": "write", "model": MODEL}).json()["id"]
mem = lambda: [m["text"] for m in c.get(f"/v1/agents/{a}/memory").json()["memory"]]


def ask(text, hist=(), **k):
    t = time.time(); r = c.post("/v1/chat/completions", json={"agent": a, "temperature": 0, "max_tokens": 250, "chat_template_kwargs": {"enable_thinking": False}, "messages": [*hist, {"role": "user", "content": text}], **k}).json()
    return (r["choices"][0]["message"]["content"].strip() if "choices" in r else str(r)), [x["name"] for x in r.get("tool_runs", [])], time.time() - t


try:
    kept = quiet = answered = 0; secs = []
    for text, want in CASES:
        c.delete(f"/v1/agents/{a}/memory"); said, used, s = ask(text); m = mem(); secs.append(s)
        good = all(w in " ".join(m).lower() for w in want) and bool(m) if want else not m
        kept += good and bool(want); quiet += good and not want; answered += len(said) > 1
        print("PASS" if good else "MISS", text[:58], "|", m, used, "|", said[:70].replace("\n", " "), flush=True)
    print(f"{MODEL}: kept {kept} of 6, quiet {quiet} of 6, answered {answered} of 12, {sum(secs) / len(secs):.1f} s per message")
    c.delete(f"/v1/agents/{a}/memory")
    for t in ("Wants concentrations in mg/L, never in µg/mL.", "Wells A1 and H12 are controls on every plate.", "Uses a cutoff of 2.0 for the quality score."): c.post(f"/v1/agents/{a}/memory", json={"text": t})
    print("new chat |", *ask("Which wells should I leave out when I count?")[:2]); print("new chat |", *ask("Sample X has a quality score of 1.8. Is that good enough for us?")[:2])
    print("change   |", *ask("Our cutoff is 1.9 from today, not 2.0.")[:2], mem()); print("forget   |", *ask("Please forget which wells are controls.")[:2], mem())
    c.delete(f"/v1/agents/{a}/memory")
    old = [{"role": "user", "content": "Our freezer 3 holds the Klebsiella strains."}, {"role": "assistant", "content": "Good to know."}, {"role": "user", "content": "What is agar made of?"}, {"role": "assistant", "content": "It comes from red algae."}]
    r = c.post("/v1/compact", json={"messages": old, "keep": 0, "agent": a}).json(); print("shorten  |", r.get("remembered"), "|", str(r.get("summary", r))[:200])
finally: c.delete(f"/v1/agents/{a}")
