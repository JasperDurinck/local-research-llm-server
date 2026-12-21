"""Attacks that a review tried, each of which must fail now. .venv/bin/python tests/test_security.py"""
import asyncio, json, time
from harness import *

Au = G.Auth


async def main():
    async with server() as call:
        raw, K = call.raw, {}
        for n in ("ann", "bob"):
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token(), "password": f"{n} long password"}, None); K[n] = r["key"]
        H = lambda n: {"Authorization": "Bearer " + K[n]}

        # an id in a shared chat becomes an address in the browser of someone else
        doc = lambda **m: {"title": "t", "messages": [{"role": "user", "content": "x", **m}], "updated": 1}
        for i in ("../../admin/accounts/bob", "..", "a/b", "a?b", "%2e%2e", 5, ["x"]): s, r = await call("PUT", "/v1/webchats/c1", doc(files=[{"id": i, "name": "a.pdf"}]), K["ann"]); ok(s == 400, f"file id {i!r} refused", s)
        s, r = await call("PUT", "/v1/webchats/c1", {**doc(), "pending": {"id": "../../x"}}, K["ann"]); ok(s == 400, "also as the id of an answer"); s, r = await call("PUT", "/v1/webchats/c1", doc(files=[{"id": "att_00ff", "name": "a"}, {"id": "here_x1", "name": "b"}, {"name": "c"}]), K["ann"]); ok(s == 200, "normal ones are fine", r)

        # one request must not hold up the others
        async def frozen(req):
            worst, t = 0, asyncio.create_task(req)
            while not t.done(): a = time.time(); await asyncio.sleep(.002); worst = max(worst, time.time() - a)
            return t.result(), worst
        many = [{"role": "user", "content": "a"}] * 5000; r, w = await frozen(raw.post("/v1/chat/completions", json={"messages": many, "fit": "trim"}, headers=H("ann"))); ok(w < 1, "shortening 5,000 messages", round(w, 2)); r, w = await frozen(raw.post("/v1/compact", json={"messages": many, "method": "trim", "max_tokens_after": 1}, headers=H("ann"))); ok(w < 1, "and by hand", round(w, 2))
        s, r = await call("POST", "/v1/chat/completions", {"messages": many + many[:1]}, K["ann"]); ok(s == 400 and "5000" in r["error"]["message"], "more is refused", r); q = [{"role": "user", "content": f"weather in Paris {i}"} for i in range(400)]; r, w = await frozen(raw.post("/v1/chat/completions", json={"messages": q, "use_tools": "auto"}, headers=H("ann"))); ok(r.status_code == 200 and w < 1, "choosing tools for 400 questions", round(w, 2))
        r, w = await frozen(raw.post("/v1/tools/list_statistics", json={"numbers": [.1] * 200_000}, headers=H("ann"))); ok(r.status_code == 400, "statistics of too many numbers", r.text[:100]); words = [f"a{i:03d}*b*c" for i in range(500)]; r, w = await frozen(raw.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "a001 " * 4000}], "guard": {"words_input": words}}, headers=H("ann"))); ok(w < 1, "500 phrases to filter", round(w, 2))
        # shortening gives the same as before: compared with the plain way
        import random; rnd = random.Random(3)
        def slow(ms, target, keep=1):
            sys_, turns = G.Cmp._turns(ms); old, new = turns[:-keep], turns[-keep:]; light = lambda m: {**{k: v for k, v in m.items() if k != "reasoning_content"}, **({"content": m["content"][:200] + " ...(shortened)"} if m["role"] == "tool" and len(m["content"]) > 220 else {})}; tot = lambda: G.Cmp.size(sys_ + sum(old, []) + sum(new, []))
            if tot() > target: old = [[light(m) for m in t] for t in old]
            while old and tot() > target: old.pop(0)
            return sys_ + sum(old, []) + sum(new, [])
        same = True
        for _ in range(200):
            ms = [{"role": "system", "content": "s" * rnd.randint(0, 50)}] + [{"role": r, "content": "é" * rnd.randint(1, 400), **({"reasoning_content": "z" * 90} if r == "assistant" else {})} for _ in range(rnd.randint(1, 8)) for r in ("user", "assistant", "tool")]; t = rnd.randint(1, 3000); same &= G.Cmp.trim(ms, t) == slow(ms, t)
        ok(same, "shortening gives the same result as before"); qs = ["What is 12*7?", "hello", "weather in Paris", "euro to dollar today", "stock price of ASML"]; ok(all(l == T.select(sp, qs[:i + 1]) for sp in ("auto", {"auto": ["weather", "calculator"], "always": ["date_info"] if "date_info" in T.TOOLS else ["calculator"]}) for i, l in enumerate(T.growing(sp, qs))), "and so does choosing tools")

        # large requests are stopped while they come in, before anyone is signed in
        sent = [0]
        async def flood(n, size=2**16):
            for _ in range(n): sent[0] += size; yield b"x" * size
        for p in ("/v1/login", "/v1/register", "/v1/chat/completions", "/v1/attachments", "/admin/settings"): sent[0] = 0; r = await raw.post(p, content=flood(200)); ok(r.status_code in (400, 401, 403, 405, 413), f"{p} without an account", r.status_code)
        got = [0]; real = G.Welcome.Gate._go
        async def count(self, scope, receive, send):
            async def rec(): m = await receive(); got[0] += len(m.get("body") or b""); return m
            await real(self, scope, rec, send)
        G.Welcome.Gate._go = count; r = await raw.post("/v1/login", content=b"x" * 5_000_000); ok(r.status_code == 413 and got[0] == 0, "a large one is refused by its length", r.status_code, got); r = await raw.post("/v1/login", content=flood(100)); ok(got[0] <= 2 * 65536, "without a length: only the start is read", got); G.Welcome.Gate._go = real
        r = await raw.post("/v1/login", content=flood(3), headers={"Authorization": "Bearer llm_wrong"}); ok(r.status_code in (400, 401, 413), "a made-up key does not help", r.status_code); s, r = await call("POST", "/v1/tasks/x/run", {"inputs": ["y" * 3_000_000]}, K["ann"]); ok(s != 413, "with an account, large work still goes", s)

        await call("PUT", "/admin/settings", {"media": {"documents": True}}); import base64; big = "data:text/plain;base64," + base64.b64encode(b"word " * 1_200_000).decode()
        for p in ("/v1/context", "/v1/compact"): s, r = await call("POST", p, {"messages": [{"role": "user", "content": [{"type": "file", "file": {"filename": "a.txt", "file_data": big}}]}, {"role": "assistant", "content": "ok"}], "method": "trim", "max_tokens_after": 9}, K["ann"]); ok(s != 413, f"a temporary chat with a file of 6 MB: {p}", s, str(r)[:200])

        # the limit per account also counts answers that are still being written
        await call("PATCH", "/admin/accounts/ann", {"limits": {"max_requests": 2}}); script[:] = ["SLOW", "SLOW"]; go = lambda: raw.send(raw.build_request("POST", "/v1/chat/completions", json={"messages": [{"role": "user", "content": "x"}], "stream": True}, headers={**H("ann"), "X-Client-Id": "c"}), stream=True)
        async def one(): r = await go(); await r.aread(); return r.status_code
        ts = [asyncio.create_task(one()) for _ in range(2)]; await asyncio.sleep(.6); s, r = await call("POST", "/v1/tools/calculator", {"expression": "1+1"}, K["ann"]); ok(s == 429, "two answers are being written: nothing more for this account", s, r); s, r = await call("POST", "/v1/tools/calculator", {"expression": "1+1"}, K["bob"]); ok(s == 200, "someone else goes on")
        used0 = A.tokens_today("ann"); await call("POST", "/v1/cancel", {"all": True}, K["ann"]); await asyncio.gather(*ts); await asyncio.sleep(.1); ok(not [v for v in G.busy.values() if v == "ann"], "afterwards nothing is counted any more", G.busy); ok(A.tokens_today("ann") > used0 + 5, "an answer that was stopped counts for the daily limit", A.tokens_today("ann") - used0); s, r = await call("POST", "/v1/tools/calculator", {"expression": "1+1"}, K["ann"]); ok(s == 200, "and it can go on")

        # signing in: many guesses at once, and locking someone out
        login = lambda n, p, ip="1.1.1.1", **h: call("POST", "/v1/login", {"name": n, "password": p}, None, **h); real_client = None
        rs = await asyncio.gather(*[login("bob", f"guess {i}") for i in range(12)], login("bob", "bob long password")); ok([r[0] for r in rs].count(401) == 5 and rs[-1][0] == 429, "13 guesses at once: five are looked at", [r[0] for r in rs])
        ok(("bob", "") in Au.failures or any(k[0] == "bob" for k in Au.failures), "counted per address"); k0 = next(k for k in Au.failures if k[0] == "bob"); Au.failures[("bob", "9.9.9.9")] = Au.failures.pop(k0); s, r = await login("bob", "bob long password"); ok(s == 200, "wrong guesses from elsewhere do not lock out the owner", s, r); Au.failures[("bob", "9.9.9.9")] = [time.time()] * 50; s, r = await login("bob", "bob long password"); ok(s == 429, "but very many do", s); Au.failures.clear()
        r = await raw.post("/v1/login", content=json.dumps({"name": "bob", "password": "bob long password"}), headers={"Origin": "https://evil.example", "Content-Type": "text/plain"}); ok(r.status_code == 403 and "set-cookie" not in r.headers, "a form on another site cannot sign someone in", r.status_code); r = await raw.post("/v1/logout", headers={"Origin": "https://evil.example", "Content-Type": "application/x-www-form-urlencoded"}); ok(r.status_code == 403, "or out")

        # someone who was an admin
        s, r = await call("POST", "/v1/register", {"name": "eve", "token": "master-key", "password": "eve long password"}, None); K["eve"] = r["key"]; d = {"description": "d", "url": "http://127.0.0.1:9999/x", "headers": {"X-Key": "env:LAB_TOKEN"}, "shared": True}; s, r = await call("PUT", "/v1/tools/lab_a", d, K["eve"]); s2, r = await call("PUT", "/v1/tools/lab_b", {**d, "headers": {}}, K["eve"]); ok(s == s2 == 200, "an admin makes tools", r)
        await call("PATCH", "/admin/accounts/eve", {"role": "user"}); n = len(project_calls); s, r = await call("POST", "/v1/tools/lab_a", {}, K["eve"]); s2, r2 = await call("POST", "/v1/tools/lab_b", {}, K["eve"]); ok(s == s2 == 404 and len(project_calls) == n, "no admin any more: those hosts and secrets are closed", s, r)
        await call("PUT", "/admin/settings", {"tool_hosts": ["127.0.0.1:9999"]}); s, r = await call("POST", "/v1/tools/lab_a", {}, K["eve"]); s2, r2 = await call("POST", "/v1/tools/lab_b", {}, K["eve"]); ok(s == 404 and s2 == 200, "with the host allowed: only without the secret", s, s2)

        # the rest
        for p in ("/v1/%2e%2e%2fslots", "/v1/%2e%2e/metrics", "/v1/x%3Fy", "/v1/a%2F%2Fb", "/v1/a.b"): r = await raw.get(p, headers=H("ann")); r2 = await raw.post(p, json={}, headers=H("ann")); ok(r.status_code in (404, 405) and r2.status_code in (404, 405), f"nothing beyond /v1/: {p}", r.status_code, r2.status_code)
        s, r = await call("PUT", "/v1/tasks/big", {"instructions": "x" * 1_100_000}, K["ann"]); ok(s == 400, "a task has a size", s); s, r = await call("POST", "/v1/tasks/_inline/run", {"task": {"instructions": "x"}, "input": 1}, K["ann"]); ok(s == 200, "tasks still work", r)
        await call("PUT", "/admin/settings", {"calendar": {"enabled": True}}); await call("POST", "/admin/calendar", {"kind": "down", "title": "x", "start": time.time() - 60, "end": time.time() + 600}); G.Ag_._cache = (0, []); s, r = await call("POST", "/admin/load", {"model": MODEL}, K["ann"]); ok(s == 503 and r["error"]["type"] == "closed", "closed: nobody loads a model either", s, r); await call("PUT", "/admin/settings", {"calendar": {"enabled": False}})
        s, before = await call("GET", "/v1/requests", key=K["ann"]); await call("DELETE", "/admin/accounts/ann", {}); s, r = await call("POST", "/v1/register", {"name": "ann", "token": A.registration_token()}, None); s, after = await call("GET", "/v1/requests", key=r["key"]); ok(len(before["requests"]) > 0 and after["requests"] == [], "a new account with an old name starts empty", len(after["requests"]))
    done()

asyncio.run(main())
