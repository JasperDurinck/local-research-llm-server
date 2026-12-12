"""Thin gateway in front of llama-server.

- API-key auth (Bearer) on everything except the static web UI and /healthz.
- Transparent proxy of the OpenAI-compatible API (/v1/*), streaming or not.
- Per-request log (metadata only, never prompt or completion text): tokens in/out,
  prefill and decode tokens/s, time to first token, queue wait.
- 1 Hz sampling of CPU per core and RAM from /proc, RSS of the LLM stack.
- /stats (JSON) for the dashboard; static chat page and dashboard from ../web.

Dependencies: starlette, uvicorn, httpx. No psutil: /proc is enough on Linux.
"""
import asyncio, collections, contextlib, json, os, time, tomllib
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response, StreamingResponse, FileResponse
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
KEY = Path(os.environ.get("LLM_KEYFILE", Path.home() / ".config/local-llm/key")).read_text().strip()
BACKEND = os.environ.get("LLM_BACKEND", "http://127.0.0.1:8081")
REQLOG = ROOT / "logs" / "requests.jsonl"
HIST_SECONDS = 300

client: httpx.AsyncClient = None  # set at startup
requests_log = collections.deque(maxlen=500)   # finished requests, newest last
samples = collections.deque(maxlen=HIST_SECONDS)  # 1 Hz system samples
inflight = {}                                  # id -> dict(start, path, stream)
counter = 0
backend_info = {"up": False, "model": None, "slots_total": None, "processing": 0, "deferred": 0}


# ---------- system sampling (/proc) ----------
def _cpu_times():
    out = []
    for line in open("/proc/stat"):
        if line.startswith("cpu") and line[3].isdigit():
            v = list(map(int, line.split()[1:9]))
            out.append((sum(v), v[3] + v[4]))  # total, idle+iowait
    return out


def _meminfo():
    d = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":")
        d[k] = int(v.split()[0]) * 1024
    return d


