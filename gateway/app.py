"""Gateway in front of llama-server, with on-demand loading of several models side by side.

- API-key auth (Bearer) on everything except the static web UI, /healthz and /v1/register. The master key is the
  admin; other accounts (accounts.py) see only the models the admin allows, and their own tasks and chats.
- Proxy of the OpenAI-compatible API (/v1/*), streaming or not, routed by the request's "model".
- Several models can be loaded at once, one llama-server each (own port), as long as together they fit under
  MEM_CAP_GB. A request for a model that is not loaded loads it (one load at a time, shared by concurrent
  requests); if RAM is short, the least recently used idle models are unloaded first. A model in use or kept
  alive is never unloaded to make room: the request waits up to SWITCH_WAIT_S, then gets 409.
- Each model is unloaded after IDLE_UNLOAD_MIN minutes without requests, unless a keep-alive holds it.
- Tasks (/v1/tasks): a saved instruction + JSON Schema; each run sends only the new input. The fixed part is a
  byte-identical prompt prefix, so llama-server reuses its KV cache and only the input is processed.
- Per-request log (metadata only, never prompt or completion text): tokens in/out/cached, prefill and decode
  tokens/s, time to first token, queue wait, model-load wait.
- 1 Hz sampling of CPU per core and RAM from /proc, RSS of the LLM stack; /stats (JSON) for the dashboard.

Dependencies: starlette, uvicorn, httpx. No psutil: /proc is enough on Linux.
"""
import asyncio, collections, contextlib, functools, html, json, math, os, re, secrets, shutil, time, tomllib, weakref
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import JSONResponse, Response, StreamingResponse, FileResponse, RedirectResponse
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles

import db as D
import config as C                       # settings, model catalogue, .env
import accounts as A                     # accounts, chats, settings (SQLite)
import guard as Gd                       # filters for questions and answers
import checks as Chk                     # connection point for own classifiers
import policy as Pol                     # tiers and limits
import scheduler as S                    # who may use the model next
import tools as T                        # built-in tools (calculator, finance, web APIs, ...)

ROOT = Path(__file__).resolve().parent.parent
RUNM = ROOT / "run" / "models"          # <name>.pid and <name>.port of each loaded model (written by backend.sh)
TASKS = ROOT / "tasks"                  # <name>.json task definitions
KEY = C.env().get("LLM_MASTER_KEY") or Path(os.environ.get("LLM_KEYFILE", Path.home() / ".config/local-llm/key")).read_text().strip()
BKEYFILE = ROOT / "run" / "backend.key"  # key between this process and the model servers


def _backend_key():
    if not BKEYFILE.exists():
        BKEYFILE.parent.mkdir(exist_ok=True)
        with os.fdopen(os.open(BKEYFILE, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32) + "\n")
    return BKEYFILE.read_text().strip()


BKEY = _backend_key()
HOST = "127.0.0.1"
HIST_SECONDS = 300
START_TIMEOUT_S = 150      # minimum; backend.sh gives up after LOAD_TIMEOUT_S (config.env) without /health

client: httpx.AsyncClient = None  # set at startup
requests_log = collections.deque(maxlen=500)   # finished requests, newest last
samples = collections.deque(maxlen=HIST_SECONDS)  # 1 Hz system samples
inflight = {}                                  # id -> dict(start, path, stream, active, model, want)
counter = 0
backends = {}     # name -> {"up", "port", "slots_total", "n_ctx", "processing", "deferred"} for loaded models
backend_info = {"up": False, "model": None, "slots_total": None, "n_ctx": None, "processing": 0, "deferred": 0}  # summary

# on-demand state
life_lock = None                 # asyncio.Lock: serialises loads and unloads
last_used = {}                   # name -> end of its last request (or of its load), epoch s
inst_used = {}                   # copy -> end of its last request
keep_until = {}                  # name -> keep-alive deadline (epoch s); math.inf = until changed
life = {"starting": None,        # model name while a load is running
        "starts": 0, "unloads": 0, "last_load_s": None, "last_error": None, "last_unload_reason": None}


# ---------- config and models ----------
_config = C.config


def _cfg_float(key, default):
    try:
        return float(_config().get(key, default))
    except ValueError:
        return float(default)


def _idle_min():
    return max(0.0, _cfg_float("IDLE_UNLOAD_MIN", 5))


_cores = C.cores
_all_models = C.models
FAKE = "fake"                            # built-in test model: instant, deterministic (client/fake_llm.py)


def _models():
    """name -> entry for the models that can be used: those on disk, and the fake."""
    return {**{k: v for k, v in _all_models().items() if (ROOT / "models" / v["file"]).exists()}, FAKE: {"file": "", "reasoning": "toggle"}}


def _device(name):
    return FAKE if name == FAKE else _all_models().get(name, {}).get("device") or _config().get("DEVICE", "cpu")


def _base(inst):
    """The model of a copy: "x@2" -> "x"."""
    return inst.split("@")[0]


def _copies(model):
    """Running copies of a model, the first one first."""
    return sorted((i for i in _loaded() if _base(i) == model), key=lambda i: int(i.partition("@")[2] or 1))


def _max_copies(model):
    return int(_all_models().get(model, {}).get("copies") or 1)


def _core_groups():
    return R.groups(C.cores(_config()["CORES"]), int(_config()["THREADS"]))


def _cores_of(inst):
    """The cores a running copy really has."""
    try:
        return C.cores((RUNM / f"{inst}.cores").read_text().strip())
    except (OSError, ValueError):
        return C.cores(_config()["CORES"])


def _cards_of(inst):
    """The graphics cards a running copy has; [] if unknown."""
    try:
        return [int(x) for x in (RUNM / f"{inst}.cards").read_text().strip().split(",") if x]
    except (OSError, ValueError):
        return []


def _group_map():
    """{copy: group}. Copies in one group take turns, the others work at the same time: per core set, and per graphics card."""
    on = {i: _device(_base(i)) for i in _loaded()}
    gpu = {i: _cards_of(i) for i, d in on.items() if d == "gpu"}
    if all(gpu.values()):
        gpu = {i: f"gpu{n}" for i, n in R.overlap_groups(gpu).items()}
    else:                                     # of one of them the card is unknown: to be safe, all take turns
        gpu = dict.fromkeys(gpu, "gpu")
    return {**R.overlap_groups({i: _cores_of(i) for i, d in on.items() if d == "cpu"}), **gpu}


def _free_group(model):
    """For one more copy: a core set, or graphics cards, that no running copy touches; None if there is none."""
    if _device(model) == "gpu":
        used = {c for i in _loaded() for c in _cards_of(i)}
        try:
            return R.pick_cards([c for c in R.card_state if c["id"] not in used], _need_bytes(model), _all_models()[model].get("cards", "auto")) or None
        except ValueError:
            return None
    if _device(model) != "cpu":
        return _device(model)
    return R.free_group(_core_groups(), [_cores_of(i) for i in _loaded() if _device(_base(i)) == "cpu"])


def _instances(model):
    """For the scheduler. A model that is not running (any more) counts as one copy, so the request goes on and gets a clear error."""
    ins = [i for i in _copies(model) if backends.get(i, {}).get("up")] if model != FAKE else []
    gs, d = _group_map() if _device(model) != FAKE else {}, _device(model)
    return [{"id": i, "slots": _slots(i), "group": gs.get(i, 0 if d == "cpu" else d)} for i in ins or [model]]


def _inst_busy(inst):
    return [k for k, v in inflight.items() if v.get("inst") == inst or not v.get("inst") and (v.get("model") or v.get("want")) == _base(inst) and "@" not in inst]


def _slots(name):
    """Slots of the running server; before that, as configured."""
    if name == FAKE:
        return 64
    try:
        return int((RUNM / f"{name}.slots").read_text())
    except (OSError, ValueError):
        return int(_all_models().get(_base(name), {}).get("parallel") or _config().get("PARALLEL", 4))


def _pid(name):
    """pid of the model's llama-server if it is running, else None."""
    try:
        pid = int((RUNM / f"{name}.pid").read_text())
        os.kill(pid, 0)
        if b"llama-server" not in Path(f"/proc/{pid}/cmdline").read_bytes():
            return None
        return pid
    except (OSError, ValueError):
        return None


def _loaded():
    """name -> pid of every running model server."""
    out = {}
    for f in RUNM.glob("*.pid") if RUNM.exists() else []:
        pid = _pid(f.stem)
        if pid:
            out[f.stem] = pid
    return out


def _rurl(rid):
    """Address of the copy that serves this request."""
    return _url(inflight[rid].get("inst") or inflight[rid]["model"])


def _url(name):
    if name == FAKE:
        return "http://fake"
    try:
        return f"http://{HOST}:{int((RUNM / f'{name}.port').read_text())}"
    except (OSError, ValueError):
        return None


def _answers(name):
    """May a request that names no model end up here? Not at a model for speech or for reading scans, which is only loaded to help another one."""
    return _models().get(name, {}).get("chat", True) is not False and (name != A.settings()["media"]["reader_model"] or name == _config().get("MODEL"))


def _primary():
    """The model a request without a known model name goes to: the most recently used loaded one."""
    names = [n for n in _loaded() if _answers(_base(n))]
    return _base(max(names, key=lambda n: last_used.get(_base(n), 0))) if names else None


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


def _rss_backends():
    return sum(_rss(p) for p in _loaded().values())


async def sampler():
    prev = _cpu_times()
    while True:
        await asyncio.sleep(1.0)
        cur = _cpu_times()
        cpu = [round(100 * (1 - (c[1] - p[1]) / max(1, c[0] - p[0])), 1) for p, c in zip(prev, cur)]
        prev = cur
        m = _meminfo()
        samples.append({
            "t": time.time(), "cpu": cpu,
            "mem_total": m["MemTotal"], "mem_avail": m["MemAvailable"],
            "rss_backend": _rss_backends(), "rss_gateway": _rss(os.getpid()),
            "inflight": len(inflight),
            "processing": backend_info["processing"], "deferred": backend_info["deferred"],
        })


async def _refresh_one(name):
    """Health, slot count and queue depth of one model server (cheap)."""
    h = {"Authorization": f"Bearer {BKEY}"}
    url = _url(name)
    if not url or not _pid(name):
        backends.pop(name, None)
        return
    b = backends.setdefault(name, {"up": False, "port": None, "slots_total": None, "n_ctx": None,
                                   "processing": 0, "deferred": 0})
    b["port"] = int(url.rsplit(":", 1)[1])
    if R.pauser.paused and b["up"]:                # frozen: it cannot answer, but it is fine
        return
    try:
        r = await client.get(f"{url}/health", headers=h, timeout=2)
        b["up"] = r.status_code == 200
        if b["up"]:
            if b["slots_total"] is None:
                p = (await client.get(f"{url}/props", headers=h, timeout=2)).json()
                b["slots_total"] = p.get("total_slots")
                b["n_ctx"] = p.get("default_generation_settings", {}).get("n_ctx")
            txt = (await client.get(f"{url}/metrics", headers=h, timeout=2)).text
            for line in txt.splitlines():
                if line.startswith("llamacpp:requests_processing"):
                    b["processing"] = int(float(line.split()[-1]))
                elif line.startswith("llamacpp:requests_deferred"):
                    b["deferred"] = int(float(line.split()[-1]))
    except Exception:
        b.update(up=False, processing=0, deferred=0)


async def _refresh_backend():
    loaded = _loaded()
    for name in list(backends):
        if name not in loaded:
            backends.pop(name, None)
    for name in loaded:
        await _refresh_one(name)
    prim = _primary()
    pb = backends.get(prim, {})
    backend_info.update(up=bool(pb.get("up")), model=prim if pb.get("up") else None,
                        slots_total=pb.get("slots_total"), n_ctx=pb.get("n_ctx"),
                        processing=sum(b["processing"] for b in backends.values()),
                        deferred=sum(b["deferred"] for b in backends.values()))


