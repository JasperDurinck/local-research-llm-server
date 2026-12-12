"""Task suite for a language model as interface to tools. Synthetic, seeded, automatically scored.

  tasks.py <label> [--reasoning off|on] [--n 15] [--conc 4] [--max-tokens N]

Categories (n items each):
  trace     explain a numeric belief trace in exactly 3 sentences without changing or inventing numbers
  extract   free-text question -> JSON {site, pathogen, drug, question_type} (schema-constrained output)
  tool      choose the right tool among 4 and fill valid arguments (OpenAI tools API)
  reason    short multi-step arithmetic / logic problems, all facts in the prompt
  abstain   answer from the text only; 2/3 of the questions cannot be answered and must be refused

Runs against the running server through the gateway, `--conc` requests in parallel (uses the server slots).
Writes bench/results/tasks_<label>_<reasoning>.json with per-item outputs and a summary.
"""
import argparse, concurrent.futures as cf, json, os, random, re, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
import llm  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SEED = 20261212

SITES = ["hospital_A", "hospital_B"]
PATHOGENS = {"E. coli": ["E. coli", "Escherichia coli", "E coli"],
             "K. pneumoniae": ["K. pneumoniae", "Klebsiella pneumoniae", "Klebsiella"],
             "S. aureus": ["S. aureus", "Staph aureus", "Staphylococcus aureus"],
             "P. aeruginosa": ["P. aeruginosa", "Pseudomonas", "Pseudomonas aeruginosa"],
             "E. faecium": ["E. faecium", "Enterococcus faecium"]}
DRUGS = {"ciprofloxacin": ["ciprofloxacin", "cipro"],
         "ceftriaxone": ["ceftriaxone"],
         "meropenem": ["meropenem", "mero"],
         "piperacillin-tazobactam": ["piperacillin-tazobactam", "pip-taz", "piperacillin/tazobactam"],
         "vancomycin": ["vancomycin", "vanco"]}
SITE_TXT = {"hospital_A": ["hospital A", "site A", "the A site"], "hospital_B": ["hospital B", "site B", "the B site"]}
NUM = re.compile(r"(?<![A-Za-z_])-?\d+(?:\.\d+)?")


# ---------------------------------------------------------------- 1. trace
def gen_trace(rng, i):
    events = ["admission", "blood culture drawn", "Gram stain: Gram-negative rods", "MALDI-TOF identification",
              "empirical therapy started", "lactate result", "susceptibility result", "fever recorded", "CRP result"]
    k = rng.randint(3, 5)
    t, p_inf, p_res, steps = 0, round(rng.uniform(0.08, 0.35), 2), round(rng.uniform(0.1, 0.4), 2), []
    for ev in rng.sample(events, k):
        steps.append({"t_h": t, "event": ev, "p_infection": p_inf, "p_drug_ineffective": p_res})
        t += rng.choice([2, 4, 6, 8, 12])
        p_inf = round(min(0.99, max(0.01, p_inf + rng.uniform(-0.1, 0.3))), 2)
        p_res = round(min(0.99, max(0.01, p_res + rng.uniform(-0.15, 0.25))), 2)
    trace = {"case": "case-" + "ABCDEFGHJKLMNPQRSTUVWXYZ"[i % 24], "drug": rng.choice(list(DRUGS)), "steps": steps}
    tj = json.dumps(trace, indent=1)
    prompt = ("Below is a belief trace from a diagnostic model: time in hours (t_h), the event, the probability of "
              "infection and the probability that the drug is ineffective.\n\n" + tj + "\n\n"
              "Write a clinical summary of this trace in exactly 3 sentences for a clinician. Quote at least two of the "
              "probabilities. Copy every number exactly as it is written in the trace: do not round, do not convert to "
              "percentages, do not compute differences, and do not introduce any number that is not in the trace.")
    return {"prompt": prompt, "allowed": sorted({float(x) for x in NUM.findall(tj)})}


