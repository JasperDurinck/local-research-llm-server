"""Sharing the machine: pause for other programs, keep memory free, background mode, and copies of a model.

A model and another program on the same cores at equal priority ruin each other. So the model does not share; it freezes (SIGSTOP) while others need its cores, and goes on at the same word afterwards.
Decisions are plain functions (tests/test_resources.py); the loop at the end carries them out.
"""
import asyncio, json, os, signal, time
from pathlib import Path

import app as G
import config as C

HZ = os.sysconf("SC_CLK_TCK")
MEASURED = C.ROOT / "data" / "measured.json"


class Pauser:
    """Pause after `after` s of other work above the limit, go on after `calm` s below it. Named programs count at once."""
    def __init__(self):
        self.paused, self.why, self.since, self.t = False, None, None, None

    def update(self, now, others, named, limit, after, calm):
        busy = bool(named) or limit > 0 and others > limit
        if busy == self.paused:
            self.t = None
            return self.paused
        self.t = now if self.t is None else self.t
        if busy and (named or now - self.t >= after):
            self.paused, self.since, self.t = True, now, None
            self.why = f"{named} is running" if named else "other programs need the processor"
        elif not busy and now - self.t >= calm:
            self.paused, self.why, self.since, self.t = False, None, None, None
        return self.paused


