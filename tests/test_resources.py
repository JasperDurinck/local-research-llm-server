"""Pausing, memory and copies: decisions, and the real loop on harmless processes. .venv/bin/python tests/test_resources.py"""
import asyncio, os, signal, subprocess, time
from harness import *
import resources as R


async def main():
    p = R.Pauser(); u = lambda t, o, n=None, lim=40: p.update(t, o, n, lim, 5, 15)
    ok([u(t, 80) for t in (0, 3, 4.9, 5)] == [False, False, False, True], "pause only after some time"); ok([u(t, 10) for t in (6, 15, 20.9, 21)] == [True, True, True, False], "go on after a quiet time")
    ok([u(t, o) for t, o in ((30, 80), (33, 10), (34, 80), (38, 80), (39, 80))] == [False] * 4 + [True], "short peaks do not count"); [u(t, 0) for t in (40, 60)]; ok(u(61, 0, "gromacs") and "gromacs" in p.why, "a named program pauses at once"); [u(t, 0) for t in (62, 80)]; ok(not u(81, 100, None, 0) and not u(99, 100, None, 0), "0 = never")
    ok(R.groups([4, 5, 6, 7], 4) == [[4, 5, 6, 7]] and R.groups(list(range(8)), 4) == [[0, 1, 2, 3], [4, 5, 6, 7]] and R.groups([1, 2], 4) == [[1, 2]] and R.groups(list(range(10)), 4)[-1] == [4, 5, 6, 7], "cores are divided between copies")
    ok(R.free_group([[0, 1], [2, 3]], [[0, 1]]) == 1 and R.free_group([[0, 1], [2, 3]], [[0, 1, 2, 3]]) is None and R.free_group([[0, 1]], []) == 0, "a set is free only if none of its cores is used"); g = R.overlap_groups({"old": [0, 1, 2, 3], "x": [2, 3], "y": [4, 5]}); ok(g["old"] == g["x"] != g["y"], "copies that share cores take turns", g)
    m = lambda i, busy=False, kept=False, used=0, started=0: {"id": i, "busy": busy, "kept": kept, "used": used, "copy": "@" in i, "started": started}
    L = [m("a", used=5), m("a@2", used=9), m("b", used=1), m("k", kept=True), m("c", busy=True, started=7)]; seq = []
    while (x := R.to_free(1, 4, L, False)): seq.append(x); L = [y for y in L if y["id"] != x]
    ok(seq == ["a@2", "b", "a", "k"], "memory: copies first, then the longest unused, kept ones last, busy ones not", seq); ok(R.to_free(1, 4, L, True) == "c" and R.to_free(5, 4, L, True) is None and R.to_free(0, 0, L, True) is None, "busy ones only in an emergency")
    ok(R.want_copy([31], 1, 2, 30, True) and not R.want_copy([31], 2, 2, 30, True) and not R.want_copy([31], 1, 2, 30, False) and not R.want_copy([5], 1, 2, 30, True) and not R.want_copy([], 1, 2, 30, True), "when to start another copy")
    R.MEASURED = TMP / "m.json"; ok(R.need_bytes(MODEL, 5 * 2**30) == 7 * 2**30, "memory need before it was measured"); R._measured()[MODEL] = {"sig": R._sig(MODEL), "rss": 6 * 2**30}; ok(R.need_bytes(MODEL, 5 * 2**30) == 6.5 * 2**30, "and after"); C.set_model(MODEL, {"parallel": 7}); ok(R.need_bytes(MODEL, 5 * 2**30) == 7 * 2**30, "not with other settings"); C.set_model(MODEL, {"parallel": None})
    ok(C.cores("auto") == sorted(os.sched_getaffinity(0)) and C.check_setting("CORES", "auto") == "auto", "cores given by a cluster scheduler")
    for k, v in (("PAUSE_FOR", "a;b"), ("PAUSE_FOR", "$(x)"), ("BACKGROUND", "2"), ("PAUSE_CPU", 101)):
        try: C.check_setting(k, v); ok(False, f"{k}={v} accepted")
        except ValueError: ok(True, f"refused: {k}={v}")

    async with server() as call:
        state = lambda pid: time.sleep(0.05) or open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0]; child = subprocess.Popen(["sleep", "60"]); real = G._loaded; G._loaded = lambda: {MODEL: child.pid}; G._kept = lambda n, now=None: False; stopped = []
        async def stop(i, why): stopped.append((i, why)); G._loaded = lambda: {}
        keep_stop, G._stop = G._stop, stop
        cpu = [0]; G.samples.append({"cpu": [0] * 64}); R.others_percent = lambda dt: cpu[0]; C.set_config({"PAUSE_CPU": 40, "PAUSE_AFTER_S": 1, "RESUME_AFTER_S": 1})
        await R.tick(100, 1); ok(state(child.pid) == "S", "quiet machine: the model runs"); cpu[0] = 90; await R.tick(101, 1); await R.tick(102.5, 1); ok(state(child.pid) == "T" and R.view()["why"], "busy machine: it is frozen"); s, r = await call("GET", "/admin/state"); ok(r["paused"]["why"] == "other programs need the processor" and not G.P.may_run(), "people see why; jobs wait", r["paused"])
        cpu[0] = 0; await R.tick(103, 1); await R.tick(104.5, 1); ok(state(child.pid) == "S" and R.view() is None, "quiet again: it goes on")
        C.set_config({"PAUSE_CPU": 0, "PAUSE_FOR": "sleep"}); await R.tick(105, 1); ok(state(child.pid) == "T", "a named program goes first"); C.set_config({"POLITE_HOURS": f"{(time.localtime().tm_hour + 2) % 24}-{(time.localtime().tm_hour + 3) % 24}"}); await R.tick(106, 1); await R.tick(108, 1); ok(state(child.pid) == "S", "but only in the chosen hours", C.config()["POLITE_HOURS"], time.localtime().tm_hour, R.view(), G.life["last_error"]); C.set_config({"PAUSE_FOR": None, "POLITE_HOURS": None})
        C.set_config({"BACKGROUND": 1}); await R.tick(109, 1); sch = subprocess.run(["chrt", "-p", str(child.pid)], capture_output=True, text=True).stdout; ok("SCHED_IDLE" in sch, "background mode", sch); C.set_config({"BACKGROUND": 0}); await R.tick(110, 1); ok(stopped and "background" in stopped[-1][1], "leaving it unloads the idle model, so that it loads normally", stopped); C.set_config({"BACKGROUND": None})
        child.kill(); child = subprocess.Popen(["sleep", "60"]); G._loaded = lambda: {MODEL: child.pid}; mem = G._meminfo; G._meminfo = lambda: {"MemAvailable": 2 * 2**30, "MemTotal": 2**35}; C.set_config({"LEAVE_FREE_GB": 4}); G.inflight[-1] = {"model": MODEL, "inst": MODEL}; n = len(stopped); await R.tick(111, 1); ok(len(stopped) == n, "a busy model is not stopped for memory"); del G.inflight[-1]; await R.tick(112, 1); ok("memory" in stopped[-1][1], "an idle one is"); G._meminfo = mem; C.set_config({"LEAVE_FREE_GB": None})
        # copies
        G._loaded, G._stop = real, keep_stop; started = []; ins = {MODEL: child.pid}; G._loaded = lambda: dict(ins); G._fits_beside = lambda m: True; (G.RUNM / f"{MODEL}.cores").write_text("0,1"); C.set_config({"CORES": "0-3", "THREADS": 2}); C.set_model(MODEL, {"copies": 2})
        async def launch(i): started.append((i, G._free_group(MODEL))); ins[i] = child.pid; G.backends[i] = {"up": True, "processing": 0, "deferred": 0}; (G.RUNM / f"{i}.cores").write_text("2,3"); return 0, ""
        async def ref(i): pass
        G._launch, G._refresh_one = launch, ref; ts = [asyncio.create_task(G.sched.acquire(MODEL, f"u{i}")) for i in range(6)]; await asyncio.sleep(0.05); have = len(G.sched.running); await R.tick(200, 1); await asyncio.sleep(0.05); ok(not started, "no copy for a short wait"); real_clock = G.sched.clock; G.sched.clock = lambda: real_clock() + 40; await R.tick(201, 1); await asyncio.sleep(0.1); ok(started == [(MODEL + "@2", 1)] and len(G.sched.running) > have, "a second copy on its own cores takes over waiting requests", started, have, G.sched.view()); await R.tick(202, 1); await asyncio.sleep(0.05); ok(len(started) == 1, "never more than allowed")
        for t in ts: t.cancel()
        for k in list(G.sched.running): G.sched.release(k)
        s, r = await call("GET", "/admin/state"); l = r["loaded"]; ok(len(l) == 1 and l[0]["copies"] == 2, "shown as one model with two copies", l)
        async def stop2(i, why): stopped.append((i, why)); ins.pop(i, None)
        G._stop = stop2; G.inst_used[MODEL + "@2"] = 0; await R.tick(5000, 1); ok(stopped[-1][0] == MODEL + "@2" and MODEL in ins, "an idle copy is removed, the first one stays", stopped[-1]); child.kill()
asyncio.run(main()); done()