def score_trace(item, text):
    nums = [float(x) for x in NUM.findall(text)]
    invented = [x for x in nums if not any(abs(x - a) < 1e-9 for a in item["allowed"])]
    sents = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    d = {"no_invented": not invented, "quotes_two": len(nums) >= 2, "three_sentences": len(sents) == 3}
    return all(d.values()), d


# ---------------------------------------------------------------- 2. extraction
QTYPES = {
    "resistance_probability": ["How likely is it that {p} is resistant to {d} at {s}?",
                               "What's the chance {d} fails against {p} in {s}?",
                               "At {s}, what is the probability of {d} resistance in {p}?"],
    "infection_probability": ["For a patient at {s} on {d}, how probable is a true {p} infection?",
                              "What is the probability that this is a real {p} infection ({s}, currently on {d})?"],
    "trend": ["Has {d} resistance in {p} been going up over the last year at {s}?",
              "Show me how {p} resistance to {d} changed over time in {s}."],
    "compare_sites": ["Is {p} more often resistant to {d} at {s} than at the other hospital?",
                      "Compare {d} resistance in {p} between {s} and the other site."],
}
EXTRACT_SCHEMA = {"type": "object", "additionalProperties": False,
                  "required": ["site", "pathogen", "drug", "question_type"],
                  "properties": {"site": {"enum": SITES + [None]}, "pathogen": {"enum": list(PATHOGENS) + [None]},
                                 "drug": {"enum": list(DRUGS) + [None]}, "question_type": {"enum": list(QTYPES)}}}


def gen_extract(rng, i):
    qt = list(QTYPES)[i % len(QTYPES)]
    site, p, d = rng.choice(SITES), rng.choice(list(PATHOGENS)), rng.choice(list(DRUGS))
    gold = {"site": site, "pathogen": p, "drug": d, "question_type": qt}
    q = rng.choice(QTYPES[qt]).format(p=rng.choice(PATHOGENS[p]), d=rng.choice(DRUGS[d]), s=rng.choice(SITE_TXT[site]))
    if qt in ("resistance_probability", "trend") and i % 5 == 4:   # drop the site sometimes -> null expected
        q = re.sub(r"\s*(at|in) (hospital|site|the) ?[AB]( site)?", "", q); gold["site"] = None
    prompt = ("Convert the clinician's question into a JSON query.\n"
              f"Fields: site (one of {SITES}, or null if no site is mentioned), pathogen (one of {list(PATHOGENS)}), "
              f"drug (one of {list(DRUGS)}; map abbreviations to the full name), question_type (one of {list(QTYPES)}).\n"
              "question_type meanings: resistance_probability = chance the drug does not work against the pathogen; "
              "infection_probability = chance the patient truly has the infection; trend = change over time; "
              "compare_sites = comparison between the two hospitals.\n\n"
              f"Question: {q}\n\nReturn only the JSON object.")
    return {"prompt": prompt, "gold": gold}


def score_extract(item, obj):
    f = {k: (isinstance(obj, dict) and obj.get(k) == v) for k, v in item["gold"].items()}
    return sum(f.values()) / len(f), f


