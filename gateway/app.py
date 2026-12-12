"""Gateway in front of llama-server, with on-demand model loading.

- API-key auth (Bearer) on everything except the static web UI and /healthz.
- Proxy of the OpenAI-compatible API (/v1/*), streaming or not.
- On demand: llama-server is off until a request needs it. The first request starts it (one start, shared by
  concurrent requests), and it is stopped again after IDLE_UNLOAD_MIN minutes without requests, unless a
  keep-alive holds it. /admin/* gives explicit control (state, load, unload, keepalive).
- Per-request log (metadata only, never prompt or completion text): tokens in/out, prefill and decode
  tokens/s, time to first token, queue wait, model-load wait.
- 1 Hz sampling of CPU per core and RAM from /proc, RSS of the LLM stack; /stats (JSON) for the dashboard.

Dependencies: starlette, uvicorn, httpx. No psutil: /proc is enough on Linux.
"""
import asyncio, collections, contextlib, json, math, os, time, tomllib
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
START_TIMEOUT_S = 150      # minimum; backend.sh gives up after LOAD_TIMEOUT_S (config.env) without /health

client: httpx.AsyncClient = None  # set at startup
requests_log = collections.deque(maxlen=500)   # finished requests, newest last
samples = collections.deque(maxlen=HIST_SECONDS)  # 1 Hz system samples
inflight = {}                                  # id -> dict(start, path, stream, active)
counter = 0
backend_info = {"up": False, "model": None, "slots_total": None, "processing": 0, "deferred": 0}

# on-demand state
life_lock = None                 # asyncio.Lock: serialises start / stop / switch of llama-server
life = {"starting": None,        # model name while a start is running
        "last_activity": time.time(),   # end of the last request (or of the last load)
        "keep_until": 0.0,       # keep-alive deadline (epoch s); math.inf = until changed; 0 = none
        "starts": 0, "unloads": 0, "last_load_s": None, "last_error": None, "last_unload_reason": None}


# ---------- config and models ----------
def _config():
    """config.env as a dict (KEY=value lines, comments stripped). Re-read on every use."""
    d = {}
    for line in (ROOT / "config.env").read_text().splitlines():
        line = line.split("#")[0].strip()
        if "=" in line:
            k, v = line.split("=", 1)
            d[k] = v.strip().strip('"')
    return d


def _idle_min():
    try:
        return max(0.0, float(_config().get("IDLE_UNLOAD_MIN", "5")))
    except ValueError:
        return 5.0


def _cores(spec):
    out = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def _models():
    """name -> entry for the models of models.toml whose file is on disk."""
    all_ = tomllib.load(open(ROOT / "models.toml", "rb"))
    return {k: v for k, v in all_.items() if (ROOT / "models" / v["file"]).exists()}


def _backend_pid():
    try:
        pid = int((ROOT / "run" / "server.pid").read_text())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def _loaded_model():
    if not _backend_pid():
        return None
    try:
        return (ROOT / "run" / "server.model").read_text().strip() or None
    except OSError:
        return None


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


async def _refresh_backend():
    """Health, model name, slot count and queue depth from llama-server (cheap; skipped when it is off)."""
    h = {"Authorization": f"Bearer {KEY}"}
    if not _backend_pid():
        backend_info.update(up=False, model=None, processing=0, deferred=0)
        return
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


async def backend_poller():
    while True:
        await _refresh_backend()
        await asyncio.sleep(2.0)


# ---------- on-demand lifecycle ----------
class Busy(Exception):
    pass


class StartFailed(Exception):
    pass


async def _run(script, *args):
    p = await asyncio.create_subprocess_exec(str(ROOT / "scripts" / script), *args, stdin=asyncio.subprocess.DEVNULL,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                             start_new_session=True)   # detached from the gateway's session
    try:
        limit = max(START_TIMEOUT_S, float(_config().get("LOAD_TIMEOUT_S", "360")) + 30)
        out, _ = await asyncio.wait_for(p.communicate(), limit)
    except asyncio.TimeoutError:
        return 1, f"{script} did not finish within {limit:g} s"
    return p.returncode, out.decode("utf8", "replace")[-600:]


def _active(exclude=None):
    """Requests that are being served by llama-server (not those still waiting for a model to load)."""
    return [k for k, v in inflight.items() if v.get("active") and k != exclude]


