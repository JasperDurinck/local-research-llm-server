"""The calendar: entries that repeat (also over summer time), being closed, who sees and changes what. .venv/bin/python tests/test_agenda.py"""
import os, time
os.environ["TZ"] = "Europe/Amsterdam"; time.tzset()
import asyncio, json
from datetime import datetime
from harness import *

Y = G.Ag_
at = lambda *a: datetime(*a).timestamp()
clock = lambda l: [f"{datetime.fromtimestamp(s):%d %H:%M}-{datetime.fromtimestamp(e):%H:%M}" for s, e in l]
ev = lambda s, e, r="", u=None: {"start": s, "end": e, "repeat": r, "until": u}

ok(clock(Y.expand(ev(at(2027, 3, 26, 20), at(2027, 3, 26, 22), "daily"), at(2027, 3, 27), at(2027, 3, 30))) == ["27 20:00-22:00", "28 20:00-22:00", "29 20:00-22:00"], "every day, also when summer time begins")
ok(clock(Y.expand(ev(at(2027, 10, 29, 23), at(2027, 10, 30, 5), "daily"), at(2027, 10, 31), at(2027, 11, 2))) == ["30 23:00-05:00", "31 23:00-05:00", "01 23:00-05:00"], "over midnight, and when it ends", clock(Y.expand(ev(at(2027, 10, 29, 23), at(2027, 10, 30, 5), "daily"), at(2027, 10, 31), at(2027, 11, 2))))
ok(clock(Y.expand(ev(at(2027, 1, 4, 9), at(2027, 1, 4, 10), "weekly"), at(2027, 6, 1), at(2027, 7, 1))) == [f"{d:02} 09:00-10:00" for d in (7, 14, 21, 28)], "every week, half a year later"); ok(len(Y.expand(ev(at(2027, 1, 4, 9), at(2027, 1, 4, 10), "weekdays"), at(2027, 1, 4), at(2027, 1, 18))) == 10, "on weekdays"); ok(len(Y.expand(ev(at(2027, 1, 4, 9), at(2027, 1, 4, 10), "daily", at(2027, 1, 6, 23)), at(2027, 1, 1), at(2027, 2, 1))) == 3, "until a day")
ok(Y.expand(ev(100, 200), 200, 300) == [] and Y.expand(ev(100, 200), 199, 300) == [(100, 200)], "once"); t = time.time(); Y.expand(ev(at(2000, 1, 1), at(2000, 1, 1, 1), "daily"), at(2027, 1, 1), at(2027, 1, 2)); ok(time.time() - t < .05, "an old one costs no time"); ok(clock(Y._hours("22-6", at(2027, 1, 5), at(2027, 1, 6))) == ["04 22:00-06:00", "05 22:00-06:00"], "hours over midnight")


