"""Graphics cards, simulated: which model goes on which card, and that two cards work side by side. The second part runs the real server
and scripts in a temporary folder, with a stand-in for nvidia-smi and for the model server. .venv/bin/python tests/test_cards.py"""
import asyncio, json, os, shutil, signal, socket, stat, subprocess, sys, tempfile, time
from pathlib import Path
from harness import *

pick, room, GB = G.R.pick_cards, G.R.room_on_cards, 2**30
two = lambda a, b: [{"id": 0, "free": a * GB}, {"id": 1, "free": b * GB}]
ok(pick(two(80, 80), 30 * GB) == [0], "one card if it fits"); ok(pick(two(80, 80), 30 * GB, used=[0]) == [1], "the next model gets the other card"); ok(pick(two(20, 80), 30 * GB, used=[1]) == [1], "or the same one, if only that has room")
ok(pick(two(80, 80), 120 * GB) == [0, 1], "a large model over both"); ok(pick(two(80, 80), 200 * GB) is None and pick([], 1) is None, "too large, or no cards"); ok(pick(two(80, 80), 30 * GB, "1") == [1] and pick(two(80, 80), 30 * GB, "all") == [0, 1], "as the admin chose"); ok(pick(two(80, 10), 30 * GB, "1") is None, "no room on that one")
try: pick(two(1, 1), 1, "3"); ok(False, "a card that is not there")
except ValueError as e: ok("0, 1" in str(e), "a card that is not there", e)
m = lambda i, c, size, busy=False, used=0: {"id": i, "cards": c, "size": size * GB, "busy": busy, "used": used}
ok(room(two(80, 80), 30 * GB, "auto", []) == [], "room: nothing to unload"); ok(room(two(10, 10), 60 * GB, "auto", [m("a", [0], 70, used=5), m("b", [1], 70, used=2)]) == ["b"], "the longest unused makes room")
ok(room(two(10, 10), 60 * GB, "auto", [m("a", [0], 70, True), m("b", [1], 70, True)]) is None, "busy models are waited for"); ok(room(two(10, 10), 140 * GB, "auto", [m("a", [0], 70), m("b", [1], 70, used=1)]) == ["a", "b"], "both, for a large one")
try: room(two(10, 10), 60 * GB, "auto", [m("a", [0], 5)]); ok(False, "other programs have the cards")
except ValueError as e: ok("card 0: 10 GB" in str(e), "other programs have the cards: said at once", e)
for v, want in (("auto", "auto"), ("0, 1", "0,1"), ("all", "all"), ("x", None), ("0;rm", None)):
    try: r = C._cards(v)
    except ValueError: r = None
    ok(r == want, f"setting {v!r}", r)

# ---------- the real thing with stand-ins ----------
root, src = Path(tempfile.mkdtemp(prefix="llm-cards-")), Path(__file__).resolve().parent.parent
for d in ("gateway", "scripts", "client", "web", "plugins"): shutil.copytree(src / d, root / d, ignore=shutil.ignore_patterns("__pycache__"))
for f in ("config.env", "models.toml"): shutil.copy(src / f, root / f)
for d in ("bin", "models", "data", "home/.config/local-llm", "fake"): (root / d).mkdir(parents=True)
(root / ".venv").symlink_to(src / ".venv"); (root / "key").write_text("k\n")


def exe(p, t): p.write_text(t); p.chmod(0o755)


exe(root / "fake/nvidia-smi", f"""#!{sys.executable}
import sys
rows = [l.split() for l in open({str(root / 'cards')!r})]
a = sys.argv
if "-i" in a: rows = [r for r in rows if r[0] in a[a.index("-i") + 1].split(",")]
print("\\n".join(f"{{i}}, GPU-{{i}}aaa, {{f}}, 81920, Test card" if "index" in " ".join(a) else f for i, f in rows))
""")
exe(root / "bin/llama-server-gpu", f"""#!{sys.executable}
import json, os, sys, time
from http.server import *
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, b):
        b = b.encode(); self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self.out("llamacpp:requests_processing 0" if self.path == "/metrics" else json.dumps({{"total_slots": 2}}))
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"])); t = time.time(); time.sleep(1.2)
        self.out(json.dumps({{"choices": [{{"index": 0, "finish_reason": "stop", "message": {{"role": "assistant", "content": json.dumps([os.environ.get("CUDA_VISIBLE_DEVICES"), os.environ.get("CUDA_DEVICE_ORDER"), t, time.time()])}}}}]}}))
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), H).serve_forever()
""")
cat, names = C.tomllib.loads((src / "models.toml").read_text()), ["qwen3.5-2b", "qwen3.5-4b", "qwen3.5-9b"]
for n in names: (root / "models" / cat[n]["file"]).write_bytes(b"x")


