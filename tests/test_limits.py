"""Time limit per answer, and the disk check. .venv/bin/python tests/test_limits.py"""
import asyncio, collections, json
from harness import *
import resources as R


async def main():
    async with server() as call:
        msg = lambda **k: {"messages": [{"role": "user", "content": "hi"}], **k}
        s, r = await call("POST", "/v1/register", {"name": "proj", "token": A.registration_token()}, None); K = r["key"]
        C.set_config({"ANSWER_MAX_MIN": 1})

        async def run_out(*req, step=61):
            """Send a request whose model never stops by itself; let the clock of the limit pass."""
            script[:] = ["SLOW"] * 3
            t = asyncio.create_task(call(*req))
            while not any(i.get("active") and i.get("resp") for i in G.inflight.values()):
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)
            await G.overtime(step)
            return t

        s, r = await (await run_out("POST", "/v1/chat/completions", msg(stream=True), K)); ok('"time_limit"' in r and "at most 1 minutes" in r, "a stream ends with the reason", str(r)[-300:])
        s, r = await (await run_out("POST", "/v1/chat/completions", msg(stream=True, use_tools="math"), K)); ok('"finish_reason": "time_limit"' in r, "with tools too", str(r)[-300:])
        await asyncio.sleep(0.1); ok(not G.inflight and not open_streams[0] and not G.sched.running, "the slot is free again", G.inflight, open_streams)
        ok(A.db().execute("SELECT COUNT(*) FROM requests WHERE status=504").fetchone()[0] == 2, "the log shows it")

        t = await run_out("POST", "/v1/chat/completions", msg(stream=True), K, step=30); ok(not t.done() and G.inflight, "within the limit it goes on")
        next(iter(G.inflight.values()))["active"] = False; await G.overtime(1000); ok(not any(i.get("cancelled") for i in G.inflight.values()), "waiting does not count"); next(iter(G.inflight.values()))["active"] = True
        R.pauser.paused, keep = True, R.pauser.update; R.pauser.update = lambda *a: True; R.send, snd = (lambda s: None), R.send; await R.tick(1, 1000); ok(not any(i.get("cancelled") for i in G.inflight.values()), "a pause does not count"); R.pauser.paused, R.pauser.update, R.send = False, keep, snd
        C.set_config({"ANSWER_MAX_MIN": 0}); await G.overtime(1e6); ok(not any(i.get("cancelled") for i in G.inflight.values()), "0 = no limit"); await call("POST", "/v1/cancel", {"all": True}, K); s, r = await t; ok("time_limit" not in r, "cancelling by hand is not reported as the limit")

        # a job says why it failed
        C.set_config({"ANSWER_MAX_MIN": 1}); script[:] = ["SLOW"]; s, r = await call("POST", "/v1/jobs", {"request": msg()}, K); jid = r["id"]
        while not any(i.get("resp") for i in G.inflight.values()): await asyncio.sleep(0.02)
        await G.overtime(61); s, r = await call("GET", f"/v1/jobs/{jid}?wait=5", key=K); ok(r["status"] == "failed" and "at most 1 minutes" in json.dumps(r), "job: failed with the reason", r)

        # disk
        U = collections.namedtuple("U", "total used free"); real = G.shutil.disk_usage; G.shutil.disk_usage = lambda p: U(100 * 2**30, 99 * 2**30, 2**30)
        s, r = await call("POST", "/v1/jobs", {"request": msg()}, K); ok(s == 507 and r["error"]["type"] == "disk_full", "full disk: no new jobs", s, r)
        s, r = await call("POST", "/v1/batches", {"task": {"instructions": "x"}, "inputs": ["a"]}, K); ok(s == 507, "no batches", s, r)
        s, p = await call("POST", "/v1/projects", {"name": "p"}, K); s, r = await call("POST", f"/v1/projects/{p['id']}/files", {"name": "a.txt", "text": "x"}, K); ok(s == 507, "no project files", s, r)
        script[:] = ["fine"]; s, r = await call("POST", "/v1/chat/completions", msg(), K); ok(s == 200, "questions still work", r)
        C.set_config({"DISK_FREE_GB": 0}); script[:] = ["fine"]; s, r = await call("POST", "/v1/jobs", {"request": msg()}, K); ok(s == 202, "0 = off", r); G.shutil.disk_usage = real
asyncio.run(main()); done()