async def main():
    async with server() as call:
        K = {}
        for n in ("ann", "bob"):
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None); K[n] = r["key"]
        ask = lambda k=None, **x: call("POST", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "x"}], **x}, k or K["ann"]); now = time.time(); new = lambda **k: call("POST", "/admin/calendar", {"kind": "down", "title": "Update", "start": now - 60, "end": now + 3600, **k})
        s, r = await call("GET", "/v1/calendar", key=K["ann"]); s2, m = await call("GET", "/v1/me", key=K["ann"]); ok(s == 403 and not m["calendar"] and m["notice"] is None, "off at first"); s, r = await new(); s, r = await ask(); ok(s == 200, "switched off it closes nothing"); await call("DELETE", f"/admin/calendar/{(A.db().execute('SELECT id FROM events').fetchone())['id']}", {})
        await call("PUT", "/admin/settings", {"calendar": {"enabled": True}}); s, r = await call("POST", "/admin/calendar", {"kind": "info", "title": "x", "start": now, "end": now + 100}, K["ann"]); ok(s == 403, "only admins write in it")
        for bad in ({"kind": "x"}, {"title": ""}, {"title": "a\nb"}, {"end": now - 100}, {"start": "x"}, {"repeat": "monthly"}, {"repeat": "daily", "end": now + 2 * 86400}, {"until": 5, "repeat": "daily"}, {"kind": "compute"}, {"kind": "compute", "share": 120, "device": "cpu"}, {"kind": "compute", "share": 50, "device": "tpu"}, {"note": "x" * 1001}, {"color": "red"}): s, r = await new(**bad); ok(s == 400, f"refused: {str(bad)[:50]}", s, r)

        # closed is closed
        s, r = await new(title="Update of <x>"); e1 = r["id"]; n = len(seen); s, r = await ask(); ok(s == 503 and r["error"]["type"] == "closed" and "Update of <x>" in r["error"]["message"] and len(seen) == n, "closed: no answer, and it says until when", r); s, r = await ask(stream=True); ok("closed" in str(r), "also as a stream"); s, r = await ask(use_tools=["calculator"]); ok("closed" in str(r) and len(seen) == n, "with tools"); s, r = await call("POST", "/v1/tasks/t/run", {"input": 1}, K["ann"])
        for p, b in (("/v1/context", {"messages": [{"role": "user", "content": "x"}], "model": MODEL}), ("/v1/compact", {"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}], "keep": 0})): s, r = await call("POST", p, b, K["ann"]); ok(s == 503 and len(seen) == n, f"no way around: {p}", s, r)
        s, r = await ask("master-key"); ok(s == 200, "an admin can still work, to test"); s, r = await call("GET", "/v1/webchats", key=K["ann"]); ok(s == 200, "people can still read their chats"); ok(not G.P.may_run(), "background work waits"); s, m = await call("GET", "/v1/me", key=K["ann"]); ok(m["notice"]["id"] == e1 and m["notice"]["kind"] == "down", "every page says so", m["notice"])
        s, j = await call("POST", "/v1/jobs", {"request": {"model": MODEL, "messages": [{"role": "user", "content": "later"}]}}, K["ann"]); await asyncio.sleep(.3); s, r = await call("GET", f"/v1/jobs/{j['id']}", key=K["ann"]); ok(r["status"] == "queued", "a job can be handed in, and waits", r)
        s, r = await call("PATCH", f"/admin/calendar/{e1}", {"start": now + 3600, "end": now + 7200}); ok(s == 200, "moved"); s, r = await ask(); ok(s == 200, "open again, at once"); s, m = await call("GET", "/v1/me", key=K["ann"]); ok(m["notice"]["start"] == now + 3600, "told ahead"); s, r = await new(kind="compute", share=10, device="cpu", title="Less"); Y._cache = (0, []); s, m = await call("GET", "/v1/me", key=K["ann"]); ok(m["notice"]["kind"] == "down", "a closing that comes goes before less power now", m["notice"]); await call("DELETE", f"/admin/calendar/{r['id']}", {}); await call("PUT", "/admin/settings", {"calendar": {"notice_h": 0}}); s, m = await call("GET", "/v1/me", key=K["ann"]); ok(m["notice"] is None, "or not, as the admin wants"); await call("PUT", "/admin/settings", {"calendar": {"notice_h": 24}})
        # what has begun goes on
        script[:] = [{"call": "calculator", "args": {"expression": "1+1"}}, "It is 2."]; old = G.T.run
        async def closing(*a, **k): await call("PATCH", f"/admin/calendar/{e1}", {"start": now - 60, "end": now + 60}); return await old(*a, **k)
        G.T.run = closing; s, r = await ask(use_tools=["calculator"]); G.T.run = old; ok(s == 200 and r["choices"][0]["message"]["content"] == "It is 2.", "an answer with tools that had begun is finished", r); s, r = await ask(); ok(s == 503, "the next one is not begun"); await call("DELETE", f"/admin/calendar/{e1}", {})

        # looking
        s, r = await new(kind="compute", title="Simulations", share=40, device="cpu", repeat="daily", note="Ask Kim"); c = r["id"]; await call("PUT", "/admin/machine", {"JOB_HOURS": "22-6"}); q = f"/v1/calendar?from={now - 3 * 86400}&to={now + 4 * 86400}"; s, r = await call("GET", q, key=K["ann"]); l = [e for e in r["entries"] if e["kind"] == "compute"]
        ok(len(l) == 5 and l[0]["share"] == 40 and l[0]["note"] == "Ask Kim" and "by" not in l[0] and not r["edit"], "people see what is planned, not who wrote it", l[:1]); ok(sum(e["kind"] == "work" for e in r["entries"]) >= 7, "and when background work runs"); s, r = await call("GET", q); ok(r["edit"] and r["entries"][0].get("by") or any(e.get("by") for e in r["entries"]), "admins see that too"); s, r = await ask(); ok(s == 200, "less computing power closes nothing")
        for bad in ("from=x", f"from={now}&to={now - 1}", f"from={now}&to={now + 63 * 86400}", "from=-5&to=5"): s, r = await call("GET", "/v1/calendar?" + bad, key=K["ann"]); ok(s == 400, f"refused: {bad[:20]}", s)
        await call("PUT", "/admin/settings", {"bookings": {"enabled": True}}); b = {"model": MODEL, "slots": 1, "start": now + 7200, "end": now + 9000, "reason": "secret course"}; s, x = await call("POST", "/v1/bookings", b, K["ann"]); f = lambda r: [e for e in r["entries"] if e["kind"] == "booking"]
        s, r = await call("GET", q, key=K["ann"]); s2, r2 = await call("GET", q, key=K["bob"]); ok(f(r)[0]["status"] == "requested" and f(r2) == [], "a booking that is asked for: only oneself and admins see it"); await call("PATCH", f"/v1/bookings/{x['id']}", {"status": "approved"}); s, r2 = await call("GET", q, key=K["bob"]); ok(len(f(r2)) == 1 and "secret" not in str(r2) and "ann" not in str(f(r2)), "approved: everyone sees that it is taken, not by whom", f(r2)); await call("PUT", "/admin/settings", {"bookings": {"show_names": True}}); s, r2 = await call("GET", q, key=K["bob"]); ok("ann" in str(f(r2)), "unless the admin shows names")
        s, t = await call("POST", "/v1/batches", {"task": {"instructions": "x"}, "inputs": ["a"], "tag": "night run"}, K["ann"]); await call("GET", f"/v1/batches/{t['id']}?wait=5", key=K["ann"]); s, r = await call("GET", q, key=K["ann"]); s2, r2 = await call("GET", q); ok(any("night run" in e["title"] for e in r["entries"]) and "night run" not in str(r2), "one's own batches, and nobody else's", [e["title"] for e in r["entries"] if e["kind"] == "mine"])
        s, r = await call("GET", "/admin/log"); w = [x["what"] for x in r["log"]]; ok("added to the calendar" in w and any(x.startswith("changed the calendar") or "calendar" in x for x in w), "in the admin log"); r = await call.raw.get("/bookings"); ok(r.status_code == 307 and r.headers["location"] == "/calendar", "the old address leads there"); await call("DELETE", f"/admin/calendar/{c}", {}); s, r = await call("DELETE", f"/admin/calendar/{c}", {}); ok(s == 404, "deleted")
    done()

asyncio.run(main())