def port():
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


PORT = port()
(root / "data/config.json").write_text(json.dumps({"config": {"CORES": "auto", "THREADS": "1", "DEVICE": "gpu", "PARALLEL": "2", "LEAVE_FREE_GB": "0", "MEM_CAP_GB": "64", "SWITCH_WAIT_S": "20"}, "models": {names[2]: {"cards": "1"}}}))
free = lambda a, b: (root / "cards").write_text(f"0 {a}\n1 {b}\n")
free(30000, 30000)
env = {**{k: v for k, v in os.environ.items() if k != "CUDA_VISIBLE_DEVICES"}, "PATH": f"{root / 'fake'}:{os.environ['PATH']}", "HOME": str(root / "home"), "LLM_KEYFILE": str(root / "key")}
srv = subprocess.Popen([str(src / ".venv/bin/python"), "-m", "uvicorn", "app:app", "--port", str(PORT), "--log-level", "warning"], cwd=root / "gateway", env=env, stdout=open(root / "log", "w"), stderr=subprocess.STDOUT)


async def live():
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{PORT}", headers={"Authorization": "Bearer k"}, timeout=60) as c:
        for _ in range(100):
            try: await c.get("/healthz"); break
            except httpx.HTTPError: await asyncio.sleep(.1)
        async def ask(n):
            r = (await c.post("/v1/chat/completions", json={"model": n, "messages": [{"role": "user", "content": "x"}]})).json()
            return json.loads(r["choices"][0]["message"]["content"]) if "choices" in r else r
        a = await ask(names[0]); b = await ask(names[1]); ok(sorted([a[0], b[0]]) == ["0", "1"] and a[1] == "PCI_BUS_ID", "two models, each on its own card", a, b)
        a, b = await asyncio.gather(ask(names[0]), ask(names[1])); ok(a[2] < b[3] and b[2] < a[3], "and they answer at the same time", a, b)
        l = {m["model"]: m["cards"] for m in (await c.get("/admin/state")).json()["loaded"]}; ok(sorted(l.values()) == [[0], [1]], "the page can show it", l)
        x = await ask(names[2]); ok(x[0] == "1", "a model that was given card 1", x); on1 = next(n for n, v in l.items() if v == [1])
        a, b = await asyncio.gather(ask(names[2]), ask(on1)); ok(not (a[2] < b[3] and b[2] < a[3]), "two on one card take turns", a, b)
        await c.patch(f"/admin/models/{names[2]}", json={"cards": "7"}); await c.post("/admin/unload", json={"model": names[2]}); x = await ask(names[2]); ok("no graphics card 7" in str(x), "a card that is not there: a clear error", x)
        await c.post("/admin/unload", json={}); free(900, 900); x = await ask(names[0]); ok("free: card 0" in str(x), "cards full with other work: a clear error", x)
        free(1500, 1500); x = await ask(names[0]); ok(x[0] == "0,1", "too large for one: over both", x) if isinstance(x, list) else ok(False, "too large for one: over both", x)
        await c.post("/admin/unload", json={})


try: asyncio.run(live())
finally:
    for f in (root / "run/models").glob("*.pid"):
        try: os.kill(int(f.read_text()), signal.SIGTERM)
        except OSError: pass
    srv.terminate(); srv.wait(10); log = (root / "log").read_text()
    if fails: print(log[-1500:])
    shutil.rmtree(root, ignore_errors=True)
done()