def groups(cores, threads):
    """Core sets for copies: as many full sets of `threads` as fit, at least one."""
    n = max(1, len(cores) // max(1, threads))
    return [cores[i * threads:(i + 1) * threads] for i in range(n)] if n > 1 else [cores]


def free_group(sets, used):
    """The first core set that shares no core with the running copies (used: their core lists), or None."""
    taken = {c for u in used for c in u}
    return next((i for i, s in enumerate(sets) if not taken & set(s)), None)


def overlap_groups(used):
    """{copy: group}: copies that share a core, also through others, are in one group and take turns. After a change of the settings
    a running copy keeps its old cores, so this looks at what each really has."""
    out, left = {}, {k: set(v) for k, v in used.items()}
    while left:
        k, cores = left.popitem()
        names, grown = [k], True
        while grown:
            hit = [n for n, c in left.items() if c & cores]
            grown = bool(hit)
            for n in hit:
                cores |= left.pop(n)
                names.append(n)
        out.update({n: min(cores, default=0) for n in names})
    return out


def to_free(avail, leave, loaded, emergency):
    """Which model server to stop when memory is short: idle copies, idle models (longest unused first), then kept ones; a busy one
    only in an emergency. loaded: [{"id", "busy", "kept", "used", "copy", "started"}]."""
    if leave <= 0 or avail >= leave or not loaded:
        return None
    idle = sorted((m for m in loaded if not m["busy"]), key=lambda m: (m["kept"], not m["copy"], m["used"]))
    if idle:
        return idle[0]["id"]
    return max(loaded, key=lambda m: m["started"])["id"] if emergency else None


def want_copy(waits, n, most, limit, free):
    """Start another copy: someone waited longer than `limit` s, and a core set is free."""
    return n < most and free and bool(waits) and max(waits) > limit


# ---------- measured memory ----------
_m = None


def _measured():
    global _m
    if _m is None:
        try:
            _m = json.loads(MEASURED.read_text())
        except (OSError, ValueError):
            _m = {}
    return _m


def _sig(model):
    m, c = G._all_models().get(model, {}), G._config()
    return f"{m.get('file')}{'+mm' if m.get('mmproj') and C.mmproj_path(model).exists() else ''}:{m.get('parallel') or c.get('PARALLEL')}x{m.get('ctx_per_slot') or c.get('CTX_PER_SLOT')}"


def need_bytes(model, size):
    """Memory to reserve for a load: the largest use seen with these settings plus 0.5 GB, else file size + 2 GB."""
    r = _measured().get(model)
    return r["rss"] + 2**29 if r and r["sig"] == _sig(model) else size + 2 * 2**30


def _measure(inst):
    model, pid = G._base(inst), G._pid(inst)
    rss, old = G._rss(pid) if pid else 0, _measured().get(model)
    if rss and (not old or old["sig"] != _sig(model) or rss > old["rss"] * 1.02):
        _measured()[model] = {"sig": _sig(model), "rss": rss}
        MEASURED.parent.mkdir(exist_ok=True)
        MEASURED.write_text(json.dumps(_measured()))


# ---------- the loop ----------
pauser = Pauser()
_own, _low, _background = {}, None, {}          # pid -> cpu ticks; since when memory is critical; inst -> in background mode


def _ticks(pid):
    try:
        f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return int(f[11]) + int(f[12])
    except (OSError, IndexError, ValueError):
        return None


def _names():
    """Names of the running programs of all users (as far as visible)."""
    out = set()
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                out.add(Path(f"/proc/{d}/comm").read_text().strip())
            except OSError:
                pass
    return out


def others_percent(dt):
    """Load by others on the cores of the models, in percent of those cores."""
    own, now = 0, {}
    for pid in G._loaded().values():
        t = _ticks(pid)
        if t is not None:
            own += t - _own.get(pid, t)
            now[pid] = t
    _own.clear(); _own.update(now)
    cores = C.cores(G._config()["CORES"])
    if not G.samples or dt <= 0:
        return 0.0
    cpu = G.samples[-1]["cpu"]
    return max(0.0, (sum(cpu[i] for i in cores if i < len(cpu)) - own / HZ / dt * 100) / len(cores))


def send(sig):
    for inst, pid in G._loaded().items():
        if G._device(G._base(inst)) == "cpu" and G.life["starting"] != inst and G.life.get("copy") != inst:
            try:
                os.kill(pid, sig)
            except OSError:
                pass


def view():
    return {"why": pauser.why, "since": pauser.since} if pauser.paused else None


def _num(k, d):
    return G._cfg_float(k, d)


async def _set_background(on):
    """Into background mode at once; out of it needs a reload (the system does not allow more priority without root)."""
    for inst, pid in list(G._loaded().items()):
        if G._device(G._base(inst)) != "cpu":
            continue
        now = _background.get(inst)
        if now is None or now[0] != pid:
            p = await asyncio.create_subprocess_exec("chrt", "-p", str(pid), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            now = _background[inst] = (pid, b"SCHED_IDLE" in (await p.communicate())[0])
        if on and not now[1]:
            p = await asyncio.create_subprocess_exec("chrt", "-a", "-i", "-p", "0", str(pid), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            _background[inst] = (pid, await p.wait() == 0)
        elif now[1] and not on and not G._wanted(G._base(inst)) and not G.life_lock.locked():
            async with G.life_lock:
                await G._stop(inst, "background mode ended; it loads normally at the next request")


async def tick(now, dt):
    global _low
    cfg = G._config()
    if not pauser.paused:
        await G.overtime(dt)
    active = G.P.in_hours(cfg.get("POLITE_HOURS", ""), time.localtime().tm_hour)
    await G.B.tick(now)
    # 1. other programs first
    limit = _num("PAUSE_CPU", 0) if active else 0
    want = {n.strip() for n in cfg.get("PAUSE_FOR", "").split(",") if n.strip()} if active else set()
    named = next(iter(sorted(want & _names())), None) if want else None
    was = pauser.paused
    if pauser.update(now, others_percent(dt), named, limit, _num("PAUSE_AFTER_S", 5), _num("RESUME_AFTER_S", 15)):
        send(signal.SIGSTOP)                     # every time: a model that was loading is ready now
    elif was:
        send(signal.SIGCONT)
    await _set_background(active and cfg.get("BACKGROUND") == "1")
    # 2. memory
    leave, avail = _num("LEAVE_FREE_GB", 0) * 2**30, G._meminfo()["MemAvailable"]
    _low = (_low or now) if leave and avail < leave * 0.4 else None
    if not G.life_lock.locked():
        ms = [{"id": i, "busy": bool(G._inst_busy(i)), "kept": G._kept(G._base(i)), "used": G.last_used.get(G._base(i), 0), "copy": "@" in i, "started": _start_time(p)}
              for i, p in G._loaded().items()]
        stop = to_free(avail, leave, ms, _low is not None and now - _low > 10)
        if stop:
            async with G.life_lock:
                await G._stop(stop, "memory was needed by other programs")
            return
    # 3. copies
    if pauser.paused or G.life_lock.locked():
        return
    waits = {}
    for w in G.sched.waiting:
        waits.setdefault(w["model"], []).append(G.sched.clock() - w["since"])
    for model, ws in waits.items():
        have = G._copies(model)
        g = G._free_group(model)
        if have and want_copy(ws, len(have), G._max_copies(model), _num("COPY_WAIT_S", 30), g is not None) and G._fits_beside(model):
            asyncio.create_task(G.start_copy(model))
            return
    for inst in [i for i in G._loaded() if "@" in i]:
        if not G._inst_busy(inst) and now - G.inst_used.get(inst, now) > _num("COPY_IDLE_MIN", 10) * 60:
            async with G.life_lock:
                await G._stop(inst, "extra copy no longer needed")
            return


def _start_time(pid):
    try:
        return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return 0


async def loop():
    send(signal.SIGCONT)                         # in case an earlier gateway stopped while they were paused
    last = time.time()
    n = 0
    while True:
        await asyncio.sleep(1)
        now = time.time()
        try:
            await tick(now, now - last)
            n += 1
            if n % 30 == 0:
                for inst in G._loaded():
                    if G.backends.get(inst, {}).get("up"):
                        _measure(inst)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            G.life["last_error"] = f"resources: {e!r}"
        last = now


def shutdown():
    if pauser.paused:
        send(signal.SIGCONT)