async def ensure_loaded(model=None, rid=None):
    """Make sure llama-server is up with `model` (None = whatever is loaded, else the default).

    Holds one lock, so concurrent requests during a cold start wait for the same start. A request for a
    different model than the loaded one switches models only when no other request is being served;
    otherwise Busy is raised (the caller answers 409) rather than queueing behind an unbounded stream.
    """
    async with life_lock:
        loaded = _loaded_model()
        if loaded and not backend_info["up"]:
            await _refresh_backend()          # started outside the gateway a moment ago
        if loaded and backend_info["up"] and (model is None or model == loaded):
            return loaded
        want = model or loaded or _config().get("MODEL")
        if want not in _models():
            raise StartFailed(f"model {want!r} is not on disk (scripts/fetch.sh {want})")
        if loaded and want != loaded and _active(rid):
            raise Busy(f"model {loaded!r} is loaded and {len(_active(rid))} request(s) are in flight, so the server "
                       f"cannot switch to {want!r} now. Retry when it is idle, or request {loaded!r}.")
        life["starting"] = want
        t0 = time.time()
        try:
            rc, out = await _run("backend.sh", want)
        finally:
            life["starting"] = None
        if rc != 0:
            life["last_error"] = f"start of {want} failed: {out.strip()[-300:]}"
            raise StartFailed(life["last_error"])
        backend_info.update(up=False, model=None)
        await _refresh_backend()
        life.update(starts=life["starts"] + 1, last_load_s=round(time.time() - t0, 1), last_error=None,
                    last_activity=time.time())
        return want


async def unload(reason, force=False):
    if force and life_lock.locked():
        # a load (or another unload) holds the lock and may be stuck: kill the server first, then take the lock
        await _run("stop.sh")
    async with life_lock:
        if not _backend_pid():
            return False, "no model is loaded"
        if _active() and not force:
            return False, f"{len(_active())} request(s) in flight"
        life.update(unloads=life["unloads"] + 1, last_unload_reason=reason)
        await _run("stop.sh")
        backend_info.update(up=False, model=None, processing=0, deferred=0)
        return True, "unloaded"


def _unload_in(now=None):
    """Seconds until the automatic unload, or None when none is scheduled (off, busy, kept alive, disabled)."""
    now = now or time.time()
    idle = _idle_min()
    if not _backend_pid() or inflight or idle <= 0 or life["keep_until"] == math.inf:
        return None
    return max(0.0, max(life["last_activity"] + idle * 60, life["keep_until"]) - now)


async def idle_watcher():
    while True:
        await asyncio.sleep(2.0)
        try:
            if _unload_in() == 0.0 and not life_lock.locked():
                await unload(f"idle for {_idle_min():g} min")
        except Exception as e:   # never let the watcher die
            life["last_error"] = f"idle watcher: {e!r}"


def _keep_alive(minutes, now=None):
    """minutes > 0: hold until now + minutes; -1: until changed; 0: back to the idle rule."""
    now = now or time.time()
    if minutes < 0:
        life["keep_until"] = math.inf
    elif minutes == 0:
        life["keep_until"] = 0.0
    else:
        life["keep_until"] = now + minutes * 60


def _state():
    now = time.time()
    pid = _backend_pid()
    ku = life["keep_until"]
    st = "starting" if life["starting"] else "ready" if (pid and backend_info["up"]) else "starting" if pid else "off"
    cfg = _config()
    return {
        "state": st, "model": life["starting"] or _loaded_model(), "default_model": cfg.get("MODEL"), "mode": cfg.get("MODE"),
        "idle_unload_min": _idle_min(), "inflight": len(inflight),
        "idle_s": round(now - life["last_activity"], 1) if pid and not inflight else 0.0,
        "unload_in_s": None if _unload_in(now) is None else round(_unload_in(now), 1),
        "keep_alive": {"mode": "until_changed" if ku == math.inf else "timed" if ku > now else "off",
                       "until": None if ku in (0.0, math.inf) or ku <= now else round(ku, 1),
                       "remaining_s": None if ku in (0.0, math.inf) or ku <= now else round(ku - now, 1)},
        "rss_backend_gb": round(_rss(pid) / 2**30, 2) if pid else 0.0, "rss_gateway_gb": round(_rss(os.getpid()) / 2**30, 2),
        "starts": life["starts"], "unloads": life["unloads"], "last_load_s": life["last_load_s"],
        "last_unload_reason": life["last_unload_reason"], "last_error": life["last_error"],
    }


