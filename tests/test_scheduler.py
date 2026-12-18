"""The queue: .venv/bin/python tests/test_scheduler.py"""
import asyncio, random, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gateway"))
from scheduler import Scheduler, QueueFull, AGE_S
fails = 0
def ok(c, m, *i):
    global fails; fails += not c; print(("PASS " if c else "FAIL ") + m, *(i if not c else ()))


async def main():
    now = [0.0]; order = []
    def new(slots=1, **k): order.clear(); dev = k.pop("device", lambda m: "cpu"); return Scheduler(lambda m: [{"id": m, "slots": slots, "group": dev(m)}], clock=lambda: now[0], **k)
    async def ask(s, name, model="a", acc=None, prio=1):
        t = await s.acquire(model, acc or name, prio); order.append(name); return t
    async def start(s, *asks):
        ts = []
        for a in asks: ts.append(asyncio.create_task(ask(s, *a))); await asyncio.sleep(0)
        await asyncio.sleep(0); return ts
    async def drain(s):
        while s.running: s.release(next(iter(s.running))); await asyncio.sleep(0); await asyncio.sleep(0)

    s = new(); await start(s, ("x",), ("job", "a", None, 2), ("api", "a", None, 1), ("web", "a", None, 0)); await drain(s)
    ok(order == ["x", "web", "api", "job"], "web before API before background", order)
    s = new(2); await start(s, ("A1", "a", "A"), ("A2", "a", "A"), ("A3", "a", "A"), ("A4", "a", "A"), ("B1", "a", "B")); s.release(1); await asyncio.sleep(0.01)
    ok(order == ["A1", "A2", "B1"], "an account with many requests does not block others", order)
    s = new(2); await start(s, ("j1", "a", None, 2), ("j2", "a", None, 2)); ok(order == ["j1"], "background work leaves a slot free", order)
    await start(s, ("api",)); ok(order == ["j1", "api"], "which an API call can use at once", order)
    s = new(); await start(s, ("x",), ("job", "a", None, 2)); now[0] += 3 * AGE_S; await start(s, ("late", "a", None, 0)); await drain(s)
    ok(order == ["x", "job", "late"], "waiting raises the priority: nothing starves", order)
    s = new(4); await start(s, ("a1",), ("b1", "b"), ("a2",)); ok(order == ["a1"], "a waiting request for another model is not overtaken", order)
    await drain(s); ok(order == ["a1", "b1", "a2"], "models take turns", order)
    s = new(4, device=lambda m: m); await start(s, ("a1", "cpu"), ("b1", "gpu")); ok(order == ["a1", "b1"], "cpu and gpu work at the same time")
    s = new(max_queue=lambda: 2); ts = await start(s, ("1",), ("2",), ("3",), ("4",)); ok(isinstance(ts[3].exception(), QueueFull) and len(s.waiting) == 2, "full queue refuses")
    ts[1].cancel(); await asyncio.sleep(0.01); ok(len(s.waiting) == 1 and len(s.running) == 1, "a client that leaves is removed"); await drain(s); ok(order == ["1", "3"], "and the next one goes on")
    ok(s.release(999) is None and not s.running, "releasing twice does no harm")

    two = lambda m: [{"id": m, "slots": 2, "group": 0}, {"id": m + "@2", "slots": 2, "group": 1}] if m == "a" else [{"id": m, "slots": 1, "group": 0}]
    s = new(); s.instances = two; ts = await start(s, *[(f"r{i}",) for i in range(5)]); ok(len(s.running) == 4 and sorted(r["inst"] for r in s.running.values()) == ["a", "a", "a@2", "a@2"], "two copies share the work", s.view())
    await drain(s); s = new(); s.instances = two; t = await s.acquire("a", "u", 1, "talk"); first = s.inst(t); s.release(t); o = await s.acquire("a", "v"); hits = []
    for _ in range(4): t = await s.acquire("a", "u", 1, "talk"); hits.append(s.inst(t)); s.release(t)
    ok(set(hits) == {first}, "a conversation returns to its copy", hits); s = new(); s.instances = two; await start(s, ("a1",), ("a2",), ("b1", "b"), ("a3",), ("a4",)); ok("b1" not in order and "a3" in order, "a model waiting for one core set does not block the other", order); await drain(s); ok("b1" in order and not s.waiting, "and gets its turn", order)
    s = new(); s.instances = two; await start(s, *[(f"j{i}", "a", None, 2) for i in range(5)]); ok(len(s.running) == 3, "background work leaves one slot of all copies free", len(s.running)); await drain(s)

    rnd = random.Random(0); s = new(3); peak, models = [0], set(); lost = [0]
    async def client(i):
        await asyncio.sleep(rnd.random() / 50)
        t = asyncio.create_task(s.acquire(rnd.choice("ab"), f"u{i % 7}", rnd.choice([0, 1, 1, 2])))
        if rnd.random() < .2: await asyncio.sleep(rnd.random() / 100); t.cancel()
        try: tk = await t
        except asyncio.CancelledError: lost[0] += 1; return
        ms = {r["model"] for r in s.running.values()}; models.add(len(ms)); peak[0] = max(peak[0], len(s.running))
        await asyncio.sleep(rnd.random() / 200); s.release(tk)
    s.max_queue = lambda: 10**6; await asyncio.wait_for(asyncio.gather(*(client(i) for i in range(600))), 30)
    ok(not s.running and not s.waiting and peak[0] <= 3 and models == {1}, f"600 random clients, {lost[0]} cancelled: never over 3 slots, never two models, nothing stuck", peak, models)
asyncio.run(main()); print(f"{fails} FAILED" if fails else "ALL PASSED"); sys.exit(bool(fails))