def _rss(pid):
    try:
        for line in open(f"/proc/{pid}/status"):
            if line.startswith("VmRSS"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def _backend_pid():
    try:
        pid = int((ROOT / "run" / "server.pid").read_text())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


async def sampler():
    prev = _cpu_times()
    while True:
        await asyncio.sleep(1.0)
        cur = _cpu_times()
        cpu = [round(100 * (1 - (c[1] - p[1]) / max(1, c[0] - p[0])), 1) for p, c in zip(prev, cur)]
        prev = cur
        m = _meminfo()
        pid = _backend_pid()
        samples.append({
            "t": time.time(), "cpu": cpu,
            "mem_total": m["MemTotal"], "mem_avail": m["MemAvailable"],
            "rss_backend": _rss(pid) if pid else 0, "rss_gateway": _rss(os.getpid()),
            "inflight": len(inflight),
            "processing": backend_info["processing"], "deferred": backend_info["deferred"],
        })


async def backend_poller():
    """Health, model name, slot count and queue depth from llama-server."""
    h = {"Authorization": f"Bearer {KEY}"}
    while True:
        try:
            r = await client.get(f"{BACKEND}/health", headers=h, timeout=2)
            backend_info["up"] = r.status_code == 200
            if backend_info["up"]:
                if backend_info["model"] is None:
                    p = (await client.get(f"{BACKEND}/props", headers=h, timeout=2)).json()
                    backend_info["slots_total"] = p.get("total_slots")
                    backend_info["model"] = p.get("model_alias") or os.path.basename(p.get("model_path", ""))
                    backend_info["n_ctx"] = p.get("default_generation_settings", {}).get("n_ctx")
                txt = (await client.get(f"{BACKEND}/metrics", headers=h, timeout=2)).text
                for line in txt.splitlines():
                    if line.startswith("llamacpp:requests_processing"):
                        backend_info["processing"] = int(float(line.split()[-1]))
                    elif line.startswith("llamacpp:requests_deferred"):
                        backend_info["deferred"] = int(float(line.split()[-1]))
        except Exception:
            backend_info.update(up=False, model=None, processing=0, deferred=0)
        await asyncio.sleep(2.0)


# ---------- request accounting ----------
def _finish(rid, status, timings=None, usage=None, ttft=None, error=None):
    info = inflight.pop(rid, None)
    if info is None:
        return
    now = time.time()
    t = timings or {}
    rec = {
        "id": rid, "t_start": round(info["start"], 3), "path": info["path"], "stream": info["stream"],
        "status": status, "total_s": round(now - info["start"], 3),
        "prompt_tokens": t.get("prompt_n", (usage or {}).get("prompt_tokens")),
        "cached_tokens": t.get("cache_n"),
        "completion_tokens": t.get("predicted_n", (usage or {}).get("completion_tokens")),
        "prefill_tps": round(t["prompt_per_second"], 1) if t.get("prompt_per_second") else None,
        "decode_tps": round(t["predicted_per_second"], 1) if t.get("predicted_per_second") else None,
        "ttft_s": round(ttft, 3) if ttft is not None else None,
        "error": error,
    }
    if t.get("prompt_ms") is not None and t.get("predicted_ms") is not None:
        # time not spent computing = waiting for a free slot (+ small HTTP overhead)
        rec["queue_s"] = round(max(0.0, rec["total_s"] - (t["prompt_ms"] + t["predicted_ms"]) / 1000), 3)
        if rec["ttft_s"] is None:  # non-streaming: first token exists after queue + prefill
            rec["ttft_s"] = round(rec["queue_s"] + t["prompt_ms"] / 1000, 3)
    requests_log.append(rec)
    try:
        with open(REQLOG, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def _authorized(request):
    a = request.headers.get("authorization", "")
    return a == f"Bearer {KEY}" or request.headers.get("x-api-key") == KEY


async def proxy(request):
    global counter
    if not _authorized(request):
        return JSONResponse({"error": {"message": "invalid or missing API key", "type": "auth"}}, status_code=401)
    path = "/v1/" + request.path_params["path"]
    body = await request.body()
    headers = {"Authorization": f"Bearer {KEY}", "Content-Type": request.headers.get("content-type", "application/json")}
    if request.method == "GET":
        try:
            r = await client.get(BACKEND + path, headers=headers, timeout=10)
        except httpx.HTTPError as e:
            return JSONResponse({"error": {"message": f"backend unavailable: {e!r}", "type": "backend"}}, status_code=503)
        return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type"))

    stream = False
    try:
        stream = bool(json.loads(body).get("stream"))
    except Exception:
        pass
    counter += 1
    rid = counter
    inflight[rid] = {"start": time.time(), "path": path, "stream": stream}
    try:
        req = client.build_request("POST", BACKEND + path, content=body, headers=headers)
        resp = await client.send(req, stream=True)
    except httpx.HTTPError as e:
        _finish(rid, 503, error=repr(e))
        return JSONResponse({"error": {"message": f"backend unavailable: {e!r}", "type": "backend"}}, status_code=503)

    if not stream or resp.status_code != 200:
        try:
            data = await resp.aread()
        except httpx.HTTPError as e:
            _finish(rid, 502, error=repr(e))
            return JSONResponse({"error": {"message": repr(e), "type": "backend"}}, status_code=502)
        finally:
            await resp.aclose()
        timings = usage = None
        try:
            j = json.loads(data)
            timings, usage = j.get("timings"), j.get("usage")
        except Exception:
            pass
        _finish(rid, resp.status_code, timings, usage, error=None if resp.status_code == 200 else data[:200].decode("utf8", "replace"))
        return Response(data, status_code=resp.status_code, media_type=resp.headers.get("content-type"))

    async def gen():
        ttft = None
        timings = usage = None
        status, err = 200, None
        buf = b""
        try:
            async for chunk in resp.aiter_raw():
                yield chunk
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.startswith(b"data: ") or line == b"data: [DONE]":
                        continue
                    try:
                        j = json.loads(line[6:])
                    except Exception:
                        continue
                    if ttft is None and j.get("choices"):
                        d = j["choices"][0].get("delta", {})
                        if d.get("content") or d.get("reasoning_content") or d.get("tool_calls"):
                            ttft = time.time() - inflight[rid]["start"]
                    timings = j.get("timings") or timings
                    usage = j.get("usage") or usage
        except (httpx.HTTPError, asyncio.CancelledError) as e:
            status, err = 499, f"stream aborted: {type(e).__name__}"
            raise
        finally:
            await resp.aclose()   # closing the upstream stream frees the llama-server slot
            _finish(rid, status, timings, usage, ttft, err)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def stats(request):
    if not _authorized(request):
        return JSONResponse({"error": "invalid or missing API key"}, status_code=401)
    n = int(request.query_params.get("seconds", 120))
    recent = [r for r in requests_log if r["status"] == 200 and r.get("decode_tps")]
    last = recent[-20:]
    avg = lambda k: round(sum(r[k] for r in last if r.get(k)) / max(1, sum(1 for r in last if r.get(k))), 2) if last else None
    now = time.time()
    return JSONResponse({
        "now": now,
        "backend": backend_info,
        "llm_cores": _cores(_config().get("CORES", "4-7")), "mode": _config().get("MODE"),
        "inflight": [{"id": k, "age_s": round(now - v["start"], 1), "path": v["path"], "stream": v["stream"]} for k, v in inflight.items()],
        "queue_depth": backend_info["deferred"],
        "samples": list(samples)[-n:],
        "requests": list(requests_log)[-100:][::-1],
        "avg_last20": {"decode_tps": avg("decode_tps"), "prefill_tps": avg("prefill_tps"), "ttft_s": avg("ttft_s")},
        "totals": {"requests": counter, "errors": sum(1 for r in requests_log if r["status"] != 200)},
    })


async def healthz(request):
    return JSONResponse({"gateway": "ok", "backend_up": backend_info["up"], "model": backend_info["model"]},
                        status_code=200 if backend_info["up"] else 503)


async def page(request):
    name = request.path_params.get("name", "chat")
    f = ROOT / "web" / f"{name}.html"
    if name not in ("chat", "dashboard"):
        return Response("not found", status_code=404)
    return FileResponse(f, headers={"Cache-Control": "no-store"})


def _config():
    """config.env as a dict (KEY=value lines, comments stripped)."""
    d = {}
    for line in (ROOT / "config.env").read_text().splitlines():
        line = line.split("#")[0].strip()
        if "=" in line:
            k, v = line.split("=", 1)
            d[k] = v.strip().strip('"')
    return d


def _cores(spec):
    out = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


switch_lock = asyncio.Lock()


async def admin_models(request):
    """Models known to models.toml, whether the file is on disk, and which one is being served."""
    if not _authorized(request):
        return JSONResponse({"error": "invalid or missing API key"}, status_code=401)
    cfg = _config()
    models = tomllib.load(open(ROOT / "models.toml", "rb"))
    return JSONResponse({"current": cfg.get("MODEL") if backend_info["up"] else None, "mode": cfg.get("MODE"),
                         "switching": switch_lock.locked(),
                         "models": [{"name": k, "params": v.get("params"), "size_gb": v.get("size_gb"),
                                     "on_disk": (ROOT / "models" / v["file"]).exists()} for k, v in models.items()]})


async def admin_switch(request):
    """Restart llama-server on another model (scripts/serve.sh <name>). One model is loaded at a time."""
    if not _authorized(request):
        return JSONResponse({"error": "invalid or missing API key"}, status_code=401)
    try:
        name = (await request.json())["model"]
    except Exception:
        return JSONResponse({"error": "body must be {\"model\": \"<name>\"}"}, status_code=400)
    models = tomllib.load(open(ROOT / "models.toml", "rb"))
    if name not in models or not (ROOT / "models" / models[name]["file"]).exists():
        return JSONResponse({"error": f"model {name!r} is not on disk; run scripts/fetch.sh {name}"}, status_code=400)
    if inflight:
        return JSONResponse({"error": f"{len(inflight)} request(s) in flight; retry when idle"}, status_code=409)
    if switch_lock.locked():
        return JSONResponse({"error": "a model switch is already running"}, status_code=409)
    async with switch_lock:
        p = await asyncio.create_subprocess_exec(str(ROOT / "scripts" / "serve.sh"), name, stdin=asyncio.subprocess.DEVNULL,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                 start_new_session=True)
        out, _ = await p.communicate()
        backend_info.update(up=False, model=None)   # force a re-read of /props
    ok = p.returncode == 0
    return JSONResponse({"ok": ok, "model": name, "log": out.decode("utf8", "replace")[-600:]}, status_code=200 if ok else 500)


@contextlib.asynccontextmanager
async def lifespan(app):
    global client
    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=None, write=30, pool=None),
                               limits=httpx.Limits(max_connections=64))
    tasks = [asyncio.create_task(sampler()), asyncio.create_task(backend_poller())]
    yield
    for t in tasks:
        t.cancel()
    await client.aclose()


app = Starlette(
    routes=[
        Route("/", page), Route("/healthz", healthz), Route("/stats", stats),
        Route("/admin/models", admin_models), Route("/admin/switch", admin_switch, methods=["POST"]),
        Route("/v1/{path:path}", proxy, methods=["GET", "POST"]),
        Mount("/static", StaticFiles(directory=ROOT / "web")),
        Route("/{name}", page),
    ],
    lifespan=lifespan,
)
