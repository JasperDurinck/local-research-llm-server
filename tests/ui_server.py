"""A throwaway server for the browser test and for trying the page: temporary storage, every model answered by the fake.
   .venv/bin/python tests/ui_server.py [port]      master key: master-key   registration token: printed"""
import sys
from harness import *
import uvicorn
G._url = lambda name: "http://fake"
G._rss = lambda pid: 5.8 * 2**30 if pid == 1 else 4e7
async def refresh(name): G.backends[name] = {"up": True, "processing": 0, "deferred": 0, "slots_total": 2}
G._refresh_one = refresh
async def slow_load(model=None, rid=None):             # qwen3.5-2b takes 3 s to "load", the rest is there at once
    if model == "qwen3.5-2b" and "loaded" not in G.life:
        G.life.update(starting=model, started=G.time.time())
        await asyncio.sleep(3)
        G.life.update(starting=None, loaded=True)
    return model or MODEL
G.ensure_loaded = slow_load
G._models = lambda: {k: v for k, v in G._all_models().items() if k in (MODEL, "qwen3.5-2b", "qwen3.5-4b")} | {G.FAKE: {"file": "", "reasoning": "toggle"}}
G._load_progress = lambda n: {"model": n, "percent": min(99, int((G.time.time() - G.life["started"]) * 33)), "elapsed_s": 1, "left_s": 2}
C.mmproj_path = lambda n: Path(__file__) if n == "qwen3.5-2b" else Path("/nonexistent")      # the one that can look at pictures
if __name__ == "__main__":
    import threading
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "examples"))
    import llm_tools, tool_server                      # a tool server to connect to, on the port + 1000
    PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 18080
    T.httpx = httpx
    threading.Thread(target=llm_tools.server(PORT + 1000, "micro_lab", "demo-key").serve_forever, daemon=True).start()
    print("token", A.registration_token(), flush=True)
    uvicorn.run(G.app, host="127.0.0.1", port=PORT, log_level="warning")
