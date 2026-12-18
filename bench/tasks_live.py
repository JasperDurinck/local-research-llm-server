"""Tasks with the real model: is the shared part read once, do abstaining, probabilities and thinking work? Takes about a minute and a half.
   .venv/bin/python bench/tasks_live.py"""
import json, sys, threading, time
from pathlib import Path
R = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(R / "client"), str(R / "examples")]
import llm, llm_tools, tool_server
call = llm.call
M = "lfm2.5-8b-a1b"
rules = ("You check the record of one MALDI-TOF spectrum. good: can be used. doubtful: a person must look at it. bad: measure again. peaks: number of peaks; 60 or more is normal, "
         "under 20 is far too few. snr: signal to noise; 10 or more is normal, under 5 is bad. comment: what the operator wrote; it counts more than the numbers. "
         "A wrong matrix, a wrong laser setting or an empty spot always means bad. Uneven crystals or a possible mix-up of samples means doubtful. "
         "Contamination with a second species means bad. An instrument that was calibrated today is fine. A missing calibration means doubtful. ") * 3
S = {"type": "object", "additionalProperties": False, "required": ["quality"], "properties": {"quality": {"type": "string", "enum": ["good", "doubtful", "bad"]}}}
t = {"model": M, "instructions": rules, "schema": S, "max_tokens": 60, "keep_alive": 5, "abstain": True, "probabilities": True}
X = [({"peaks": 120, "snr": 35, "comment": "fine"}, "good"), ({"peaks": 4, "snr": 2, "comment": "almost no signal"}, "bad"), ({"peaks": 0, "snr": 0, "comment": "empty spot"}, "bad"),
     ({"peaks": 90, "snr": 22, "comment": "possible mix-up of two samples"}, "doubtful"), ({"comment": "Lunch is at noon."}, None), ({"peaks": 101, "snr": 18, "comment": ""}, "good")]
call("POST", "/admin/load", {"model": M})
t0 = time.time(); r = call("POST", "/v1/tasks/_inline/run", {"task": t, "inputs": [x for x, _ in X]})
for (x, want), a in zip(X, r["results"]):
    got = (a.get("output") or {}).get("quality", a.get("error"))
    print("ok " if got == want else "DIFFERS", want, "->", got, a.get("probabilities", ""), a.get("tokens"), a.get("seconds", {}).get("total"), "s", flush=True)
print(r["summary"])
assert all(a["tokens"]["new"] < 150 for a in r["results"][1:]), "the shared part was read again"
b = call("POST", "/v1/batches", {"task": {**t, "probabilities": False}, "inputs": [x for x, _ in X[:3]], "context": "Calibration of today: done at 08:10.", "tag": "live test"})
v = call("GET", f"/v1/batches/{b['id']}?wait=60"); rs = call("GET", f"/v1/batches/{b['id']}/results")["results"]
print("batch", v["status"], v["done"], [a["tokens"]["new"] for a in rs], [a.get("output") for a in rs]); call("DELETE", f"/v1/batches/{b['id']}")
th = {**t, "think": True, "think_tokens": 120, "abstain": False, "probabilities": False}
a = call("POST", "/v1/tasks/_inline/run", {"task": th, "input": X[3][0]}); print("think", a.get("output"), a["tokens"], a["seconds"]["total"], "s, thought:", len(a.get("reasoning", "")), "characters")
F = {"type": "object", "additionalProperties": False, "required": ["species", "age", "resistant"], "properties": {"species": {"type": "string", "enum": ["E. coli", "K. pneumoniae", "S. aureus"]}, "age": {"type": "integer"}, "resistant": {"type": "boolean"}}}
r = call("POST", "/v1/tasks/_inline/run", {"task": {"model": M, "instructions": "Take the fields from the text. species: the bacterium. age: of the patient in years. resistant: resistant to ciprofloxacin or not.", "schema": F, "abstain": True, "probabilities": True, "max_tokens": 60},
         "inputs": ["Blood culture of a 71-year-old: E. coli, resistant to ciprofloxacin.", "K. pneumoniae from urine, susceptible to ciprofloxacin.", "Wound swab, 34 years old, S. aureus. Susceptibility follows."]})["results"]
print("fields", *[(a.get("output"), (a.get("probabilities") or {}).get("resistant")) for a in r], sep="\n  ")
srv = llm_tools.server(0, "micro_lab", "demo-key"); threading.Thread(target=srv.serve_forever, daemon=True).start()
new = call("POST", "/v1/tools/_import", {"url": f"http://127.0.0.1:{srv.server_port}", "headers": {"X-Tool-Key": "demo-key"}})["added"]
try:
    for q in ("What is the MIC of strain KP-014 for cefepime?", "What is an MIC, in one sentence?") * 2:
        a = call("POST", "/v1/chat/completions", {"model": M, "messages": [{"role": "user", "content": q}], "use_tools": {"auto": ["mic_lookup", "calculator"]}, "temperature": 0, "max_tokens": 200, "chat_template_kwargs": {"enable_thinking": False}})
        print("tool", [(x["name"], x["result"]) for x in a["tool_runs"]], "|", a["choices"][0]["message"]["content"][:200])
finally:
    for n in new: call("DELETE", f"/v1/tools/{n}")