# ---------- request accounting ----------
def _finish(rid, status, timings=None, usage=None, ttft=None, error=None):
    info = inflight.pop(rid, None)
    if info is None:
        return
    now = time.time()
    life["last_activity"] = now            # idle time counts from the end of the last request
    if info.get("keep_alive") is not None:
        ka = info["keep_alive"]
        if ka < 0:
            life["keep_until"] = math.inf
        elif ka > 0 and life["keep_until"] != math.inf:
            life["keep_until"] = max(life["keep_until"], now + ka * 60)
    t = timings or {}
    rec = {
        "id": rid, "t_start": round(info["start"], 3), "path": info["path"], "stream": info["stream"],
        "model": info.get("model"), "load_wait_s": info.get("load_wait_s"),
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
        # time not spent computing = model load + waiting for a free slot (+ small HTTP overhead)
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


def _err(status, message, type_):
    return JSONResponse({"error": {"message": message, "type": type_, "code": status}}, status_code=status)


async def list_models(request):
    """OpenAI /v1/models: every model on disk (any of them can be requested), default first. Loads nothing."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    names = list(_models())
    default = _config().get("MODEL")
    names.sort(key=lambda n: n != default)
    return JSONResponse({"object": "list", "data": [{"id": n, "object": "model", "owned_by": "local-llm",
                                                     "loaded": n == _loaded_model()} for n in names]})


async def proxy(request):
    global counter
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    path = "/v1/" + request.path_params["path"]
    body = await request.body()
    headers = {"Authorization": f"Bearer {KEY}", "Content-Type": request.headers.get("content-type", "application/json")}
    if request.method == "GET":
        if not backend_info["up"]:
            return _err(503, "no model is loaded; POST a request or /admin/load first", "model_off")
        try:
            r = await client.get(BACKEND + path, headers=headers, timeout=10)
        except httpx.HTTPError as e:
            return _err(503, f"backend unavailable: {e!r}", "backend")
        return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type"))

    stream, want, keep = False, None, None
    try:
        j = json.loads(body)
        stream = bool(j.get("stream"))
        if j.get("model") in _models():       # unknown names (e.g. "gpt-4o") mean: the loaded or default model
            want = j["model"]
        if "keep_alive" in j:                 # gateway extension (minutes); llama-server never sees it
            keep = float(j.pop("keep_alive"))
            body = json.dumps(j).encode()
    except Exception:
        pass
    counter += 1
    rid = counter
    inflight[rid] = {"start": time.time(), "path": path, "stream": stream, "active": False, "keep_alive": keep}
    try:
        model = await ensure_loaded(want, rid)
    except Busy as e:
        _finish(rid, 409, error=str(e))
        return _err(409, str(e), "model_busy")
    except StartFailed as e:
        _finish(rid, 503, error=str(e))
        return _err(503, f"could not load the model: {e}", "model_start_failed")
    except BaseException:                      # client went away while the model was loading
        _finish(rid, 499, error="client disconnected while the model was loading")
        raise
    inflight[rid].update(active=True, model=model, load_wait_s=round(time.time() - inflight[rid]["start"], 2))
    try:
        req = client.build_request("POST", BACKEND + path, content=body, headers=headers)
        resp = await client.send(req, stream=True)
    except httpx.HTTPError as e:
        _finish(rid, 503, error=repr(e))
        return _err(503, f"backend unavailable: {e!r}", "backend")

    if not stream or resp.status_code != 200:
        try:
            data = await resp.aread()
        except httpx.HTTPError as e:
            _finish(rid, 502, error=repr(e))
            return _err(502, repr(e), "backend")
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


# ---------- admin ----------
async def _json(request):
    try:
        b = await request.body()
        return json.loads(b) if b.strip() else {}
    except Exception:
        return None


async def admin_state(request):
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    return JSONResponse(_state())


async def admin_models(request):
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    all_ = tomllib.load(open(ROOT / "models.toml", "rb"))
    return JSONResponse({"loaded": _loaded_model(), "default": _config().get("MODEL"),
                         "models": [{"name": k, "params": v.get("params"), "size_gb": v.get("size_gb"),
                                     "chat": v.get("chat", True), "reasoning": v.get("reasoning", "toggle"),
                                     "on_disk": (ROOT / "models" / v["file"]).exists()} for k, v in all_.items()]})


async def admin_load(request):
    """Load a model now ({"model": name}; default model without a body). Switches if another one is loaded and idle."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    j = await _json(request)
    if j is None:
        return _err(400, 'body must be JSON, e.g. {"model": "qwen3.5-2b"} or empty', "bad_request")
    name = j.get("model") or _config().get("MODEL")
    if name not in _models():
        return _err(400, f"model {name!r} is not on disk; on disk: {', '.join(_models())}", "bad_request")
    try:
        await ensure_loaded(name)
    except Busy as e:
        return _err(409, str(e), "model_busy")
    except StartFailed as e:
        return _err(503, str(e), "model_start_failed")
    return JSONResponse(_state())


async def admin_unload(request):
    """Unload now, always: kills the server even with requests in flight or a load in progress (those requests
    end with an error). {"force": false} restores the old polite behaviour (409 while requests are in flight)."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    j = await _json(request) or {}
    n_cut = len(_active())
    ok, msg = await unload("requested", force=bool(j.get("force", True)))
    if not ok and "in flight" in msg:
        return _err(409, msg + "; retry later or omit force", "model_busy")
    return JSONResponse({**_state(), "result": msg, "requests_cut": n_cut if ok else 0})


async def admin_keepalive(request):
    """{"minutes": N}: N > 0 keep the model loaded for N minutes; -1 until changed; 0 back to the idle rule."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    j = await _json(request)
    try:
        minutes = float(j["minutes"])
    except Exception:
        return _err(400, 'body must be {"minutes": N} (N > 0, -1 = until changed, 0 = normal idle rule)', "bad_request")
    _keep_alive(minutes)
    return JSONResponse(_state())


async def stats(request):
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    n = int(request.query_params.get("seconds", 120))
    recent = [r for r in requests_log if r["status"] == 200 and r.get("decode_tps")]
    last = recent[-20:]
    avg = lambda k: round(sum(r[k] for r in last if r.get(k)) / max(1, sum(1 for r in last if r.get(k))), 2) if last else None
    now = time.time()
    return JSONResponse({
        "now": now,
        "backend": backend_info, "state": _state(),
        "llm_cores": _cores(_config().get("CORES", "4-7")), "mode": _config().get("MODE"),
        "inflight": [{"id": k, "age_s": round(now - v["start"], 1), "path": v["path"], "stream": v["stream"]} for k, v in inflight.items()],
        "queue_depth": backend_info["deferred"],
        "samples": list(samples)[-n:],
        "requests": list(requests_log)[-100:][::-1],
        "avg_last20": {"decode_tps": avg("decode_tps"), "prefill_tps": avg("prefill_tps"), "ttft_s": avg("ttft_s")},
        "totals": {"requests": counter, "errors": sum(1 for r in requests_log if r["status"] != 200)},
    })


async def healthz(request):
    s = _state()
    return JSONResponse({"gateway": "ok", "state": s["state"], "model": s["model"], "default_model": s["default_model"]})


async def page(request):
    name = request.path_params.get("name", "chat")
    if name not in ("chat", "dashboard"):
        return Response("not found", status_code=404)
    return FileResponse(ROOT / "web" / f"{name}.html", headers={"Cache-Control": "no-store"})


@contextlib.asynccontextmanager
async def lifespan(app):
    global client, life_lock
    life_lock = asyncio.Lock()
    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=None, write=30, pool=None),
                               limits=httpx.Limits(max_connections=64))
    await _refresh_backend()
    tasks = [asyncio.create_task(sampler()), asyncio.create_task(backend_poller()), asyncio.create_task(idle_watcher())]
    yield
    for t in tasks:
        t.cancel()
    await client.aclose()


app = Starlette(
    routes=[
        Route("/", page), Route("/healthz", healthz), Route("/stats", stats),
        Route("/admin/state", admin_state), Route("/admin/models", admin_models),
        Route("/admin/load", admin_load, methods=["POST"]), Route("/admin/switch", admin_load, methods=["POST"]),
        Route("/admin/unload", admin_unload, methods=["POST"]), Route("/admin/keepalive", admin_keepalive, methods=["POST"]),
        Route("/v1/models", list_models),
        Route("/v1/{path:path}", proxy, methods=["GET", "POST"]),
        Mount("/static", StaticFiles(directory=ROOT / "web")),
        Route("/{name}", page),
    ],
    lifespan=lifespan,
)
