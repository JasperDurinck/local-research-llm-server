"""Speed benchmarks.

  speed.py threads <name> [--cores 4-7] [--threads 1,2,4]   llama-bench: prefill (pp) and decode (tg) tokens/s per thread count
  speed.py server  <label> [--conc 1,2,4]                   against the running server: TTFT at ~500 / ~2000 prompt tokens,
                                                            prefill and decode tokens/s, and latency at 1/2/4 concurrent requests
Results go to bench/results/speed_<label>.json. Prompts are random word salad with a unique prefix, so the
prompt cache cannot help (worst case for prefill).
"""
import argparse, concurrent.futures as cf, json, os, random, subprocess, sys, time, tomllib
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "bench" / "results"
KEY = (Path.home() / ".config/local-llm/key").read_text().strip()
URL = os.environ.get("LOCAL_LLM_URL", "http://127.0.0.1:8080")
WORDS = ("sample peak ward culture isolate spectrum dose trend shift report signal baseline protein marker "
         "resistant susceptible probability update evidence patient hospital assay threshold window").split()


def filler(n_words, rng):
    return " ".join(rng.choice(WORDS) for _ in range(n_words))


def one(client, n_words, max_tokens, seed):
    rng = random.Random(seed)
    prompt = f"[run {seed}] Read the notes, then write a long plain paragraph about hospitals.\n\nNotes: {filler(n_words, rng)}"
    body = {"messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens, "temperature": 0.7, "seed": seed,
            "stream": True, "cache_prompt": False, "chat_template_kwargs": {"enable_thinking": False}}
    t0 = time.time(); ttft = None; timings = None
    with client.stream("POST", "/v1/chat/completions", json=body) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            j = json.loads(line[6:])
            if ttft is None and j.get("choices") and (j["choices"][0]["delta"].get("content") or j["choices"][0]["delta"].get("reasoning_content")):
                ttft = time.time() - t0
            timings = j.get("timings") or timings
    return {"ttft_s": round(ttft, 3) if ttft else None, "total_s": round(time.time() - t0, 3),
            "prompt_n": timings["prompt_n"], "prefill_tps": round(timings["prompt_per_second"], 1),
            "predicted_n": timings["predicted_n"], "decode_tps": round(timings["predicted_per_second"], 2)}


def server(args):
    client = httpx.Client(base_url=URL, headers={"Authorization": f"Bearer {KEY}"}, timeout=None)
    out = {"label": args.label, "time": time.strftime("%F %T"), "single": [], "concurrency": []}
    one(client, 20, 8, 999)  # warm-up
    seed = 1000
    for n_words, tag in ((330, "~500"), (1330, "~2000")):
        seed += 1
        r = one(client, n_words, 96, seed); r["prompt"] = tag
        out["single"].append(r); print("single", r, flush=True)
    for c in [int(x) for x in args.conc.split(",")]:
        t0 = time.time()
        with cf.ThreadPoolExecutor(c) as ex:
            rs = list(ex.map(lambda s: one(client, 200, 96, s), range(seed + 10 * c, seed + 10 * c + c)))
        wall = time.time() - t0
        row = {"concurrent": c, "wall_s": round(wall, 2),
               "per_request_decode_tps": round(sum(r["decode_tps"] for r in rs) / c, 2),
               "aggregate_out_tps": round(sum(r["predicted_n"] for r in rs) / wall, 2),
               "mean_ttft_s": round(sum(r["ttft_s"] for r in rs) / c, 2),
               "mean_latency_s": round(sum(r["total_s"] for r in rs) / c, 2),
               "max_latency_s": max(r["total_s"] for r in rs)}
        out["concurrency"].append(row); print("conc", row, flush=True)
    pid = (ROOT / "run" / "server.pid").read_text().strip()
    for line in open(f"/proc/{pid}/status"):
        if line.startswith(("VmHWM", "VmRSS")):
            out[line.split(":")[0] + "_gb"] = round(int(line.split()[1]) / 1048576, 2)
    (RES / f"speed_{args.label}.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k.startswith("Vm")}))


def threads(args):
    m = tomllib.load(open(ROOT / "models.toml", "rb"))[args.label]
    rows = []
    for t in args.threads.split(","):
        cmd = ["taskset", "-c", args.cores, str(ROOT / "bin" / "llama-bench"), "-m", str(ROOT / "models" / m["file"]),
               "-t", t, "-p", "512", "-n", "64", "-r", "2", "-o", "json"] + args.extra
        j = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
        row = {"threads": int(t), "cores": args.cores, "extra": " ".join(args.extra)}
        for e in j:
            row["prefill_tps" if e["n_prompt"] else "decode_tps"] = round(e["avg_ts"], 2)
        rows.append(row); print(row, flush=True)
    f = RES / f"threads_{args.label}{args.tag}.json"
    f.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    p = argparse.ArgumentParser(); sp = p.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("server"); a.add_argument("label"); a.add_argument("--conc", default="1,2,4"); a.set_defaults(f=server)
    b = sp.add_parser("threads"); b.add_argument("label"); b.add_argument("--cores", default="4-7"); b.add_argument("--threads", default="1,2,4")
    b.add_argument("--tag", default=""); b.add_argument("extra", nargs="*"); b.set_defaults(f=threads)
    args = p.parse_args(); RES.mkdir(parents=True, exist_ok=True); args.f(args)
