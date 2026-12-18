"""A quick check of a model through the running server: speed, thinking on/off, cache in a follow-up, fixed format, tools.
   .venv/bin/python bench/compare_live.py MODEL"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
import llm
print = __import__("functools").partial(print, flush=True)
call, M = llm.call, sys.argv[1]
t = time.time(); call("POST", "/admin/load", {"model": M}); print("load", round(time.time() - t, 1), "s")
def ask(msgs, think=False, n=100, **k):
    r = call("POST", "/v1/chat/completions", {"model": M, "messages": msgs, "max_tokens": n, "temperature": 0, "chat_template_kwargs": {"enable_thinking": think}, **k})
    m, tm = r["choices"][0]["message"], r["timings"]
    return r, m, f"read {tm['prompt_n']} (+{tm['cache_n']} cached) at {tm['prompt_per_second'] or 0:.0f}/s, wrote {tm['predicted_n']} at {tm['predicted_per_second'] or 0:.1f}/s"
text = "Background: " + " ".join(f"Run {i} used matrix HCCA at {20 + i} C and gave {50 + 3 * i} peaks with noise level {i % 5}." for i in range(9))
h = [{"role": "system", "content": "Answer briefly."}, {"role": "user", "content": text + "\n\nExplain in three sentences why the matrix matters in MALDI-TOF."}]
r, m, s = ask(h); print("chat  ", s, "| thinking leaked:", bool(m.get("reasoning_content") or "<think" in m["content"]), "|", m["content"][:260].replace("\n", " "))
h += [{"role": "assistant", "content": m["content"]}, {"role": "user", "content": "How many peaks did run 7 give? Only the number."}]
r, m, s = ask(h, n=20); print("follow", s, "|", m["content"], "(71)")
r, m, s = ask([{"role": "user", "content": "A plate has 96 wells, 8 are controls. How many plates do I need for 200 samples?"}], True, 260); print("think ", s, "| thought", len(m.get("reasoning_content") or ""), "chars |", m["content"][-160:].replace("\n", " "), "(3)")
S = {"type": "object", "additionalProperties": False, "required": ["species", "age", "resistant"], "properties": {"species": {"type": "string"}, "age": {"type": "integer"}, "resistant": {"type": "boolean"}}}
t = {"model": M, "instructions": "Take the fields from the text. species: the bacterium. age: of the patient in years. resistant: to ciprofloxacin or not. " + "Use only what the text says. " * 15, "schema": S, "max_tokens": 60, "abstain": True}
for a in call("POST", "/v1/tasks/_inline/run", {"task": t, "inputs": ["Blood culture of a 71-year-old: E. coli, resistant to ciprofloxacin.", "K. pneumoniae from urine, susceptible to ciprofloxacin.", "Wound swab, 34 years old, S. aureus. Susceptibility follows."]})["results"]: print("task  ", a.get("output"), a.get("error", ""), a.get("tokens"), a["seconds"]["total"] if "seconds" in a else "", "s")
for q in ("What is 48271 * 9137?", "How many weekdays are there between 2026-12-18 and 2027-01-04?"):
    r, m, s = ask([{"role": "user", "content": q}], use_tools="auto", n=200); print("tool  ", [(x["name"], x["arguments"]) for x in r["tool_runs"]], "|", m["content"][:120].replace("\n", " "))
print("memory", [(x["model"], x.get("rss_gb")) for x in call("GET", "/admin/state")["loaded"]])
