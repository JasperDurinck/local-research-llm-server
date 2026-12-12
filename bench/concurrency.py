"""Concurrency test: N parallel multi-turn conversations through the gateway (streaming).

  concurrency.py [--convs 4] [--turns 3] [--max-tokens 80]

Each conversation sends its full history every turn (standard OpenAI style) and checks that the model
still knows a code word given in turn 1 (so histories are really per conversation, not mixed up).
Prints per-request latency and writes bench/results/concurrency.json. Exit code 1 on any error.
"""
import argparse, concurrent.futures as cf, json, os, sys, time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
KEY = (Path.home() / ".config/local-llm/key").read_text().strip()
URL = os.environ.get("LOCAL_LLM_URL", "http://127.0.0.1:8080")
WORDS = ["heron", "basalt", "quince", "lantern", "marble", "saffron", "tundra", "velvet"]
TURNS = ["My code word is '{w}'. Remember it. In one sentence, what does a blood culture test for?",
         "In one sentence, why does antibiotic resistance matter for the choice of therapy?",
         "What was my code word? Reply with the word only.",
         "Now spell that code word backwards. Reply with the letters only."]


def conversation(i, turns, max_tokens, client):
    msgs, rows, word = [], [], WORDS[i % len(WORDS)]
    for t in range(turns):
        msgs.append({"role": "user", "content": TURNS[t % len(TURNS)].format(w=word)})
        body = {"messages": msgs, "stream": True, "max_tokens": max_tokens, "temperature": 0,
                "cache_prompt": True, "chat_template_kwargs": {"enable_thinking": False}}
        t0 = time.time(); ttft = None; text = ""; tm = {}; err = None
        try:
            with client.stream("POST", "/v1/chat/completions", json=body) as r:
                if r.status_code != 200:
                    err = f"HTTP {r.status_code}: {r.read()[:200]!r}"
                else:
                    for line in r.iter_lines():
                        if not line.startswith("data: ") or line == "data: [DONE]":
                            continue
                        j = json.loads(line[6:])
                        if j.get("error"):
                            err = str(j["error"]); continue
                        tm = j.get("timings") or tm
                        d = (j.get("choices") or [{}])[0].get("delta", {}).get("content")
                        if d:
                            ttft = ttft or time.time() - t0; text += d
        except Exception as e:
            err = repr(e)
        if not err and not text.strip():
            err = "empty answer"
        row = {"conv": i, "turn": t + 1, "ttft_s": round(ttft, 2) if ttft else None, "latency_s": round(time.time() - t0, 2),
               "prompt_n": tm.get("prompt_n"), "cached_n": tm.get("cache_n"), "out_n": tm.get("predicted_n"),
               "decode_tps": round(tm.get("predicted_per_second", 0), 2), "error": err}
        if t % len(TURNS) == 2 and not err:
            row["recalled_code_word"] = word in text.lower()
        rows.append(row); print(row, flush=True)
        if err:
            break
        msgs.append({"role": "assistant", "content": text})
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--convs", type=int, default=4); ap.add_argument("--turns", type=int, default=3)
    ap.add_argument("--max-tokens", type=int, default=80); ap.add_argument("--tag", default="")
    a = ap.parse_args()
    client = httpx.Client(base_url=URL, headers={"Authorization": f"Bearer {KEY}"}, timeout=None)
    t0 = time.time()
    with cf.ThreadPoolExecutor(a.convs) as ex:
        rows = [r for rs in ex.map(lambda i: conversation(i, a.turns, a.max_tokens, client), range(a.convs)) for r in rs]
    wall = time.time() - t0
    errs = [r for r in rows if r["error"]]
    rec = [r["recalled_code_word"] for r in rows if "recalled_code_word" in r]
    lat = sorted(r["latency_s"] for r in rows)
    summ = {"conversations": a.convs, "turns": a.turns, "requests": len(rows), "errors": len(errs), "wall_s": round(wall, 1),
            "code_word_recalled": f"{sum(rec)}/{len(rec)}", "latency_s": {"min": lat[0], "median": lat[len(lat) // 2], "max": lat[-1]},
            "mean_ttft_s": round(sum(r["ttft_s"] or 0 for r in rows) / len(rows), 2),
            "mean_decode_tps_per_request": round(sum(r["decode_tps"] for r in rows) / len(rows), 2),
            "aggregate_out_tps": round(sum(r["out_n"] or 0 for r in rows) / wall, 2)}
    print(json.dumps(summ))
    (ROOT / "bench" / "results" / f"concurrency{a.tag}.json").write_text(json.dumps({"summary": summ, "requests": rows}, indent=1))
    sys.exit(1 if errs else 0)
