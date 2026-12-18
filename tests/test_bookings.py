"""Bookings: rules, conflicts, what they do to the queue, privacy. .venv/bin/python tests/test_bookings.py"""
import asyncio, time
from harness import *


async def main():
    async with server() as call:
        K = {n: (await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None))[1]["key"] for n in ("ann", "bob")}; now = time.time(); H = 3600
        book = lambda n, a, b, slots=1, model=MODEL, **k: call("POST", "/v1/bookings", {"model": model, "slots": slots, "start": now + a * H, "end": now + b * H, "reason": "course", **k}, K.get(n, "master-key")); cfg = lambda **k: call("PUT", "/admin/settings", {"bookings": k}); st = lambda bid: B.db().execute("SELECT status FROM bookings WHERE id=?", (bid,)).fetchone()[0]; B = G.B
        s, r = await call("GET", "/v1/bookings", key=K["ann"]); s2, _ = await book("ann", 1, 2); s3, m = await call("GET", "/v1/me", key=K["ann"]); ok(r == {"enabled": False} and s2 == 403 and m["bookings"] is None, "off by default, and not visible")
        await cfg(enabled=True); s, b1 = await book("ann", 1, 2); ok(s == 200 and b1["status"] == "requested", "a user asks", b1); s, r = await call("GET", "/v1/bookings", key=K["bob"]); ok(r["bookings"] == [], "a request is not shown to others")
        s, r = await call("PATCH", f"/v1/bookings/{b1['id']}", {"status": "approved"}, K["ann"]); s2, _ = await call("DELETE", f"/v1/bookings/{b1['id']}", {}, K["bob"]); ok(s == 403 and s2 == 404, "nobody approves their own, or cancels another's"); s, r = await call("PATCH", f"/v1/bookings/{b1['id']}", {"status": "approved", "note": "ok"}); ok(r["status"] == "approved", "the admin approves")
        s, r = await call("GET", "/v1/bookings", key=K["bob"]); ok(len(r["bookings"]) == 1 and "ann" not in str(r) and "course" not in str(r), "others see only that it is taken", r); await cfg(show_names=True); s, r = await call("GET", "/v1/bookings", key=K["bob"]); ok(r["bookings"][0]["account"] == "ann", "with names if the admin wants"); await cfg(auto_hours=2)
        s, r = await book("bob", 1.5, 1.8, 2); ok(s == 400 and "only 1 of 2" in str(r), "not more than there is", r); s, r = await book("bob", 1.5, 2.5); ok(r["status"] == "approved", "the rest can be booked, short ones at once", r); s, r = await book("bob", 5, 8); ok(r["status"] == "requested", "long ones ask"); s, r = await book("bob", 1.2, 1.4, model="qwen3.5-4b"); ok(s == 400, "a model that is not allowed")
        s, r = await book("admin", 1.2, 1.4, model="qwen3.5-4b"); ok(s == 400 and "one model" in str(r), "no second model at the same time on one set of cores", r)
        for a, b, kw in ((-2, -1, {}), (2, 1, {}), (1, 40, {}), (24 * 99, 24 * 99 + 1, {}), (10, 11, {"slots": 0}), (10, 11, {"slots": True}), (10, 11, {"slots": 9}), (10, 11, {"nope": 1})): s, r = await book("ann", a, b, **kw); ok(s == 400, f"refused: {a} to {b} {kw}", r)
        s, r = await call("DELETE", f"/v1/bookings/{b1['id']}", {}, K["ann"]); ok(r["status"] == "cancelled", "cancel one's own"); await cfg(max_open=2); s, r = await book("bob", 20, 21); ok(s == 400 and "at most 2" in str(r), "number of open bookings")
        await call("PUT", "/admin/settings", {"tiers": {"member": {"bookings": "no"}}}); s, r = await book("ann", 10, 11); ok(s == 403, "not for every group"); await call("PUT", "/admin/settings", {"tiers": {"member": {}}})

        # what a running booking does (2 slots)
        B.db().execute("DELETE FROM bookings"); B.forget(); s, b = await book("ann", 0, 1, 1); ok(s == 200 and b["status"] == "approved", "booked from now on", b); q = lambda who, model=MODEL, pr=1: asyncio.create_task(G.sched.acquire(model, who, pr)); run = lambda: sorted(r["account"] for r in G.sched.running.values())
        t = [q("bob"), q("bob")]; await asyncio.sleep(0.05); ok(run() == ["bob"], "one slot stays free for ann", run()); t.append(q("ann")); await asyncio.sleep(0.05); ok(run() == ["ann", "bob"], "she gets it at once", run()); s, r = await call("GET", "/v1/queue", key=K["bob"]); ok(r["booked"]["until"] == b["end"], "others see until when it is reserved", r)
        t.append(q("ann")); t.append(q("x", "qwen3.5-4b")); await asyncio.sleep(0.05); G.sched.release(next(k for k, r in G.sched.running.items() if r["account"] == "bob")); await asyncio.sleep(0.05); ok(run() == ["ann", "bob"] or run() == ["ann", "ann"], "beyond the booking the normal order counts", run())
        for k in list(G.sched.running): G.sched.release(k); await asyncio.sleep(0.02)
        for k in list(G.sched.running): G.sched.release(k); await asyncio.sleep(0.02)
        ok([w["model"] for w in G.sched.waiting] == ["qwen3.5-4b"] and not G.sched.running, "another model waits", G.sched.view()); await call("DELETE", f"/v1/bookings/{b['id']}", {}, K["ann"]); await asyncio.sleep(0.05); ok([r["model"] for r in G.sched.running.values()] == ["qwen3.5-4b"], "and starts when the booking ends"); [G.sched.release(k) for k in list(G.sched.running)]
        # unused, used, loading
        s, b = await book("ann", 0, 1); await B.tick(time.time() + 14 * 60); ok(st(b["id"]) == "approved", "kept for 15 minutes"); B.forget(); await B.tick(time.time() + 16 * 60); ok(st(b["id"]) == "released", "then released"); B.forget()
        s, b = await book("ann", 0, 1); await call("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}]}, K["ann"]); await B.tick(time.time() + 16 * 60); ok(st(b["id"]) == "approved", "not if it is used"); ok(G.keep_until[MODEL] == b["end"], "the model stays loaded until the end"); await call("DELETE", f"/v1/bookings/{b['id']}", {}, K["ann"])
        s, b = await book("admin", 1, 2, model="qwen3.5-4b"); loads.clear(); await B.tick(now + H - 600); await asyncio.sleep(0.02); early = list(loads); await B.tick(now + H - 100); await asyncio.sleep(0.02); ok("qwen3.5-4b" not in early and "qwen3.5-4b" in loads, "the model is loaded shortly before", early, loads)
        G.requests_log.clear()
        for _ in range(4): G.requests_log.append({"model": MODEL, "status": 200, "total_s": 20, "queue_s": 0})
        ok(G.Adm.wait_estimate({"model": MODEL, "position": 1}) == 10 and G.Adm.wait_estimate({"model": MODEL, "position": 5}) > 40 and G.Adm.wait_estimate({"model": "zz", "position": 1}) is None, "estimated waiting time"); s, m = await call("GET", "/admin/manifest"); ok("show_names = true" in m or '"show_names" = true' in m, "rules are in the setup file")
        await cfg(enabled=False); t = q("bob"); await asyncio.sleep(0.02); ok(run() == ["bob"], "switched off: nothing is reserved")
        for k in list(G.sched.running): G.sched.release(k)
asyncio.run(main()); done()