async def backend_poller():
    n = 0
    while True:
        if n % 8 == 0 and (ROOT / "bin" / "llama-server-gpu").exists():
            await R.read_cards()
        n += 1
        await _refresh_backend()
        await asyncio.sleep(2.0)


# ---------- on-demand lifecycle ----------
class Busy(Exception):
    pass


class StartFailed(Exception):
    pass


async def _run(script, *args, env=None):
    return await _run_path(ROOT / "scripts" / script, *args, env=env)


async def _run_path(script, *args, env=None):
    p = await asyncio.create_subprocess_exec(str(script), *args, stdin=asyncio.subprocess.DEVNULL,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                             start_new_session=True, env={**os.environ, **(env or {})})   # detached from the gateway's session
    limit = max(START_TIMEOUT_S, _cfg_float("LOAD_TIMEOUT_S", 360) + 30)
    try:
        out, _ = await asyncio.wait_for(p.communicate(), limit)
    except asyncio.TimeoutError:
        return 1, f"{script} did not finish within {limit:g} s"
    return p.returncode, out.decode("utf8", "replace")[-600:]


def _active(exclude=None, model=None):
    """Requests being served by llama-server (not those still waiting for a load), optionally of one model."""
    return [k for k, v in inflight.items() if v.get("active") and k != exclude and (model is None or v.get("model") == model)]


def _wanted(model):
    """Requests in flight for `model`: being served, or waiting for it to load."""
    return [k for k, v in inflight.items() if (v.get("model") or v.get("want")) == model]


def _kept(name, now=None):
    return keep_until.get(name, 0.0) > (now or time.time())


def _need_bytes(name):
    """RAM a model needs to load: as measured before, else file size + 2 GB (KV cache, buffers)."""
    mm = C.mmproj_path(name) if _models()[name].get("mmproj") else None
    return R.need_bytes(name, (ROOT / "models" / _models()[name]["file"]).stat().st_size + (mm.stat().st_size if mm and mm.exists() else 0))


def _plan_room(want):
    """Models to unload so that `want` fits, least recently used first; None if that is not possible now
    (the models in the way are busy or kept alive). Raises StartFailed if it can never fit."""
    cap = _cfg_float("MEM_CAP_GB", 20) * 2**30
    need = _need_bytes(want)
    if need > cap:
        raise StartFailed(f"{want} needs ~{need / 2**30:.1f} GB, above the {cap / 2**30:g} GB cap (MEM_CAP_GB)")
    loaded = {n: _rss(p) for n, p in _loaded().items() if n != want}
    used, avail = sum(loaded.values()), _meminfo()["MemAvailable"] - _cfg_float("LEAVE_FREE_GB", 0) * 2**30
    now = time.time()
    free = sorted((n for n in loaded if not _inst_busy(n) and ("@" in n or not _wanted(n) and not _kept(n, now))), key=lambda n: ("@" not in n, last_used.get(_base(n), 0)))
    out = []
    while used + need > cap or need > avail:
        if not free:
            return None
        n = free.pop(0)
        out.append(n)
        used -= loaded[n]
        avail += loaded[n]
    if _device(want) == "gpu" and R.card_state and int(_cfg_float("GPU_LAYERS", 999)) >= 99:       # the same on the graphics cards
        ms = [{"id": n, "cards": _cards_of(n), "size": _need_bytes(_base(n)), "used": last_used.get(_base(n), 0),
               "busy": bool(_inst_busy(n) or "@" not in n and (_wanted(n) or _kept(n, now)))} for n in loaded if n not in out and _cards_of(n)]
        try:
            more = R.room_on_cards(R.card_state, need, _all_models()[want].get("cards", "auto"), ms)
        except ValueError as e:
            raise StartFailed(f"{want}: {e}") from None
        return None if more is None else out + more
    return out


def _fits_beside(model):
    """Room for one more copy without unloading anything."""
    need = _need_bytes(model)
    return need + _rss_backends() <= _cfg_float("MEM_CAP_GB", 20) * 2**30 and need <= _meminfo()["MemAvailable"] - _cfg_float("LEAVE_FREE_GB", 0) * 2**30