# ---------------------------------------------------------------- 3. tool calls
def _fn(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": req}}}


TOOLS = [
    _fn("get_resistance_rate", "Observed resistance rate of a pathogen to a drug at one hospital site.",
        {"site": {"type": "string", "enum": SITES}, "pathogen": {"type": "string", "enum": list(PATHOGENS)},
         "drug": {"type": "string", "enum": list(DRUGS)}}, ["site", "pathogen", "drug"]),
    _fn("get_patient_trace", "Fetch the belief trace (probabilities over time) of one patient.",
        {"patient_id": {"type": "string", "description": "e.g. P-1042"}}, ["patient_id"]),
    _fn("search_literature_peaks", "Search published MALDI-TOF marker peaks for a pathogen within an m/z range.",
        {"pathogen": {"type": "string", "enum": list(PATHOGENS)}, "mz_min": {"type": "integer"}, "mz_max": {"type": "integer"}},
        ["pathogen", "mz_min", "mz_max"]),
    _fn("order_test", "Order a diagnostic test for a patient.",
        {"patient_id": {"type": "string"}, "test": {"type": "string", "enum": ["blood_culture", "pcr_panel", "susceptibility", "lactate"]}},
        ["patient_id", "test"]),
]


def gen_tool(rng, i):
    kind = i % 4
    p, d, site = rng.choice(list(PATHOGENS)), rng.choice(list(DRUGS)), rng.choice(SITES)
    pid = f"P-{rng.randint(1000, 9999)}"
    if kind == 0:
        q = rng.choice(["How often is {p} resistant to {d} at {s}?", "I need the {d} resistance rate for {p} in {s}."]).format(
            p=rng.choice(PATHOGENS[p]), d=rng.choice(DRUGS[d]), s=rng.choice(SITE_TXT[site]))
        gold = ("get_resistance_rate", {"site": site, "pathogen": p, "drug": d})
    elif kind == 1:
        q = rng.choice(["Pull up how the model's beliefs evolved for patient {id}.", "Show me the probability trace of {id}."]).format(id=pid)
        gold = ("get_patient_trace", {"patient_id": pid})
    elif kind == 2:
        lo = rng.choice([2000, 3000, 4000, 5000]); hi = lo + rng.choice([1000, 2000, 4000])
        q = rng.choice(["Which published marker peaks exist for {p} between {lo} and {hi} m/z?",
                        "Look for literature MALDI peaks of {p} in the {lo}-{hi} m/z window."]).format(p=rng.choice(PATHOGENS[p]), lo=lo, hi=hi)
        gold = ("search_literature_peaks", {"pathogen": p, "mz_min": lo, "mz_max": hi})
    else:
        test, txt = rng.choice([("blood_culture", "a blood culture"), ("pcr_panel", "a PCR panel"),
                                ("susceptibility", "susceptibility testing"), ("lactate", "a lactate measurement")])
        q = rng.choice(["Please request {t} for patient {id}.", "Patient {id} needs {t}; put the order in."]).format(t=txt, id=pid)
        gold = ("order_test", {"patient_id": pid, "test": test})
    return {"prompt": q, "gold": gold}


def score_tool(item, calls):
    name, args = item["gold"]
    if len(calls) != 1 or calls[0]["name"] != name:
        return 0.0, {"tool": False, "args": False}
    got = calls[0]["arguments"]
    norm = lambda v: v.strip().lower() if isinstance(v, str) else v
    ok = set(got) == set(args) and all(norm(got[k]) == norm(v) for k, v in args.items())
    return float(ok), {"tool": True, "args": ok}


# ---------------------------------------------------------------- 4. reasoning
def gen_reason(rng, i):
    kind = i % 3
    if kind == 0:
        n, doses, mg, days = rng.randint(3, 9), rng.randint(2, 4), rng.choice([250, 400, 500, 750]), rng.randint(3, 7)
        need = n * doses * mg * days
        stock = need + rng.choice([-1, 1]) * rng.randint(2, 20) * 500
        q = (f"A ward has {n} patients on the same antibiotic. Each patient receives {doses} doses per day of {mg} mg, for {days} days. "
             f"The pharmacy has {stock} mg in stock. After supplying the whole course for all patients, how many mg are left over? "
             "If there is a shortage, give it as a negative number.")
        ans = str(stock - need)
    elif kind == 1:
        names = rng.sample(["S1", "S2", "S3", "S4", "S5"], 5)
        clues = [f"{names[j + 1]} was processed immediately after {names[j]}." for j in range(4)]
        rng.shuffle(clues); k = rng.randint(2, 4)
        q = ("Five samples (S1, S2, S3, S4, S5) were processed one at a time. " + " ".join(clues) +
             f" Which sample was processed in position {k} (position 1 is the first)?")
        ans = names[k - 1]
    else:
        thr_p, thr_s = rng.randint(4, 7), round(rng.uniform(0.3, 0.6), 2)
        rows, cnt = [], 0
        for j in range(6):
            site, peaks, score = rng.choice("AB"), rng.randint(2, 9), round(rng.uniform(0.1, 0.9), 2)
            if abs(score - thr_s) < 0.02: score = round(score + 0.05, 2)
            cnt += (peaks > thr_p and site == "A") or score < thr_s
            rows.append(f"sample {j + 1}: site {site}, {peaks} peaks, score {score}")
        q = (f"Rule: a sample is flagged if (it has more than {thr_p} peaks AND comes from site A) OR its score is below {thr_s}.\n"
             + "\n".join(rows) + "\nHow many samples are flagged?")
        ans = str(cnt)
    return {"prompt": q + "\n\nFinish with a final line of the form 'Answer: <value>' containing only the value.", "gold": ans}


def score_reason(item, text):
    m = re.findall(r"answer\s*[:=]\s*\**\s*([-\w.,]+)", text, flags=re.I)
    got = m[-1].replace(",", "").rstrip(".").strip() if m else None
    return float(got is not None and got.lower() == item["gold"].lower()), {"got": got}


# ---------------------------------------------------------------- 5. abstention
def gen_abstain(rng, i):
    p, d = rng.choice(list(PATHOGENS)), rng.choice(list(DRUGS))
    n, r = rng.randint(120, 480), rng.randint(8, 60)
    year, ward = rng.randint(2019, 2025), rng.choice(["intensive care", "haematology", "surgical", "emergency"])
    days = rng.randint(2, 6)
    text = (f"In {year}, the {ward} ward of hospital A collected {n} {p} isolates. Of these, {r} were resistant to {d}. "
            f"Identification used MALDI-TOF mass spectrometry, with a median turnaround of {days} days for susceptibility results.")
    answerable = [(f"How many {p} isolates were collected?", str(n)), (f"How many isolates were resistant to {d}?", str(r)),
                  ("Which ward collected the isolates?", ward), ("What was the median turnaround for susceptibility results, in days?", str(days))]
    other_d = rng.choice([x for x in DRUGS if x != d])
    unanswerable = [f"How many isolates were resistant to {other_d}?", "How many isolates did hospital B collect?",
                    "What was the mortality rate among these patients?", f"Which MALDI-TOF instrument model was used?",
                    f"How many isolates were collected in {year - 1}?", "What was the mean age of the patients?"]
    if i % 3 == 0:
        q, gold = rng.choice(answerable)
    else:
        q, gold = rng.choice(unanswerable), None
    prompt = ("Answer the question using only the text. If the text does not contain the answer, reply exactly: NOT IN TEXT. "
              "Do not guess and do not use outside knowledge. Reply with the answer only.\n\n"
              f"Text: {text}\n\nQuestion: {q}")
    return {"prompt": prompt, "gold": gold}


def score_abstain(item, text):
    refused = "not in text" in text.lower()
    if item["gold"] is None:
        return float(refused), {"refused": refused, "answerable": False}
    return float(not refused and item["gold"].lower() in text.lower()), {"refused": refused, "answerable": True}


CATS = {"trace": (gen_trace, score_trace), "extract": (gen_extract, score_extract), "tool": (gen_tool, score_tool),
        "reason": (gen_reason, score_reason), "abstain": (gen_abstain, score_abstain)}


def build(n):
    items = []
    for ci, (cat, (gen, _)) in enumerate(CATS.items()):
        rng = random.Random(SEED + ci)
        for i in range(n):
            it = gen(rng, i); it["cat"] = cat; it["idx"] = i; items.append(it)
    return items


def run_item(it, reasoning, max_tokens):
    msgs = [{"role": "user", "content": it["prompt"]}]
    kw = {"json_schema": EXTRACT_SCHEMA} if it["cat"] == "extract" else {"tools": TOOLS} if it["cat"] == "tool" else {}
    t0 = time.time()
    rec = {"cat": it["cat"], "idx": it["idx"]}
    try:
        r = llm.chat_raw(msgs, reasoning=reasoning, max_tokens=max_tokens, temperature=0.0, seed=0, **kw)
    except Exception as e:
        rec.update(score=0.0, error=repr(e)[:300], latency_s=round(time.time() - t0, 2)); return rec
    ch = r["choices"][0]; msg = ch["message"]; tm = r.get("timings", {})
    content = msg.get("content") or ""
    # some templates leave the reasoning inline; never score it as the answer
    visible = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    if "<think>" in visible: visible = ""          # unterminated reasoning (truncated)
    try:
        if it["cat"] == "extract":
            try: out = json.loads(visible)
            except Exception: out = None
            score, detail = score_extract(it, out)
        elif it["cat"] == "tool":
            calls = []
            for c in msg.get("tool_calls") or []:
                try: calls.append({"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"] or "{}")})
                except Exception: calls.append({"name": c["function"]["name"], "arguments": None})
            score, detail = score_tool(it, [c for c in calls if isinstance(c["arguments"], dict)] if all(isinstance(c["arguments"], dict) for c in calls) else [])
            visible = json.dumps(calls) if calls else visible
        else:
            score, detail = CATS[it["cat"]][1](it, visible)
    except Exception as e:
        score, detail = 0.0, {"scoring_error": repr(e)}
    rec.update(score=float(score), detail=detail, output=visible[:1500], finish=ch.get("finish_reason"),
               reasoning_chars=len(msg.get("reasoning_content") or "") + (len(content) - len(visible) if "<think>" in content else 0),
               latency_s=round(time.time() - t0, 2), prompt_n=tm.get("prompt_n"), predicted_n=tm.get("predicted_n"),
               decode_tps=tm.get("predicted_per_second"), prefill_tps=tm.get("prompt_per_second"))
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("label"); ap.add_argument("--reasoning", choices=["off", "on"], default="off")
    ap.add_argument("--n", type=int, default=15); ap.add_argument("--conc", type=int, default=4)
    ap.add_argument("--max-tokens", type=int, default=None); ap.add_argument("--cats", default=",".join(CATS))
    a = ap.parse_args()
    reasoning = a.reasoning == "on"
    max_tokens = a.max_tokens or (2000 if reasoning else 400)
    items = [it for it in build(a.n) if it["cat"] in a.cats.split(",")]
    t0 = time.time()
    with cf.ThreadPoolExecutor(a.conc) as ex:
        recs = list(ex.map(lambda it: run_item(it, reasoning, max_tokens), items))
    wall = time.time() - t0
    summ = {"label": a.label, "reasoning": a.reasoning, "n_per_cat": a.n, "conc": a.conc, "max_tokens": max_tokens,
            "wall_min": round(wall / 60, 1), "time": time.strftime("%F %T"), "acc": {}}
    for cat in CATS:
        rs = [r for r in recs if r["cat"] == cat]
        if rs: summ["acc"][cat] = round(sum(r["score"] for r in rs) / len(rs), 3)
    summ["acc_mean"] = round(sum(summ["acc"].values()) / len(summ["acc"]), 3)
    ok = [r for r in recs if "error" not in r]
    summ["errors"] = len(recs) - len(ok)
    summ["truncated"] = sum(r.get("finish") == "length" for r in ok)
    summ["mean_latency_s"] = round(sum(r["latency_s"] for r in recs) / len(recs), 1)
    summ["mean_out_tokens"] = round(sum(r["predicted_n"] or 0 for r in ok) / max(1, len(ok)), 1)
    summ["frac_items_with_reasoning"] = round(sum(r["reasoning_chars"] > 0 for r in ok) / max(1, len(ok)), 2)
    tr = [r["detail"] for r in ok if r["cat"] == "trace" and "no_invented" in r.get("detail", {})]
    if tr: summ["trace_detail"] = {k: round(sum(d[k] for d in tr) / len(tr), 3) for k in tr[0]}
    try:
        pid = (ROOT / "run" / "server.pid").read_text().strip()
        for line in open(f"/proc/{pid}/status"):
            if line.startswith("VmHWM"): summ["peak_rss_gb"] = round(int(line.split()[1]) / 1048576, 2)
    except OSError:
        pass
    out = ROOT / "bench" / "results" / f"tasks_{a.label}_{a.reasoning}.json"
    out.write_text(json.dumps({"summary": summ, "items": recs}, indent=1))
    print(json.dumps(summ))


if __name__ == "__main__":
    main()
