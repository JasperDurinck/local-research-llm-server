"""Quick probe: c concurrent short generations, prints per-request decode tok/s and aggregate. probe.py [c ...]"""
import concurrent.futures as cf, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
import llm

def one(i):
    r = llm.chat_raw([{"role": "user", "content": f"Variant {i}: write a plain paragraph about hospitals."}], max_tokens=24, temperature=0.7, seed=i, cache_prompt=False)
    return r["timings"]

for c in [int(x) for x in sys.argv[1:]] or [1, 4]:
    t0 = time.time()
    with cf.ThreadPoolExecutor(c) as ex: ts = list(ex.map(one, range(c)))
    wall = time.time() - t0
    print(f"c={c} per-request decode {[round(t['predicted_per_second'],2) for t in ts]} tok/s | prefill {[round(t['prompt_per_second'],1) for t in ts]} | aggregate out {sum(t['predicted_n'] for t in ts)/wall:.2f} tok/s | wall {wall:.1f}s", flush=True)