async def _launch(inst):
    """Run backend.sh for a copy, with its own cores if a set is free (else the first set, shared in turns)."""
    gs, g = _core_groups(), _free_group(_base(inst))
    i = g if isinstance(g, int) else 0
    polite = P.in_hours(_config().get("POLITE_HOURS", ""), time.localtime().tm_hour)
    cards = []
    if _device(_base(inst)) == "gpu" and await R.read_cards():
        others = {c for n in _loaded() if n != inst for c in _cards_of(n)}
        try:
            cards = R.pick_cards([c for c in R.card_state if "@" not in inst or c["id"] not in others], _need_bytes(_base(inst)), _all_models()[_base(inst)].get("cards", "auto"), others)
        except ValueError as e:
            return 1, str(e)
        if cards is None:
            if int(_cfg_float("GPU_LAYERS", 999)) >= 99:
                return 1, "not enough free memory on the graphics cards"
            cards = [c["id"] for c in R.card_state]            # only a part of the model goes on them
    return await _run("backend.sh", inst, env={"LLM_CARDS": ",".join(map(str, cards)), "LLM_CORES": ",".join(map(str, gs[i])), "LLM_NEED_KB": str(_need_bytes(_base(inst)) // 1024),
                                               "BACKGROUND_NOW": "1" if polite and _config().get("BACKGROUND") == "1" else "0"})


async def start_copy(model):
    """One more copy of a running model, next to the others."""
    async with life_lock:
        have = {int(i.partition("@")[2] or 1) for i in _copies(model)}
        n = next(i for i in range(2, 100) if i not in have)
        if len(have) >= _max_copies(model) or not have or _free_group(model) is None or not _fits_beside(model):
            return
        inst = f"{model}@{n}"
        life["copy"] = inst
        try:
            rc, out = await _launch(inst)
        finally:
            life["copy"] = None
        if rc != 0:
            life["last_error"] = f"start of {inst} failed: {out.strip()[-300:]}"
            return
        inst_used[inst] = time.time()
        await _refresh_one(inst)
    sched._grant()


async def _stop(name, reason):
    await _run("stop.sh", name)
    backends.pop(name, None)
    if not _copies(_base(name)):
        keep_until.pop(_base(name), None)
    inst_used.pop(name, None)
    life.update(unloads=life["unloads"] + 1, last_unload_reason=f"{name}: {reason}")


async def ensure_loaded(model=None, rid=None):
    """Make sure a llama-server for `model` is up and return its name. model=None: the most recently used
    loaded model, else the default. Other models stay loaded unless RAM is short; then the least recently used
    idle ones are unloaded. Models in use or kept alive are never unloaded for this: the call waits up to
    SWITCH_WAIT_S for room, then raises Busy."""
    if model == FAKE:
        return FAKE
    want = model or _primary() or _config().get("MODEL")
    if rid in inflight:
        inflight[rid]["want"] = want
    if _pid(want) and backends.get(want, {}).get("up"):
        return want
    if want not in _models():
        raise StartFailed(f"model {want!r} is not on disk (scripts/fetch.sh {want})")
    while R.pauser.paused and not _pid(want):      # loading would take the processor from those who go first
        await asyncio.sleep(1.0)
    deadline = time.time() + _cfg_float("SWITCH_WAIT_S", 120)
    async with life_lock:
        while True:
            if _pid(want):
                await _refresh_one(want)
                if backends.get(want, {}).get("up"):
                    return want
            if _device(want) == "gpu":
                await R.read_cards()
            evict = _plan_room(want)
            if evict is not None:
                break
            if time.time() > deadline:
                busy = [n for n in _loaded() if n != want]
                raise Busy(f"not enough RAM for {want!r} next to {busy}, which are in use or kept alive. "
                           f"Retry later, unload one (/admin/unload {{\"model\": ...}}), or use a loaded model.")
            await asyncio.sleep(1.0)
        for n in evict:
            await _stop(n, f"unloaded to make room for {want}")
        life.update(starting=want, started=time.time())
        t0 = time.time()
        try:
            rc, out = await _launch(want)
        finally:
            life["starting"] = None
        if rc != 0:
            life["last_error"] = f"start of {want} failed: {out.strip()[-300:]}"
            raise StartFailed(life["last_error"])
        backends.pop(want, None)
        await _refresh_one(want)
        last_used[want] = time.time()
        life.update(starts=life["starts"] + 1, last_load_s=round(time.time() - t0, 1), last_error=None)
        return want


async def unload(reason, force=False, model=None):
    """Unload `model` (None = every loaded model). force: also when requests are in flight (they end with an
    error) or a load is running (it is killed)."""
    if force and life_lock.locked() and life["starting"] and model in (None, life["starting"]):
        await _run("stop.sh", life["starting"])   # a stuck load holds the lock: kill it, then take the lock
    async with life_lock:
        names = [n for n in (sorted(_copies(model), reverse=True) if model else list(_loaded())) if _pid(n)]
        if not names:
            return False, "no model is loaded" if model is None else f"{model} is not loaded"
        busy = [n for n in {_base(x) for x in names} if _active(model=n)]
        if busy and not force:
            return False, f"{sum(len(_active(model=n)) for n in busy)} request(s) in flight on {busy}"
        for n in names:
            await _stop(n, reason)
        return True, "unloaded " + ", ".join(names)


def _unload_in(name, now=None):
    """Seconds until the automatic unload of `name`, or None when none is scheduled."""
    now = now or time.time()
    idle = _idle_min()
    if not _pid(name) or _wanted(name) or idle <= 0 or keep_until.get(name) == math.inf:
        return None
    return max(0.0, max(last_used.get(name, now) + idle * 60, keep_until.get(name, 0.0)) - now)


async def idle_watcher():
    while True:
        await asyncio.sleep(2.0)
        try:
            for name in {_base(i) for i in _loaded()}:
                if _unload_in(name) == 0.0 and not life_lock.locked():
                    await unload(f"idle for {_idle_min():g} min", model=name)
        except Exception as e:   # never let the watcher die
            life["last_error"] = f"idle watcher: {e!r}"


def _keep_alive(name, minutes, now=None):
    """minutes > 0: hold until now + minutes; -1: until changed; 0: back to the idle rule."""
    now = now or time.time()
    if minutes < 0:
        keep_until[name] = math.inf
    elif minutes == 0:
        keep_until.pop(name, None)
    else:
        keep_until[name] = now + minutes * 60


def _ka_view(name, now):
    ku = keep_until.get(name, 0.0)
    return {"mode": "until_changed" if ku == math.inf else "timed" if ku > now else "off",
            "until": None if ku in (0.0, math.inf) or ku <= now else round(ku, 1),
            "remaining_s": None if ku in (0.0, math.inf) or ku <= now else round(ku - now, 1)}


def _model_state(name, now):
    """One model with all its copies."""
    pid, cs = _pid(name), _copies(name)
    b = backends.get(name, {})
    u = _unload_in(name, now)
    st = "starting" if life["starting"] == name or (pid and not b.get("up")) else "ready" if pid else "off"
    return {"model": name, "state": st, "port": b.get("port"), "slots": sum(_slots(i) for i in cs) or b.get("slots_total"), "copies": len(cs), "max_copies": _max_copies(name),
            "inflight": len(_wanted(name)), "rss_gb": round(sum(_rss(_pid(i)) for i in cs if _pid(i)) / 2**30, 2) if pid else 0.0,
            "cards": sorted({c for i in cs for c in _cards_of(i)}),
            "idle_s": round(now - last_used.get(name, now), 1) if pid and not _wanted(name) else 0.0,
            "unload_in_s": None if u is None else round(u, 1), "keep_alive": _ka_view(name, now)}


def _load_progress(name):
    """How far a starting model server is: the share of the model file it has read (or mapped into memory), and an estimate of the
    time left. llama-server does not tell. Stays at 99% while it prepares after reading."""
    took = time.time() - life.get("started", time.time())
    out = {"model": name, "percent": 0, "elapsed_s": round(took, 1), "left_s": None}
    try:
        pid, size = _pid(name), (ROOT / "models" / _all_models()[name]["file"]).stat().st_size
        read = int(Path(f"/proc/{pid}/io").read_text().split("rchar:")[1].split()[0])
        part = min(0.99, max(read, _rss(pid)) / size)
        out["percent"] = int(part * 100)
        if part > 0.05:
            out["left_s"] = round(took * (1 - part) / part)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        pass
    return out


def _state():
    """Summary for the UI: top-level fields describe the model a request without a model name would use (the
    loading one while a load runs); "loaded" lists every model server."""
    now = time.time()
    cfg = _config()
    prim = life["starting"] or _primary()
    per = [_model_state(n, now) for n in sorted({_base(i) for i in _loaded()} | ({life["starting"]} - {None}))]
    p = next((s for s in per if s["model"] == prim), None) or _model_state(cfg.get("MODEL"), now)
    return {
        "paused": R.view(), "loading": _load_progress(life["starting"]) if life["starting"] else None,
        "state": p["state"], "model": prim, "default_model": cfg.get("MODEL"),
        "idle_unload_min": _idle_min(), "inflight": len(inflight),
        "idle_s": p["idle_s"], "unload_in_s": p["unload_in_s"], "keep_alive": p["keep_alive"],
        "rss_backend_gb": round(_rss_backends() / 2**30, 2), "rss_gateway_gb": round(_rss(os.getpid()) / 2**30, 2),
        "mem_cap_gb": _cfg_float("MEM_CAP_GB", 20), "loaded": per, "turn": {k: v for k, v in sched.view().items() if k != "queue"},
        "starts": life["starts"], "unloads": life["unloads"], "last_load_s": life["last_load_s"],
        "last_unload_reason": life["last_unload_reason"], "last_error": life["last_error"],
    }


sched = S.Scheduler(_instances, lambda: int(_cfg_float("MAX_QUEUE", 100)), held=lambda w, running: B.allow(w, running))


# ---------- request accounting ----------
def _begin(path, stream=False, keep=None, account=None, priority=1, text=None, private=False):
    """text: the request body, kept only if the admin has switched on logging of prompts, and never with private ("store": false)."""
    global counter
    counter += 1
    inflight[counter] = {"start": time.time(), "path": path, "stream": stream, "active": False, "keep_alive": keep,
                         "account": account, "priority": 2 if path == "/v1/jobs" else priority}
    text = Media.slim(text) if isinstance(text, str) else json.loads(Media.slim(json.dumps(text))) if text and Media.has_images(text) else text      # no pictures in the log
    if text:                                  # the start of a conversation identifies it, to find its copy again
        head = json.dumps(text[:next((i for i, m in enumerate(text) if m.get("role") == "user"), 0) + 1], ensure_ascii=False) if isinstance(text, list) else text[:800] if isinstance(text, str) else repr(text)[:800]
        inflight[counter]["sticky"] = hash((account, head))
    if text is not None and not private and A.settings()["log_content"]:
        inflight[counter].update(request=text if isinstance(text, str) else json.dumps(text, ensure_ascii=False), response="")
    return counter


def _said(rid, text):
    """Collect the answer for the log, if that is on."""
    if text and "response" in inflight.get(rid, ()):
        inflight[rid]["response"] += text


def _tier_order(account):
    acc = A.account(account) if account else None
    return Pol.ORDER[Pol.of(acc)["priority"]] if acc else 0


def _priority(request, j=None):
    """0 for the web chat, 2 for "priority": "low", else 1."""
    if isinstance(j, dict) and j.pop("priority", None) == "low":
        return 2
    return 0 if request.headers.get("x-llm-web") == "1" else 1


def _finish(rid, status, timings=None, usage=None, ttft=None, error=None):
    info = inflight.pop(rid, None)
    if info is None:
        return
    if info.get("ticket"):
        sched.release(info["ticket"])
    now = time.time()
    model = info.get("model")
    if model:
        if info.get("inst"):
            inst_used[info["inst"]] = now
        last_used[model] = now              # idle time counts from the end of the last request
        ka = info.get("keep_alive")
        if ka is not None:
            if ka < 0:
                keep_until[model] = math.inf
            elif ka > 0 and keep_until.get(model) != math.inf:
                keep_until[model] = max(keep_until.get(model, 0.0), now + ka * 60)
    t = timings or {}
    rec = {
        "id": rid, "t_start": round(info["start"], 3), "path": info["path"], "stream": info["stream"],
        "model": model, "account": info.get("account"), "load_wait_s": info.get("load_wait_s"),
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
        A.log_request({**rec, "t": info["start"], "day": A.today(), "output_tokens": rec["completion_tokens"], "stream": int(bool(info["stream"])),
                       "compute_s": round(((t.get("prompt_ms") or 0) + (t.get("predicted_ms") or 0)) / 1000, 3) if t else None,
                       "request": info.get("request"), "response": info.get("response")})
    except Exception as e:                  # the log must never break a request
        print(f"request log: {e!r}", flush=True)


_touched = {}


def is_master(key):
    return secrets.compare_digest(str(key).encode(), KEY.encode())


def _account(request):
    """The account of the request's key or browser session ({"name", "role", "limits"}), or None."""
    a = request.headers.get("authorization", "")
    key = a[7:].strip() if a.startswith("Bearer ") else request.headers.get("x-api-key", "")
    if not key:
        return Auth.from_cookie(request)
    if is_master(key):
        return A.account("admin")
    acc = A.lookup(key)
    if acc and time.time() - _touched.get(A._hash(key), 0) > 60:
        _touched[A._hash(key)] = time.time()
        A.touch(acc["name"], key)
    return acc


def token_cap(acc):
    """Tokens this account may use per day; 0 = no limit."""
    return Pol.of(acc)["tokens_per_day"]


def _over_limit(acc):
    """An error response if the account has used up its tokens for today."""
    cap = token_cap(acc)
    if cap and A.tokens_today(acc["name"]) >= cap:
        return _err(429, f"the daily limit of {cap} tokens for this account is used up; it resets at midnight", "rate_limit")


def _authorized(request):
    acc = _account(request)
    if acc and acc["role"] == "admin" and request.headers.get("x-llm-view") == "user":
        acc = {**acc, "role": "user", "viewing": True, "tier": None, "limits": {}}      # an admin looking at what normal users get; can only take rights away
    if acc and acc.get("only_agent") and (request.method, request.url.path) not in (("POST", "/v1/chat/completions"), ("GET", "/v1/models")):
        acc = None                                 # a key of one agent opens nothing else
    request.state.acc = acc
    D.who.set(acc["name"] if acc else D.NOBODY)      # from here on the database shows this person's rows and no others (db.py)
    return acc


def _admin(acc):
    return bool(acc) and acc["role"] == "admin"


def _deny_admin(request):
    """None if the request is from an admin, else the error response."""
    acc = _authorized(request)
    if not acc:
        return _err(401, "invalid or missing API key", "auth")
    return None if _admin(acc) else _err(403, "admin only", "forbidden")


def _allowed(acc):
    """Models this account may use, in the admin's order. Admins: every model on disk."""
    if _admin(acc):
        return list(_models())
    names = Pol.of(acc)["models"]
    return [m for m in names if m in _models()] + [FAKE]


def _pick(acc, name):
    """Model for a request naming `name` (may be None/unknown). Returns (model or None, error response or None).
    Admins keep the old rule (None = most recently used, else default). Others: an allowed model, never another."""
    if _admin(acc):
        return (name if name in _models() else None), None
    allowed = _allowed(acc)
    if name in allowed:
        return name, None
    if name in _models():
        return None, _err(403, f"model {name!r} is not available to this account; available: {', '.join(allowed) or 'none'}", "model_not_allowed")
    loaded, real = {_base(i) for i in _loaded()}, [m for m in allowed if m != FAKE]
    if not real:
        return None, _err(403, "no model is available to this account (ask the admin)", "model_not_allowed")
    return next((m for m in real if m in loaded and _answers(m)), next(filter(_answers, real), real[0])), None


def _keep_cap(acc, minutes):
    """Non-admins may hold a model for at most max_keep_alive_min minutes (no "until changed")."""
    if minutes is None or _admin(acc):
        return minutes
    cap = float(Pol.of(acc)["max_keep_alive_min"])
    return cap if minutes < 0 else min(float(minutes), cap)


def _err(status, message, type_):
    return JSONResponse({"error": {"message": message, "type": type_, "code": status}}, status_code=status)


async def _acquire(rid, want):
    """Load `want` for request rid. Returns (model, None) or (None, error response)."""
    loop = inflight[rid].get("loop") or {}             # an answer with tools comes back here for each step: what has begun goes on
    if not loop.get("begun") and (e := Ag_.closed_for(inflight[rid].get("account"))):
        _finish(rid, 503, error="closed: see the calendar")
        return None, e
    try:
        model = await ensure_loaded(want, rid)
    except Busy as e:
        _finish(rid, 409, error=str(e))
        return None, _err(409, str(e), "model_busy")
    except StartFailed as e:
        _finish(rid, 503, error=str(e))
        return None, _err(503, f"could not load the model: {e}", "model_start_failed")
    except BaseException:                      # client went away while the model was loading
        _finish(rid, 499, error="client disconnected while the model was loading")
        raise
    inflight[rid]["model"] = model
    try:
        wait = inflight[rid]["wait"] = asyncio.ensure_future(sched.acquire(model, inflight[rid].get("account"),
                                                                        inflight[rid].get("priority", 1) + _tier_order(inflight[rid].get("account")),
                                                                        inflight[rid].get("sticky")))
        try:
            await asyncio.wait({wait})
        except BaseException:                  # the client went away: leave the queue, or give the slot back
            wait.cancel()
            await asyncio.wait({wait})
            if not wait.cancelled() and not wait.exception():
                sched.release(wait.result())
            raise
        if wait.cancelled():                   # cancel_matching() took it out of the queue
            _finish(rid, 499, error="cancelled while waiting in the queue")
            return None, _err(499, "cancelled", "cancelled")
        ticket = wait.result()
    except S.QueueFull as e:
        _finish(rid, 429, error=str(e))
        return None, _err(429, str(e), "queue_full")
    except BaseException:
        _finish(rid, 499, error="client disconnected while waiting in the queue")
        raise
    loop["begun"] = True
    B.used(inflight[rid].get("account"), model)
    inflight[rid].update(active=True, ticket=ticket, inst=sched.inst(ticket), load_wait_s=round(time.time() - inflight[rid]["start"], 2))
    if inflight[rid].get("cancelled"):
        _finish(rid, 499, error="cancelled before start")
        return None, _err(499, "cancelled", "cancelled")
    return model, None


async def list_models(request):
    """OpenAI /v1/models: every model on disk (any of them can be requested), default first. Loads nothing."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    names = _allowed(request.state.acc)
    default = _config().get("MODEL")
    names.sort(key=lambda n: n != default)
    loaded = _loaded()
    return JSONResponse({"object": "list", "data": [{"id": n, "object": "model", "owned_by": "local-llm",
                                                     "loaded": n in loaded} for n in names]})


def _think_off(model, j):
    """Models whose template cannot stop them thinking (LFM2.5 reopens <think> in the answer) get the token banned
    (models.toml: think_off_ban) when a request switches thinking off. Returns True if the body was changed."""
    ban = _models().get(model, {}).get("think_off_ban")
    if not ban or (j.get("chat_template_kwargs") or {}).get("enable_thinking") is not False:
        return False
    lb = j.get("logit_bias")
    if isinstance(lb, dict):
        lb = [[k, v] for k, v in lb.items()]
    j["logit_bias"] = (lb or []) + [[t, False] for t in ([ban] if isinstance(ban, str) else ban)]
    return True


MAX_BODY = 4 * 2**20
busy = {}                                # running handler -> account, for the per-account limit


WITH_FILES = ("/v1/chat/completions", "/v1/read", "/v1/context", "/v1/compact", "/v1/tokenize", "/v1/apply-template")


async def _counted(pieces, key):
    try:
        async for x in pieces:
            yield x
    finally:
        busy.pop(key, None)
        if hasattr(pieces, "aclose"):
            await pieces.aclose()


def abortable(handler):
    """Stop the work when the client disconnects before the response starts. Starlette does not do this for
    non-streamed responses, so a script that timed out would leave the model generating for nobody."""
    async def wrapped(request):
        path = request.url.path
        cap = Media.max_body() if path in WITH_FILES else Media.max_bytes() + 2**20 if path.startswith("/v1/audio/") else MAX_BODY
        too_big = _err(413, f"the request is larger than {cap // 2**20} MB", "too_large")
        if int(request.headers.get("content-length") or 0) > cap:
            return too_big
        if len(await request.body()) > cap:      # cached by Starlette; afterwards only a disconnect can arrive
            return too_big
        acc = _authorized(request)
        if acc and not _admin(acc) and request.method == "POST":
            n = sum(v == acc["name"] for v in busy.values())
            cap = Pol.of(acc)["max_requests"]
            if n >= cap:
                return _err(429, f"this account already has {n} requests running or waiting (limit {cap}); "
                                 "wait for one, or queue work with POST /v1/jobs", "rate_limit")
        if acc and request.method == "POST" and (e := _over_limit(acc)):
            return e
        key = object()
        busy[key], kept = acc["name"] if acc else None, False
        task = asyncio.ensure_future(handler(request))
        try:
            while not (await asyncio.wait({task}, timeout=1))[0]:
                if await request.is_disconnected():
                    task.cancel()
                    await asyncio.wait({task})
                    return Response(status_code=499)
            r = task.result()
            if hasattr(r, "body_iterator"):       # an answer that is still being written counts until it is done, or nobody holds it any more
                r.body_iterator = _counted(r.body_iterator, key)
                weakref.finalize(r.body_iterator, busy.pop, key, None)
                kept = True
            return r
        finally:
            task.cancel()
            if not kept:
                busy.pop(key, None)
    return wrapped


# ---------- tools: the gateway runs the model's tool calls itself ("use_tools" in a chat request) ----------
MAX_TOOL_STEPS = 6                       # model turns with tool calls per request
agents = {}                              # key -> {"client_id", "account", "cancelled"}: running loops, for cancel()


def _typed(m):
    """What someone typed in a message, without the files; None if the message has no such form."""
    c = m.get("content")
    return c if isinstance(c, str) else "\n".join(p["text"] for p in c if isinstance(p, dict) and isinstance(p.get("text"), str)) if isinstance(c, list) else None


def _tool_names(spec, messages, acc):
    texts = [x for m in messages if m.get("role") == "user" and (x := _typed(m)) is not None]
    p = Pol.of(acc)
    if spec == "mine":                   # what this person ticked on the page Tools
        spec = P.my_spec(acc)
    auto = spec is True or spec == "auto" or isinstance(spec, dict)
    names = T.select(spec, texts, {**P.custom_tools(acc), **P.agent_tool(acc)})
    no = [n for n in names if not Pol.may_use(p, n)]
    if no and not auto and spec != "all" and not (isinstance(spec, str) and spec in T.SETS):
        raise ValueError(f"not allowed for this account: {', '.join(no)}")
    out = T.Names(n for n in names if n not in no)
    if auto:                             # which tools only came up in a later question: see T.place
        extra = {**P.custom_tools(acc), **P.agent_tool(acc)}
        steps = list(T.growing(spec, texts, extra)) if out else []
        known = set(steps[0] if steps else ())
        out.none_first = bool(out) and not any(n in known for n in out)
        if out:
            for i in range(1, len(steps)):
                new = [n for n in steps[i] if n not in known]
                known.update(new)
                if new := [n for n in new if n in out]:
                    out.late[i] = new
    return out


@functools.lru_cache(maxsize=32)
def _late_ok(template, mtime):
    t = (ROOT / template).read_text()
    return "late_tools" in t, "late_tools_only" in t


def _places_tools(model, only=False):
    """Does the template leave later tools out of its list? only: also when that leaves no tools in the list at all."""
    t = _models().get(model, {}).get("chat_template")
    return bool(t) and (ROOT / t).exists() and _late_ok(t, (ROOT / t).stat().st_mtime)[only]


def _tool_body(body, names, extra):
    """Request body with the tool definitions."""
    b = {**body, "stream": True, "cache_prompt": True, "timings_per_token": True}
    if not names:
        return b
    b["tools"] = [T.schema(n, extra) for n in names]
    return b


def _with_note(msgs):
    """The rules for using tools, in the system prompt."""
    msgs = list(msgs)
    if msgs and msgs[0].get("role") == "system" and isinstance(msgs[0].get("content"), str):
        msgs[0] = {**msgs[0], "content": msgs[0]["content"].rstrip() + "\n\n" + T.NOTE}
    else:
        msgs.insert(0, {"role": "system", "content": T.NOTE})
    return msgs


def _guard(acc, own=None):
    """The rules for this request: the admin's, plus those of the request or profile. None if there are none."""
    s = A.settings()
    return Gd.combine(s["guard"] if not _admin(acc) or s["guard_admins"] else None, *(own if isinstance(own, list) else [own]))


def _blocked(acc, path, why, where):
    _finish(_begin(path, False, None, acc["name"]), 400, error=f"filter: {where}: {why}")
    return {"error": {"message": f"blocked by a filter ({where}): {why}", "type": "content_filter", "code": 400}}


async def _agent(acc, path, body, names, want, keep, client_id=None, priority=1, chain=None):
    """Yields chat.completion.chunk dicts. Text streams as usual. After each round of tool calls there is one extra
    chunk with empty "choices" and "tool_messages" (the messages to keep in the history) and "tool_runs" (for display);
    whatever text came before it belongs to those messages, not to the answer. Failures yield {"error": ...}."""
    chain = chain or P.Chain(acc)             # agents calling agents: shared depth and budget
    extra = {**P.custom_tools(acc), **P.agent_tool(acc, chain)}
    late, only = getattr(names, "late", {}), getattr(names, "none_first", False)
    names = [n for n in names if n != "ask_agent" or n in extra]
    late = {i: [n for n in l if n in names] for i, l in late.items()}
    body = dict(body)
    if Hist.pop(body):
        acc = {**acc, "nostore": True}
    approval = body.pop("tool_approval", None)
    asked = _typed(body["messages"][-1]) if body["messages"][-1].get("role") == "user" else None
    g, out = _guard(acc, body.pop("guard", None)), None
    try:                                      # files: before the filters, so these see the text of documents
        body["messages"], want = await Media.prepare(acc, body["messages"], want, client_id, priority)
        if Media.has_images(body["messages"]) and (g and (g["input"] or g["words_input"]) or any(c.get("input", True) for c in A.settings()["checks"])):
            raise Media.CannotDo("a filter for questions is active here, and it cannot read pictures; so pictures cannot be used")
    except ValueError as e:
        yield {"error": json.loads(Media._bad(e).body)["error"]}
        return
    if g:
        try:
            body["messages"] = await asyncio.to_thread(Gd.clean_messages, g, body["messages"])
        except Gd.Blocked as e:
            yield _blocked(acc, path, str(e), "question")
            return
        out = Gd.Filter(g["output"], g["words_output"]) or None
        redact = Gd.Filter({t: "redact" for t in g["input"]})
        private = Gd.Filter({t: "block" for t in {**g["input"], **g["output"]}})
    checks, pending = A.settings()["checks"], None
    if checks and (last := body["messages"][-1]).get("role") == "user" and isinstance(last.get("content"), str):
        try:
            new = await Chk.run(checks, last["content"], last["content"], "input")
            body["messages"] = body["messages"][:-1] + [{**last, "content": new}]
        except Gd.Blocked as e:
            yield _blocked(acc, path, str(e), "question")
            return
    body = _tool_body(body, names, extra)
    plain, last, had = body["messages"], body["messages"][-1], {}       # had: results of this request by call
    must = T.must_calculate(asked, names) if names and asked and isinstance(last.get("content"), str) else None
    me = {"client_id": client_id[:64] if client_id else None, "account": acc["name"], "cancelled": False}
    agents[id(me)] = me
    top = not chain.path                      # else an agent that was asked by this one: the first one passes its questions on
    if top:
        chain.ask = Ap.Asker(acc, approval, me)
    total = {"prompt_n": 0, "predicted_n": 0, "prompt_ms": 0.0, "predicted_ms": 0.0}
    cached = None
    try:
        yield {"object": "chat.completion.chunk", "choices": [], "tools_loaded": names}
        for step in range(MAX_TOOL_STEPS + 1):
            rid = _begin(path, True, keep, acc["name"], priority, body["messages"], bool(acc.get("nostore")))
            inflight[rid]["loop"] = me
            if client_id:
                inflight[rid]["client_id"] = client_id[:64]
            model, err = await _acquire(rid, want)
            if err:
                yield json.loads(err.body)
                return
            want = model
            if step == 0:
                _think_off(model, body)
                placing = any(late.values()) and _places_tools(model, only)
                if names and not (placing and only):
                    plain = _with_note(plain)
                if placing:     # later tools are described where they came up, so the cached start stays valid
                    plain = T.place(plain, late, extra, note=only)
                    body["chat_template_kwargs"] = {**(body.get("chat_template_kwargs") or {}), "late_tools": [n for l in late.values() for n in l]}
                body["messages"] = plain[:-1] + [{**plain[-1], "content": plain[-1]["content"] + T.MUST.format(must)}] if must else plain      # the hint: first step only
            text, think, calls, finish, timings, usage, ttft = "", "", {}, None, None, None, None
            live = {"content": Gd.Stream(out), "reasoning_content": Gd.Stream(out)} if out else None
            ans = Chk.Answer(checks) if any(c.get("output", True) for c in checks) else None
            status, error, resp = 200, None, None
            try:
                resp = await client.send(client.build_request("POST", _rurl(rid) + "/v1/chat/completions", json=body,
                                                              headers={"Authorization": f"Bearer {BKEY}"}), stream=True)
                inflight[rid]["resp"] = resp
                if resp.status_code != 200:
                    data = await resp.aread()
                    status, error = resp.status_code, data[:200].decode("utf8", "replace")
                    try:
                        yield {"error": json.loads(data)["error"]}
                    except Exception:
                        yield {"error": {"message": error, "type": "backend", "code": status}}
                    return
                async for line in resp.aiter_lines():
                    if me["cancelled"]:
                        break
                    if not line.startswith("data: {"):
                        continue
                    j = json.loads(line[6:])
                    if j.get("error"):
                        status, error = 502, str(j["error"])[:200]
                        yield j
                        return
                    timings, usage = j.get("timings") or timings, j.get("usage") or usage
                    for ch in j.get("choices") or []:
                        d = ch.get("delta") or {}
                        finish = ch.get("finish_reason") or finish
                        ch["finish_reason"] = None
                        if live:
                            for k, st in live.items():
                                if d.get(k):
                                    d[k] = st.feed(d[k])
                        if ans:
                            d.pop("reasoning_content", None)               # unchecked thinking is not shown
                            if d.get("content"):
                                d["content"] = await ans.feed(d["content"])
                        text += d.get("content") or ""
                        _said(rid, d.get("content"))
                        think += d.get("reasoning_content") or ""
                        for c in d.pop("tool_calls", None) or []:
                            x = calls.setdefault(c.get("index", 0), {"id": "", "name": "", "arguments": ""})
                            x["id"] = c.get("id") or x["id"]
                            f = c.get("function") or {}
                            x["name"] += f.get("name") or ""
                            x["arguments"] += f.get("arguments") or ""
                        if ttft is None and (text or think or calls):
                            ttft = time.time() - inflight[rid]["start"]
                        if d.get("content") or d.get("reasoning_content"):
                            yield j
                    if j.get("prompt_progress") and not (text or think or calls):      # only sent if the client set return_progress
                        yield {"object": "chat.completion.chunk", "choices": [], "prompt_progress": j["prompt_progress"]}
                if live or ans:                # what was held back
                    d = {k: t for k, st in (live or {}).items() if (t := st.end())}
                    if ans:
                        d = {k: t for k, t in (("content", await ans.feed(d.get("content", ""), True)),) if t}
                    text, think = text + d.get("content", ""), think + d.get("reasoning_content", "")
                    _said(rid, d.get("content"))
                    for c in calls.values() if not names else ():
                        c["arguments"] = out(c["arguments"]) if out else c["arguments"]
                    if d:
                        yield {"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": d, "finish_reason": None}]}
            except Gd.Blocked as e:            # closing the stream below also stops the model
                finish, calls, error = "content_filter", {}, f"filter: answer: {e}"
            except (httpx.HTTPError, httpx.StreamError) as e:
                status, error = _stopped(me)[:2] if me["cancelled"] else (503, repr(e))
                if not me["cancelled"]:
                    yield {"error": {"message": f"backend unavailable: {e!r}", "type": "backend", "code": 503}}
                    return
            except BaseException:
                status, error = 499, "client disconnected"
                raise
            finally:
                if resp is not None:
                    await resp.aclose()
                _finish(rid, status, timings, usage, ttft, error)
            for k in total:
                total[k] += (timings or {}).get(k) or 0
            chain.spend((timings or {}).get("prompt_n", 0) + (timings or {}).get("predicted_n", 0))
            cached = (timings or {}).get("cache_n") if cached is None else cached
            if me["cancelled"]:
                finish = _stopped(me)[2]
            elif calls and not names:          # the caller's own tools: hand the calls over
                yield {"object": "chat.completion.chunk", "choices": [{"index": 0, "finish_reason": None, "delta": {"tool_calls": [
                    {"index": i, "id": calls[k]["id"], "type": "function", "function": {"name": calls[k]["name"], "arguments": calls[k]["arguments"]}}
                    for i, k in enumerate(sorted(calls))]}}]}
            elif calls and finish != "length" and step < MAX_TOOL_STEPS:
                calls = [calls[k] for k in sorted(calls)]
                t0 = time.time()
                async def one(c):
                    if (c["name"], c["arguments"]) in had:
                        return {"result_again": had[c["name"], c["arguments"]], "note": "You already have this result. Answer the question now."}
                    if c["name"] not in names:
                        return {"error": f"no tool {c['name']!r}"}
                    if g and ((T.TOOLS.get(c["name"]) or extra.get(c["name"]) or {}).get("host")) and (bad := private.found(c["arguments"])):
                        return {"error": f"not sent: a filter keeps {', '.join(bad)} on this machine"}
                    if not await chain.ask.allowed(acc, c["name"], c["arguments"], T.TOOLS.get(c["name"]) or extra.get(c["name"]) or {}):
                        return dict(Ap.NO)
                    if c["name"] == "ask_agent":
                        return await P.ask_agent(acc, c["arguments"], chain, client_id, priority)
                    return await T.run(c["name"], c["arguments"], extra, acc)
                yield {"object": "chat.completion.chunk", "choices": [], "tools_running": [c["name"] for c in calls]}
                work = asyncio.ensure_future(asyncio.gather(*(one(c) for c in calls)))
                if top:
                    async with contextlib.aclosing(chain.ask.during(work)) as evs:
                        async for ev in evs:
                            yield ev
                results = await work
                if acc.get("agent"):
                    for c, r in zip(calls, results):
                        if not (isinstance(r, dict) and r.get("not_allowed")):
                            Ag.called(acc, c["name"], r)
                had.update({(c["name"], c["arguments"]): r for c, r in zip(calls, results) if not (isinstance(r, dict) and "result_again" in r)})
                msg = {"role": "assistant", "content": text, "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]}
                if think:
                    msg["reasoning_content"] = think
                new = [msg] + [{"role": "tool", "tool_call_id": c["id"], "content": redact(T.render(r)) if g else T.render(r)} for c, r in zip(calls, results)]
                plain = body["messages"] = plain + new
                yield {"object": "chat.completion.chunk", "choices": [], "tool_messages": new, "tool_runs": [
                    {"name": c["name"], "arguments": c["arguments"], "result": r, "source": (T.TOOLS.get(c["name"]) or extra.get(c["name"]) or {}).get("host")}
                    for c, r in zip(calls, results)], "tool_seconds": round(time.time() - t0, 2)}
                if not me["cancelled"]:
                    continue
                finish = _stopped(me)[2]
            elif calls and finish != "length":
                finish = "tool_limit"
            tm = {**total, "cache_n": cached}
            for k in ("prompt", "predicted"):
                tm[f"{k}_per_second"] = total[f"{k}_n"] / total[f"{k}_ms"] * 1000 if total[f"{k}_ms"] else None
            yield {"object": "chat.completion.chunk", "model": model, "timings": tm,
                   "choices": [{"index": 0, "delta": {}, "finish_reason": finish or "stop"}]}
            return
    finally:
        agents.pop(id(me), None)


async def _agent_collect(gen):
    """Run the loop to the end. Returns (result dict, None) or (None, error dict)."""
    r = {"content": "", "reasoning": "", "tool_messages": [], "tool_runs": [], "tools_loaded": []}
    async with contextlib.aclosing(gen) as g:
        async for ev in g:
            if ev.get("error"):
                return None, ev["error"]
            r["tools_loaded"] = ev.get("tools_loaded", r["tools_loaded"])
            if "tool_messages" in ev:
                r["tool_messages"] += ev["tool_messages"]
                r["tool_runs"] += ev["tool_runs"]
                r["content"] = r["reasoning"] = ""
            for ch in ev["choices"]:
                r["content"] += ch["delta"].get("content") or ""
                r["reasoning"] += ch["delta"].get("reasoning_content") or ""
                if ch["delta"].get("tool_calls"):
                    r["calls"] = [{k: v for k, v in c.items() if k != "index"} for c in ch["delta"]["tool_calls"]]
                if ch.get("finish_reason"):
                    r.update(finish_reason=ch["finish_reason"], timings=ev["timings"], model=ev["model"])
    return r, None


def _err_dict(e):
    code = e.get("code") if isinstance(e.get("code"), int) and 400 <= e["code"] <= 599 else 502
    return JSONResponse({"error": e}, status_code=code)


async def _agent_response(request, acc, path, j, spec, want, keep, stream, prio=1):
    """/v1/chat/completions with "use_tools"."""
    msgs = j.get("messages")
    if spec and (j.get("tools") or j.get("response_format") or j.get("json_schema") or j.get("grammar")):
        return _err(400, '"use_tools" cannot be combined with "tools" or a JSON schema', "bad_request")
    if not isinstance(msgs, list) or not msgs or not all(isinstance(m, dict) for m in msgs):
        return _err(400, '"messages" is required', "bad_request")
    try:
        names = _tool_names(spec, msgs, acc)
    except ValueError as e:
        return _err(400, str(e), "bad_request")
    try:
        j["tool_approval"] = Ap.check(j.get("tool_approval")) if stream else None      # only a stream can ask something
    except ValueError as e:
        return _err(400, str(e), "bad_request")
    gen = _agent(acc, path, j, names, want, keep, request.headers.get("x-client-id"), prio)
    if stream:
        async def sse():
            async with contextlib.aclosing(gen) as g:
                async for ev in g:
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    r, e = await _agent_collect(gen)
    if e:
        return _err_dict(e)
    return JSONResponse(_completion(r))


def _completion(r):
    """An OpenAI chat.completion from the result of _agent_collect."""
    tm, m = r["timings"], {"role": "assistant", "content": r["content"]}
    if r["reasoning"]:
        m["reasoning_content"] = r["reasoning"]
    if r.get("calls"):
        m["tool_calls"] = r["calls"]
    n_in = (tm["cache_n"] or 0) + tm["prompt_n"]
    return {"object": "chat.completion", "model": r["model"], "created": int(time.time()), "timings": tm,
                         "choices": [{"index": 0, "message": m, "finish_reason": r["finish_reason"]}],
                         "usage": {"prompt_tokens": n_in, "completion_tokens": tm["predicted_n"], "total_tokens": n_in + tm["predicted_n"]},
                         "tools_loaded": r["tools_loaded"], "tool_runs": r["tool_runs"], "tool_messages": r["tool_messages"]}


async def tools_list(request):
    """GET /v1/tools: all tools and sets. ?q=text: the tools "auto" would add for that text, best first."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    q = request.query_params.get("q")
    acc = request.state.acc
    extra, p = {**P.custom_tools(acc), **P.agent_tool(acc)}, Pol.of(acc)
    cat = {n: t for n, t in {**T.TOOLS, **extra}.items() if Pol.may_use(p, n)}
    names = [n for n in T.pick(q, extra) if n in cat] if q else list(cat)
    return JSONResponse({"sets": {s: [n for n, t in cat.items() if t["set"] == s] for s in sorted({t["set"] for t in cat.values()})},
                         "always": [], "tools": [
        {"name": n, "set": cat[n]["set"], "custom": n in extra, "only_by_name": bool(cat[n].get("manual")), "sends_arguments_to": cat[n]["host"],
         **{k: v for k, v in T.schema(n, extra)["function"].items() if k != "name"}}
        for n in names]})


async def tool_call(request):
    """POST /v1/tools/{name} with the arguments as body: run a tool directly, without the model."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    name = request.path_params["name"]
    extra = P.custom_tools(request.state.acc)
    if not Pol.may_use(Pol.of(request.state.acc), name):
        return _err(403, f"{name} is not allowed for this account", "forbidden")
    if name not in T.TOOLS and name not in extra:
        return _err(404, f"no tool {name!r}; see GET /v1/tools", "not_found")
    r = await T.run(name, await _json(request), extra, request.state.acc)
    return JSONResponse(r, status_code=400 if isinstance(r, dict) and set(r) == {"error"} else 200)


PASS_ON = re.compile(r"/v1(/[A-Za-z0-9_-]+)+")
MAX_MESSAGES = 5000


async def proxy(request):
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    path = "/v1/" + request.path_params["path"]
    if not PASS_ON.fullmatch(path):           # what goes on to the model server stays below /v1/ there
        return _err(404, "no such address", "not_found")
    body = await request.body()
    headers = {"Authorization": f"Bearer {BKEY}", "Content-Type": request.headers.get("content-type", "application/json")}
    if request.method == "GET":
        prim = _primary()
        if not prim or not backends.get(prim, {}).get("up"):
            return _err(503, "no model is loaded; POST a request or /admin/load first", "model_off")
        try:
            r = await client.get(_url(prim) + path, headers=headers, timeout=10)
        except httpx.HTTPError as e:
            return _err(503, f"backend unavailable: {e!r}", "backend")
        return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type"))

    acc = request.state.acc
    stream, keep, j, use_tools, prio = False, None, None, None, _priority(request)
    if path.startswith("/v1/audio/"):
        return _err(404, "only /v1/audio/transcriptions and /v1/audio/speech", "not_found")
    try:
        j = json.loads(body)
        if not isinstance(j, dict):
            raise ValueError
        if path != "/v1/chat/completions":        # these go on as they are: a file in there would pass unchecked, and an address would be opened
            Media.refuse_parts(j)
        if isinstance(j.get("messages"), list) and len(j["messages"]) > MAX_MESSAGES:
            raise ValueError(f"at most {MAX_MESSAGES} messages in one request")
    except ValueError as ex:
        return _err(400, str(ex) if isinstance(j, dict) and str(ex) else "the body must be a JSON object", "bad_request")
    body = json.dumps(j).encode()
    try:
        stream = bool(j.get("stream"))
        if "priority" in j:
            prio = _priority(request, j)
            body = json.dumps(j).encode()
        if path == "/v1/chat/completions" and "agent" not in j and not acc.get("only_agent"):
            for k in ("memory", "memory_until"):
                j.pop(k, None)
        if path == "/v1/chat/completions" and ("agent" in j or acc.get("only_agent")):
            try:
                acc = Ag.enter(acc, j)
            except ValueError as ex:
                return _err(400, str(ex), "bad_request")
            body = json.dumps(j).encode()
        if path == "/v1/chat/completions" and ("profile" in j or "think" in j or "guard" in j or "project" in j or "files" in j):
            try:
                P.expand(acc, j)
            except ValueError as ex:
                return _err(400, str(ex), "bad_request")
            body = json.dumps(j).encode()
        if not j.get("use_tools") and "tool_approval" in j:
            j.pop("tool_approval")
            body = json.dumps(j).encode()
        if "use_tools" in j:                  # gateway extension: "auto", "all" or a list of tools/sets
            use_tools = j.pop("use_tools")
            body = json.dumps(j).encode()
        if "keep_alive" in j:                 # gateway extension (minutes); llama-server never sees it
            keep = _keep_cap(acc, float(j.pop("keep_alive")))
            body = json.dumps(j).encode()
    except Exception:
        pass
    if acc.get("only_agent") and not acc.get("agent"):
        return _err(400, "the body must be a chat request", "bad_request")
    agentic = path == "/v1/chat/completions" and bool(use_tools or _guard(acc, j.get("guard")) or A.settings()["checks"])
    private = False
    if not agentic:                           # else _agent takes it out
        private = Hist.pop(j)
        body = json.dumps(j).encode()
    # unknown names (e.g. "gpt-4o") mean: the loaded or default model (for non-admins: an allowed one)
    want, e = _pick(acc, j.get("model") if isinstance(j, dict) else None)
    if e:
        return e
    guarded = _guard(acc, j.get("guard") if isinstance(j, dict) else None)
    if path == "/v1/chat/completions" and Media.has_parts(j.get("messages")) and ("fit" in j or not (use_tools or guarded or A.settings()["checks"])):     # else _agent does it
        try:
            j["messages"], want = await Media.prepare(acc, j["messages"], want, request.headers.get("x-client-id"), prio)
        except ValueError as ex:
            return Media._bad(ex)
        body = json.dumps(j).encode()
    if path == "/v1/chat/completions" and isinstance(j, dict) and "fit" in j:
        try:
            await Cmp.fit(acc, j, want)
        except (ValueError, TypeError) as ex:
            return _err(400, str(ex), "bad_request")
        body = json.dumps(j).encode()
    if (guarded or A.settings()["checks"]) and path != "/v1/chat/completions":    # no way around the filters
        return _err(403, "filters are active for this account; only /v1/chat/completions, tasks, chats and jobs can be used", "content_filter")
    if (use_tools or guarded or A.settings()["checks"]) and path == "/v1/chat/completions":
        return await _agent_response(request, acc, path, j, use_tools, want, keep, stream, prio)
    rid = _begin(path, stream, keep, acc["name"], prio, body.decode("utf8", "replace"), private)
    cid = request.headers.get("x-client-id")          # lets POST /admin/cancel stop this request (see cancel())
    if cid:
        inflight[rid]["client_id"] = cid[:64]
    model, err = await _acquire(rid, want)
    if err:
        return err
    if inflight.get(rid, {}).get("cancelled"):
        _finish(rid, 499, error="cancelled before start")
        return _err(499, "cancelled", "cancelled")
    try:
        j = json.loads(body)
        if isinstance(j, dict) and _think_off(model, j):
            body = json.dumps(j).encode()
    except Exception:
        pass
    try:
        req = client.build_request("POST", _rurl(rid) + path, content=body, headers=headers)
        resp = await client.send(req, stream=True)
        if rid in inflight:
            inflight[rid]["resp"] = resp
            if inflight[rid].get("cancelled"):
                await resp.aclose()
    except (httpx.HTTPError, TypeError) as e:
        _finish(rid, 503, error=repr(e))
        return _err(503, f"backend unavailable: {e!r}", "backend")
    except BaseException:
        _finish(rid, 499, error="client disconnected")
        raise

    if not stream or resp.status_code != 200:
        try:
            data = await resp.aread()
        except httpx.HTTPError as e:
            _finish(rid, 502, error=repr(e))
            return _err(502, repr(e), "backend")
        except httpx.StreamError:                     # closed by cancel()
            why = _stopped(inflight.get(rid))
            _finish(rid, why[0], error=why[1])
            return _err(*why)
        except BaseException:
            _finish(rid, 499, error="client disconnected")
            raise
        finally:
            await resp.aclose()
        timings = usage = None
        try:
            j = json.loads(data)
            timings, usage = j.get("timings"), j.get("usage")
            for c in j.get("choices") or []:
                _said(rid, (c.get("message") or {}).get("content") or c.get("text"))
        except Exception:
            pass
        _finish(rid, resp.status_code, timings, usage, error=None if resp.status_code == 200 else data[:200].decode("utf8", "replace"))
        return Response(data, status_code=resp.status_code, media_type=resp.headers.get("content-type"))

    async def gen():
        ttft = None
        timings = usage = None
        status, err, said = 200, None, 0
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
                    for c in j.get("choices") or []:
                        _said(rid, (c.get("delta") or {}).get("content") or c.get("text"))
                    said += bool(j.get("choices"))
                    if ttft is None and j.get("choices"):
                        d = j["choices"][0].get("delta", {})
                        if d.get("content") or d.get("reasoning_content") or d.get("tool_calls"):
                            ttft = time.time() - inflight[rid]["start"]
                    timings = j.get("timings") or timings
                    usage = j.get("usage") or usage
        except (httpx.HTTPError, httpx.StreamError, asyncio.CancelledError) as e:      # also when cancel() closed it
            status, err, kind = _stopped(inflight.get(rid))
            if not (inflight.get(rid) or {}).get("cancelled"):
                err = f"stream aborted: {type(e).__name__}"
                raise
            if kind == "time_limit" and not isinstance(e, asyncio.CancelledError):
                yield b"data: " + json.dumps({"error": {"message": err, "type": kind, "code": status}}).encode() + b"\n\n"
        finally:
            await resp.aclose()   # closing the upstream stream frees the llama-server slot
            if not timings and not usage and said:       # cut short: the numbers come with the last piece, so count about what was read and written
                usage = {"prompt_tokens": len(body) // 4, "completion_tokens": said}
            _finish(rid, status, timings, usage, ttft, err)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def cancel_matching(match):
    """Stop all running requests whose record matches; returns how many. Closing the upstream stream makes
    llama-server free the slot."""
    hit = set()
    for a in list(agents.values()):                  # tool loops and jobs: also stop between two model turns
        if match(a) and not a["cancelled"]:
            a["cancelled"] = True
            hit.add(a["client_id"] or id(a))
    for rid, info in list(inflight.items()):
        if match(info) and not info.get("cancelled"):
            info["cancelled"] = True
            hit.add(info.get("client_id") or rid)
            if info.get("wait") is not None and not info["wait"].done():
                info["wait"].cancel()
            if info.get("work") is not None:             # a task: not streamed, so there is no "resp"
                info["work"].cancel()
            if info.get("resp") is not None:
                with contextlib.suppress(Exception):
                    await info["resp"].aclose()
    return len(hit)


def _stopped(info):
    """(status, message, type) for a request that was stopped: by its owner, or because it computed too long."""
    if (info or {}).get("overtime"):
        return 504, f"stopped: one answer may compute for at most {_cfg_float('ANSWER_MAX_MIN', 60):g} minutes (Settings, Machine)", "time_limit"
    return 499, "cancelled", "cancelled"


async def overtime(dt):
    """Stop answers that computed longer than ANSWER_MAX_MIN. Waiting, loading and time in which the models are paused do not count; the steps
    of one tool loop count together."""
    limit = _cfg_float("ANSWER_MAX_MIN", 60) * 60
    for info in list(inflight.values()):
        if not info.get("active") or info.get("cancelled"):
            continue
        c = info.get("loop") or info
        c["ran"] = c.get("ran", 0) + dt
        if 0 < limit < c["ran"]:
            info["overtime"] = c["overtime"] = True
            await cancel_matching(lambda i: i is info or i is c)


def disk_full():
    """An error response when the disk is nearly full: then nothing large is stored any more, so that accounts and chats can still be saved."""
    keep = _cfg_float("DISK_FREE_GB", 2)
    if keep and shutil.disk_usage(ROOT).free < keep * 2**30:
        return _err(507, f"the disk of the server is nearly full (less than {keep:g} GB free); ask the admin", "disk_full")


async def cancel(request):
    """POST /v1/cancel {"client_id": "..."}: stop the requests sent with that X-Client-Id header; {"all": true}: all
    running requests of this account. Needed because a disconnect does not always reach the gateway (VS Code port
    forwarding keeps the connection open). Admins can stop a client_id of any account."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    acc, j = request.state.acc, await _json(request)
    j = j if isinstance(j, dict) else {}
    cid = j.get("client_id")
    if j.get("all") is True:
        return JSONResponse({"cancelled": await cancel_matching(lambda i: i.get("account") == acc["name"])})
    if not cid:
        return _err(400, '"client_id" or "all": true is required', "bad_request")
    cid = str(cid)[:64]
    return JSONResponse({"cancelled": await cancel_matching(
        lambda i: i.get("client_id") == cid and (_admin(acc) or i.get("account") == acc["name"]))})


# ---------- admin ----------
async def _json(request):
    try:
        b = await request.body()
        return json.loads(b) if b.strip() else {}
    except Exception:
        return None


def _sees_load(acc):
    return _admin(acc) or A.settings()["show_load"]


def _state_for(acc):
    s = _state()
    if not _sees_load(acc):                       # the admin keeps from others how busy it is
        s.update(dict.fromkeys(("turn", "inflight", "rss_backend_gb", "rss_gateway_gb", "mem_cap_gb")))
        s["loaded"] = [{**m, "inflight": None, "rss_gb": None} for m in s["loaded"]]
    return s


async def admin_state(request):
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    return JSONResponse(_state_for(request.state.acc))


async def admin_models(request):
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    loaded = _loaded()
    acc = request.state.acc
    allowed = set(_allowed(acc))
    default = _config().get("MODEL") if _admin(acc) else next((m for m in _allowed(acc) if m != FAKE), None)
    return JSONResponse({"loaded": sorted(loaded), "default": default, "cards": [{"id": c["id"], "name": c["name"], "gb": round(c["total"] / 2**30), "free_gb": round(c["free"] / 2**30, 1)} for c in R.card_state] if _admin(acc) else [], "account": acc,
                         "models": [{"name": k, "params": v.get("params"), "size_gb": v.get("size_gb"),
                                     "can": sorted(Media.can(k) if (ROOT / "models" / v["file"]).exists() else v.get("can") or ()), "companion": bool(v.get("mmproj")) and not C.mmproj_path(k).exists(),
                                     "chat": v.get("chat", True), "reasoning": v.get("reasoning", "toggle"),
                                     "max_tokens": v.get("max_tokens"), "notes": v.get("notes"), "licence": v.get("licence"), "repo": v.get("repo"),
                                     "own": {x: v.get(x) for x in C.MODEL_FIELDS}, "ctx_per_slot": v.get("ctx_per_slot") or int(_cfg_float("CTX_PER_SLOT", 8192)),
                                     "device": _device(k), "added": bool(v.get("added")), "download": H.view(k) if _admin(acc) else None,
                                     "allowed": k in A.settings()["allowed_models"],
                                     "on_disk": (ROOT / "models" / v["file"]).exists(), "loaded": k in loaded}
                                    for k, v in _all_models().items() if _admin(acc) or k in allowed]})


async def admin_load(request):
    """Load a model now ({"model": name}; default model without a body). Other models stay loaded if they fit."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    j = await _json(request)
    if j is None:
        return _err(400, 'body must be JSON, e.g. {"model": "qwen3.5-2b"} or empty', "bad_request")
    acc = request.state.acc
    if _admin(acc):
        name = j.get("model") or _config().get("MODEL")
        if name not in _models():
            return _err(400, f"model {name!r} is not on disk; on disk: {', '.join(_models())}", "bad_request")
    else:
        name, e = _pick(acc, j.get("model"))
        if e := e or Ag_.closed_for(acc["name"]):
            return e
    try:
        await ensure_loaded(name)
    except Busy as e:
        return _err(409, str(e), "model_busy")
    except StartFailed as e:
        return _err(503, str(e), "model_start_failed")
    last_used[name] = time.time()
    return JSONResponse(_state_for(request.state.acc))


async def admin_unload(request):
    """Unload now, always: kills the server even with requests in flight or a load in progress (those requests
    end with an error). {"model": name} unloads only that model (default: all). {"force": false}: 409 while
    requests are in flight."""
    if (e := _deny_admin(request)):
        return e
    j = await _json(request) or {}
    model = j.get("model")
    AL.add(request.state.acc["name"], f"unloaded {model or 'all models'}")
    n_cut = len(_active(model=model))
    if j.get("force", True):
        Tk.pause_for(model, "the admin unloaded the model")
    ok, msg = await unload("requested", force=bool(j.get("force", True)), model=model)
    if not ok and "in flight" in msg:
        return _err(409, msg + "; retry later or omit force", "model_busy")
    return JSONResponse({**_state(), "result": msg, "requests_cut": n_cut if ok else 0})


async def admin_keepalive(request):
    """{"minutes": N, "model": name}: N > 0 keep the model loaded for N minutes; -1 until changed; 0 back to the
    idle rule. Without "model": the most recently used loaded model, else the default. A keep-alive on a model
    that is not loaded yet applies once it loads."""
    if (e := _deny_admin(request)):
        return e
    j = await _json(request)
    try:
        minutes = float(j["minutes"])
    except Exception:
        return _err(400, 'body must be {"minutes": N} (N > 0, -1 = until changed, 0 = normal idle rule), '
                         'optionally with "model"', "bad_request")
    name = j.get("model") or _primary() or _config().get("MODEL")
    if name not in _models():
        return _err(400, f"model {name!r} is not on disk", "bad_request")
    _keep_alive(name, minutes)
    AL.add(request.state.acc["name"], f"keeps {name} loaded " + ("until changed" if minutes < 0 else f"for {minutes:g} minutes") if minutes else f"lets {name} unload again")
    return JSONResponse(_state())


async def stats(request):
    if (e := _deny_admin(request)):
        return e
    n = int(request.query_params.get("seconds", 120))
    recent = [r for r in requests_log if r["status"] == 200 and r.get("decode_tps")]
    last = recent[-20:]
    avg = lambda k: round(sum(r[k] for r in last if r.get(k)) / max(1, sum(1 for r in last if r.get(k))), 2) if last else None
    now = time.time()
    return JSONResponse({
        "now": now,
        "backend": backend_info, "backends": backends, "state": _state(),
        "llm_cores": _cores(_config().get("CORES", "4-7")), 
        "queue": sched.view(), "inflight": [{"id": k, "age_s": round(now - v["start"], 1), "path": v["path"], "stream": v["stream"],
                      "model": v.get("model") or v.get("want"), "account": v.get("account"), "running": bool(v.get("active"))} for k, v in inflight.items()],
        "queue_depth": len(sched.waiting),
        "samples": list(samples)[-n:],
        "requests": list(requests_log)[-100:][::-1],
        "avg_last20": {"decode_tps": avg("decode_tps"), "prefill_tps": avg("prefill_tps"), "ttft_s": avg("ttft_s")},
        "totals": {"requests": counter, "errors": sum(1 for r in requests_log if r["status"] != 200)},
    })


# ---------- chats: stored conversations per account ----------
# The history is sent back exactly as generated (thinking included), so llama-server reuses its KV cache: a new
# message only costs its own tokens. Rewind / regenerate / fork / "save": false keep the earlier prefix identical.
chat_locks = collections.defaultdict(asyncio.Lock)
CHAT_FIELDS = {"title", "model", "system", "settings"}        # POST also takes "profile": copies its prompt and settings


def _chat_opts(chat, j):
    """Effective settings: request overrides > chat settings > model defaults."""
    o = {**chat.get("settings", {}), **{k: j[k] for k in A.CHAT_SETTINGS if k in j}}
    return o


def _history(chat, msgs):
    out = [{"role": "system", "content": chat["system"]}] if (chat.get("system") or "").strip() else []
    if (chat.get("settings") or {}).get("summary"):
        out = [Cmp.with_summary(out, chat["settings"]["summary"])]
    for m in msgs:
        if (m.get("meta") or {}).get("compacted"):                     # covered by the summary
            continue
        out += (m.get("meta") or {}).get("tool_messages") or []      # tool calls and results before this answer
        d = {"role": m["role"], "content": m["content"]}
        if m["role"] == "assistant" and m.get("reasoning"):
            d["reasoning_content"] = m["reasoning"]
        out.append(d)
    return out


async def _chat_complete(acc, path, chat, messages, opts, client_id=None, continuing=False):
    """One non-streamed completion. Returns (result dict, None) or (None, error response)."""
    want, e = _pick(acc, opts.get("model") or chat.get("model"))
    if e:
        return None, e
    if opts.get("use_tools") or _guard(acc, opts.get("guard")) or A.settings()["checks"]:
        try:
            Gd.check(opts.get("guard") or {})
            names = _tool_names(opts.get("use_tools"), messages, acc)
        except ValueError as ex:
            return None, _err(400, str(ex), "bad_request")
        cfg = _models()[want or _primary() or _config().get("MODEL")]
        t0 = time.time()
        r, ed = await _agent_collect(_agent(acc, path, {
            "messages": messages, "guard": opts.get("guard"), "temperature": float(opts.get("temperature", 0.7)),
            "max_tokens": int(opts.get("max_tokens") or cfg.get("max_tokens") or 1024),
            "chat_template_kwargs": {"enable_thinking": bool(opts.get("think", False))}}, names, want, _keep_cap(acc, opts.get("keep_alive")), client_id))
        if ed:
            return None, _err_dict(ed)
        if r["finish_reason"] == "cancelled":
            return None, _err(499, "cancelled", "cancelled")
        tm = r["timings"]
        return {"content": r["content"], "reasoning": r["reasoning"] or None, "model": r["model"], "finish_reason": r["finish_reason"],
                "tokens": {"cached": tm["cache_n"], "new": tm["prompt_n"], "output": tm["predicted_n"]},
                "seconds": round(time.time() - t0, 2), "tool_runs": r["tool_runs"], "tool_messages": r["tool_messages"],
                "tools_loaded": names}, None
    rid = _begin(path, False, _keep_cap(acc, opts.get("keep_alive")), acc["name"], text=messages)
    if client_id:
        inflight[rid]["client_id"] = client_id[:64]
    model, err = await _acquire(rid, want)
    if err:
        return None, err
    cfg = _models()[model]
    body = {"messages": messages, "cache_prompt": True,
            "max_tokens": int(opts.get("max_tokens") or cfg.get("max_tokens") or 1024),
            "temperature": float(opts.get("temperature", 0.7))}
    if cfg.get("reasoning") == "effort":
        body["chat_template_kwargs"] = {"reasoning_effort": opts.get("reasoning_effort", "low")}
    elif cfg.get("reasoning", "toggle") == "toggle":
        body["chat_template_kwargs"] = {"enable_thinking": bool(opts.get("think", False))}
        _think_off(model, body)
    t0 = time.time()
    try:
        req = client.build_request("POST", _rurl(rid) + "/v1/chat/completions", json=body,
                                   headers={"Authorization": f"Bearer {BKEY}"})
        resp = await client.send(req, stream=True)
        inflight[rid]["resp"] = resp                # lets /admin/cancel stop it
        try:
            data = await resp.aread()
        finally:
            await resp.aclose()
    except (httpx.HTTPError, httpx.StreamError) as ex:
        cancelled = inflight.get(rid, {}).get("cancelled")
        why = _stopped(inflight.get(rid))
        _finish(rid, why[0] if cancelled else 503, error=why[1] if cancelled else repr(ex))
        return None, _err(*why) if cancelled else _err(503, f"backend unavailable: {ex!r}", "backend")
    except BaseException:
        _finish(rid, 499, error="client disconnected")
        raise
    if resp.status_code != 200:
        _finish(rid, resp.status_code, error=data[:200].decode("utf8", "replace"))
        try:
            msg = json.loads(data)["error"]["message"]
        except Exception:
            msg = data[:400].decode("utf8", "replace")
        return None, _err(resp.status_code, msg, "backend")
    j = json.loads(data)
    tm = j.get("timings") or {}
    _said(rid, j["choices"][0]["message"].get("content"))
    _finish(rid, 200, tm, j.get("usage"))
    ch = j["choices"][0]
    return {"content": ch["message"].get("content") or "", "reasoning": ch["message"].get("reasoning_content") or None,
            "model": model, "finish_reason": ch.get("finish_reason"),
            "tokens": {"cached": tm.get("cache_n"), "new": tm.get("prompt_n"), "output": tm.get("predicted_n")},
            "seconds": round(time.time() - t0, 2)}, None


def _reply(res, mid=None, saved=True):
    return {"message_id": mid, "saved": saved, "reply": res["content"].strip(), "reasoning": res["reasoning"],
            "finish_reason": res["finish_reason"], "model": res["model"], "tokens": res["tokens"], "seconds": res["seconds"],
            **{k: res[k] for k in ("tools_loaded", "tool_runs") if k in res}}


def _meta(res):
    return {k: res[k] for k in ("model", "finish_reason", "tokens", "seconds", "tool_runs", "tool_messages") if res.get(k)}


async def chats(request):
    """GET: my chats. POST {"title"?, "model"?, "system"?, "settings"?: {think, max_tokens, temperature, keep_alive}}."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    acc = request.state.acc
    if request.method == "GET":
        return JSONResponse({"chats": A.chat_list(acc["name"])})
    if (e := Hist.closed()):
        return e
    j = await _json(request) or {}
    if j.get("profile"):
        p = P.visible(acc["name"], "profile").get(j.pop("profile"))
        if p is None:
            return _err(404, "no such profile", "not_found")
        j = {**({"model": p["model"]} if p.get("model") else {}), **j,
             "system": "\n\n".join(x for x in (P.profile_system(p), j.get("system") or "") if x),
             "settings": {**{k: p[k] for k in A.CHAT_SETTINGS if k in p}, **(j.get("settings") or {})}}
    if set(j) - CHAT_FIELDS:
        return _err(400, f"unknown field(s) {sorted(set(j) - CHAT_FIELDS)}; allowed: {sorted(CHAT_FIELDS)}", "bad_request")
    if j.get("model"):
        _, e = _pick(acc, j["model"])
        if e:
            return e
    st = j.get("settings") or {}
    if not isinstance(st, dict) or set(st) - A.CHAT_SETTINGS:
        return _err(400, f"settings may hold {sorted(A.CHAT_SETTINGS)}", "bad_request")
    return JSONResponse(A.chat_create(acc["name"], j.get("title"), j.get("model"), j.get("system"), st))


async def chat_item(request):
    """GET: the chat with all messages. PATCH: title/model/system/settings (changing system or model means the
    next message re-reads the whole history). DELETE."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    acc, cid = request.state.acc, request.path_params["cid"]
    if request.method == "GET":
        c = A.chat_get(acc["name"], cid, with_messages=True)
        return JSONResponse(c) if c else _err(404, f"no chat {cid!r}", "not_found")
    if request.method == "DELETE":
        return JSONResponse({"deleted": cid}) if A.chat_delete(acc["name"], cid) else _err(404, f"no chat {cid!r}", "not_found")
    j = await _json(request) or {}
    if set(j) - CHAT_FIELDS:
        return _err(400, f"unknown field(s) {sorted(set(j) - CHAT_FIELDS)}", "bad_request")
    c = A.chat_update(acc["name"], cid, **j)
    return JSONResponse(c) if c else _err(404, f"no chat {cid!r}", "not_found")


async def chat_action(request):
    """POST /v1/chats/{cid}/{action}:
      messages    {"content", "save"?: true, think/max_tokens/temperature/keep_alive/model overrides}
                  save=false: ask against the stored history without storing question or answer (probe the same
                  context with variations; only the new input is read each time).
      regenerate  {overrides}: replace the last answer with a new one to the same question.
      continue    {overrides}: extend the last answer where it stopped (cut off at max_tokens or cancelled).
      rewind      {"n": 1} drop the last n messages, or {"to": message_id} keep up to and including that message.
      compact     {"keep": 2}: sum up all but the newest exchanges; they stay stored but the model no longer gets them.
                  Chat setting "auto_compact": true does it by itself when the context is nearly full.
      fork        {"at": message_id?, "title"?}: new chat with a copy of the messages up to "at" (default: all).
    Send header X-Client-Id to be able to stop a running call with POST /admin/cancel."""
    if not _authorized(request):
        return _err(401, "invalid or missing API key", "auth")
    acc, cid, action = request.state.acc, request.path_params["cid"], request.path_params["action"]
    chat = A.chat_get(acc["name"], cid)
    if chat is None:
        return _err(404, f"no chat {cid!r}", "not_found")
    j = await _json(request)
    if not isinstance(j, dict):
        return _err(400, "body must be a JSON object", "bad_request")
    cli = request.headers.get("x-client-id")
    path = f"/v1/chats/{action}"
    async with chat_locks[cid]:                       # one change at a time per chat
        msgs = A.messages(cid)
        if action == "compact":
            try:
                keep, _ = Cmp._args(j)
            except ValueError as ex:
                return _err(400, str(ex), "bad_request")
            r, e = await Cmp.compact_chat(acc, chat, keep, cli)
            return e or JSONResponse(r)
        if action == "messages":
            if not isinstance(j.get("content"), str) or not j["content"]:
                return _err(400, '"content" (a non-empty string) is required', "bad_request")
            opts = _chat_opts(chat, j)
            if opts.get("auto_compact"):
                want, e = _pick(acc, opts.get("model") or chat.get("model"))
                if e:
                    return e
                if Cmp.nearly_full(chat, msgs, want or _primary() or _config()["MODEL"]):
                    r, e = await Cmp.compact_chat(acc, chat, 1, cli, opts)
                    if e:
                        return e
                    chat, msgs = A.chat_get(acc["name"], cid), A.messages(cid)
            hist = _history(chat, msgs) + [{"role": "user", "content": j["content"]}]
            res, e = await _chat_complete(acc, path, chat, hist, _chat_opts(chat, j), cli)
            if e:
                return e
            if j.get("save", True) is False:
                return JSONResponse(_reply(res, saved=False))
            A.add_message(cid, "user", j["content"])
            mid = A.add_message(cid, "assistant", res["content"], res["reasoning"], _meta(res))
            return JSONResponse(_reply(res, mid))
        if action == "regenerate":
            while msgs and msgs[-1]["role"] == "assistant":
                msgs.pop()
            if not msgs or msgs[-1]["role"] != "user":
                return _err(400, "nothing to regenerate: the chat does not end with a question", "bad_request")
            res, e = await _chat_complete(acc, path, chat, _history(chat, msgs), _chat_opts(chat, j), cli)
            if e:
                return e
            for m in A.messages(cid)[len(msgs):]:
                A.delete_message(m["id"])
            mid = A.add_message(cid, "assistant", res["content"], res["reasoning"], _meta(res))
            return JSONResponse(_reply(res, mid))
        if action == "continue":
            if not msgs or msgs[-1]["role"] != "assistant":
                return _err(400, "nothing to continue: the chat does not end with an answer", "bad_request")
            last = msgs[-1]
            before = (last["meta"] or {}).get("tool_messages") or []
            hist = _history(chat, msgs[:-1]) + before + [{"role": "assistant", "content": last["content"],
                                                  "reasoning_content": last["reasoning"] or ""}]
            res, e = await _chat_complete(acc, path, chat, hist, _chat_opts(chat, j), cli, continuing=True)
            if e:
                return e
            if before or res.get("tool_messages"):
                res["tool_messages"] = before + (res.get("tool_messages") or [])
                res["tool_runs"] = ((last["meta"] or {}).get("tool_runs") or []) + (res.get("tool_runs") or [])
            # non-streamed continuation returns the whole message (old part + new)
            content = res["content"] if res["content"].startswith(last["content"]) else last["content"] + res["content"]
            reasoning = res["reasoning"] or last["reasoning"]
            if reasoning and last["reasoning"] and not reasoning.startswith(last["reasoning"]):
                reasoning = last["reasoning"] + reasoning
            A.update_message(last["id"], content, reasoning, _meta(res))
            return JSONResponse(_reply({**res, "content": content, "reasoning": reasoning}, last["id"]))
        if action == "rewind":
            if "to" in j:
                ids = [m["id"] for m in msgs]
                if j["to"] not in ids:
                    return _err(400, f'"to" must be a message id of this chat', "bad_request")
                drop = msgs[ids.index(j["to"]) + 1:]
            else:
                n = j.get("n", 1)
                if not isinstance(n, int) or n < 1:
                    return _err(400, '"n" must be a positive integer', "bad_request")
                drop = msgs[-n:]
            for m in drop:
                A.delete_message(m["id"])
            return JSONResponse({"removed": [m["id"] for m in drop], "messages_left": len(msgs) - len(drop)})
        if action == "fork":
            upto = msgs
            if j.get("at") is not None:
                ids = [m["id"] for m in msgs]
                if j["at"] not in ids:
                    return _err(400, '"at" must be a message id of this chat', "bad_request")
                upto = msgs[:ids.index(j["at"]) + 1]
            new = A.chat_create(acc["name"], j.get("title") or ((chat.get("title") or "chat") + " (fork)"),
                                chat.get("model"), chat.get("system"), chat.get("settings"))
            for m in upto:
                A.add_message(new["id"], m["role"], m["content"], m["reasoning"], m["meta"])
            return JSONResponse({**new, "n_messages": len(upto)})
    return _err(404, f"unknown action {action!r}: messages, regenerate, continue, rewind, compact, fork", "not_found")


async def healthz(request):
    s = _state()
    return JSONResponse({"gateway": "ok", "state": s["state"], "model": s["model"], "default_model": s["default_model"],
                         "loaded": [m["model"] for m in s["loaded"]]})


class Static(StaticFiles):
    """The files of the page. "no-cache": a browser may keep them, but asks each time whether they are still the same."""
    def file_response(self, *a, **k):
        r = super().file_response(*a, **k)
        r.headers["Cache-Control"] = "no-cache"
        return r


PAGES = {"", "login", "chat", "agents", "tools", "api", "projects", "models", "usage", "status", "settings", "console", "bookings", "data", "messages", "guide", "storage", "calendar"}


async def page(request):
    name = request.path_params.get("name", "")
    if name in ("dashboard", "bookings"):             # names in earlier versions
        return RedirectResponse({"dashboard": "/status", "bookings": "/calendar"}[name])
    if name not in PAGES:
        return Response("not found", status_code=404)
    s, text = A.settings(), (ROOT / "web" / f"{name or 'home'}.html").read_text()
    # each version of a file has its own address, so a browser never mixes old and new ones after an update
    text = re.sub(r'"/static/([\w.-]+\.(?:js|css))"', lambda m: f'"/static/{m[1]}?v={(ROOT / "web" / m[1]).stat().st_mtime_ns // 10**6:x}"', text)
    text = text.replace("{{site}}", html.escape(s["site_name"] or "local-research-llm-server")).replace("{{about}}", html.escape(s["site_text"]))
    return Response(text, media_type="text/html", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
        # only our own script files run, nothing is loaded from or sent to other sites, and no site can frame the page
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src blob:; "
                                   "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})


def tables():
    """Everything the program stores, made if it is not there yet."""
    A.db()
    for m in (W, Ag, Web, Media, AL, Talks, B, Tk, Ag_):
        m.init()
    if A.db_url():
        A.db().secure()


async def no_database(request, e):
    return _err(503, "the database cannot be reached just now; try again in a moment", "database")


@contextlib.asynccontextmanager
async def lifespan(app):
    global client, life_lock
    life_lock = asyncio.Lock()
    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=None, write=30, pool=None),
                               limits=httpx.Limits(max_connections=64), mounts={"all://fake": fake.Transport()})
    now = time.time()
    for name in {_base(i) for i in _loaded()}:   # servers that outlived a gateway restart: idle clock starts now
        last_used.setdefault(name, now)
    for f in TASKS.glob("*.json") if TASKS.exists() else []:     # tasks from before accounts belong to admin
        (TASKS / "admin").mkdir(exist_ok=True)
        f.replace(TASKS / "admin" / f.name)
    tables()
    if A.db_url():
        A.db().only_one()
    A.registration_token()
    A.jobs_recover()
    A.import_old_log(ROOT / "logs" / "requests.jsonl")
    for r in reversed(A.log_list(limit=200)):     # the dashboard's history survives a restart
        requests_log.append({**r, "t_start": r["t"], "completion_tokens": r["output_tokens"]})
    P.wake = asyncio.Event()
    await _refresh_backend()
    tasks = [asyncio.create_task(sampler()), asyncio.create_task(backend_poller()), asyncio.create_task(idle_watcher()),
             asyncio.create_task(P.worker()), asyncio.create_task(Tk.loop()), asyncio.create_task(R.loop())]
    yield
    R.shutdown()
    for t in tasks:
        t.cancel()
    await client.aclose()


import projects as P                     # these need the functions above
import live as Live                      # answers that go on when the page is left
import admin as Adm
import adminlog as AL                    # what admins changed
import storage as Store                  # the database and backups, for admins
import agenda as Ag_                     # the calendar
import history as Hist                    # are chats kept, and for how long
import welcome as Welcome                 # rules at the first use, the tour
import talks as Talks                     # messages between people
import cli as Cli                       # commands that people paste
import approve as Ap                     # asking before the model uses a tool
import auth as Auth
import context as Ctx
import compact as Cmp
import workspaces as W
import agents as Ag                     # the model with instructions, tools, notes and people
import media as Media                     # files and speech
import webchats as Web                   # conversations of the page: shared, archived
import hub as H
import resources as R
import bookings as B
import tasks as Tk                       # the same question for many inputs; batches
import datainfo as Data                  # what is stored and where, for users
import fake

app = Starlette(
    middleware=[Middleware(Welcome.Gate)], exception_handlers={D.Down: no_database},
    routes=[
        Route("/", page), Route("/healthz", healthz), Route("/stats", stats),
        Route("/admin/state", admin_state), Route("/admin/models", admin_models, methods=["GET"]),
        Route("/admin/load", admin_load, methods=["POST"]), Route("/admin/switch", admin_load, methods=["POST"]),
        Route("/admin/unload", admin_unload, methods=["POST"]), Route("/admin/keepalive", admin_keepalive, methods=["POST"]),
        Route("/admin/cancel", cancel, methods=["POST"]),
        Route("/v1/cancel", cancel, methods=["POST"]),
        Route("/v1/tools", tools_list), *P.routes, Route("/v1/tools/{name}", abortable(tool_call), methods=["POST"]), *Adm.routes, *Auth.routes, *Ctx.routes, *Cmp.routes, *W.routes, *Ag.routes, *B.routes,
        Route("/v1/chats", chats, methods=["GET", "POST"]),
        Route("/v1/chats/{cid}", chat_item, methods=["GET", "PATCH", "DELETE"]),
        Route("/v1/chats/{cid}/{action}", abortable(chat_action), methods=["POST"]),
        *Live.routes, *Web.routes, *Data.routes, *Media.routes, *Ap.routes, *Cli.routes, *Talks.routes, *Welcome.routes, *Store.routes, *Ag_.routes, *AL.routes(), Route("/v1/models", list_models),
        *Tk.routes,
        Route("/v1/{path:path}", Live.keepable(abortable(proxy)), methods=["GET", "POST"]),
        Mount("/static", Static(directory=ROOT / "web")),
        Route("/{name}", page),
    ],
    lifespan=lifespan,
)
