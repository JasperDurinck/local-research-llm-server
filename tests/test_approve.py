"""Asking before a tool is used, time limits of tools, telling a tool who asks, the log of admin changes. .venv/bin/python tests/test_approve.py"""
import asyncio, json, threading, time, urllib.request
from harness import *

Ap = G.Ap


async def main():
    async with server() as call:
        K = {}
        for n in ("ann", "bob"):
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None); K[n] = r["key"]
        await call("PUT", "/admin/settings", {"tool_hosts": ["127.0.0.1:9999"]})
        look = {"description": "Stock of an item", "url": "http://127.0.0.1:9999/items/{sku}", "parameters": {"sku": {"type": "string"}}}
        await call("PUT", "/v1/tools/item_stock", look, K["ann"]); await call("PUT", "/v1/tools/item_order", {**look, "method": "POST", "url": "http://127.0.0.1:9999/orders"}, K["ann"])
        body = lambda tools=("item_stock",), approval={}, **k: {"messages": [{"role": "user", "content": "how many?"}], "stream": True, "use_tools": list(tools), **({"tool_approval": approval} if approval is not None else {}), **k}
        use = lambda n="item_stock", sku="A1": {"call": n, "args": {"sku": sku}}

        async def talk(b, answers=(), who="ann", as_=None, before=None):
            """Send a question and answer what is asked, like the page. Returns the events."""
            answers, evs = list(answers), []
            async def feed():
                r = await call.raw.post("/v1/chat/completions", json=b, headers={"Authorization": f"Bearer {K[who]}", "X-Client-Id": "client-" + who})
                for line in r.text.split("\n"):
                    if line.startswith("data: {"): evs.append(json.loads(line[6:]))
            t = asyncio.create_task(feed())
            while not t.done():
                await asyncio.sleep(.02)
                for i, w in list(Ap.waiting.items()):
                    if not w["future"].done() and answers:
                        if before: await before(i)
                        s, r = await call("POST", f"/v1/approvals/{i}", answers.pop(0), K[as_ or who]); evs.append({"answer": s, "r": r, "choices": []})
            await t
            return evs
        asked = lambda evs: [e["tool_approval"] for e in evs if "tool_approval" in e]
        text = lambda evs: "".join(c["delta"].get("content") or "" for e in evs for c in e["choices"])

        n = len(project_calls); script[:] = [use(), "Seven."]; e = await talk(body(), [{"allow": True}]); a = asked(e)
        ok(len(a) == 1 and a[0]["name"] == "item_stock" and "A1" in a[0]["arguments"] and a[0]["host"] == "127.0.0.1:9999" and not a[0]["changes"] and len(project_calls) == n + 1 and text(e) == "Seven.", "asked first, then used", a, text(e))
        order = [k for x in e for k in ("tools_running", "tool_approval", "tool_approval_done", "tool_messages") if k in x]; ok(order == ["tools_running", "tool_approval", "tool_approval_done", "tool_messages"], "in this order", order)
        n = len(project_calls); script[:] = [use(), "I cannot tell."]; e = await talk(body(), [{"allow": False}]); ok(len(project_calls) == n and "did not allow" in json.dumps(seen[-1]["messages"][-1]) and text(e) == "I cannot tell.", "not allowed: not called, and the model knows", seen[-1]["messages"][-1])
        script[:] = [use(), use(), "x"]; e = await talk(body(), [{"allow": False}]); ok(len(asked(e)) == 1, "after a no, the same call does not ask again")
        n = len(project_calls)
        async def check_waits(i): ok(len(project_calls) == n and not G.sched.running, "while it waits nothing is sent and no slot is held"); await asyncio.sleep(.3)
        script[:] = [use(), "ok"]; await talk(body(), [{"allow": True}], before=check_waits)
        script[:] = [use(sku="1"), use(sku="2"), "ok"]; e = await talk(body(), [{"allow": True}, {"allow": True}]); ok(len(asked(e)) == 2, "once means once")
        script[:] = [use(sku="1"), use(sku="2"), "ok"]; e = await talk(body(), [{"allow": True, "remember": "tool"}]); ok(len(asked(e)) == 1, "for this chat: not again"); key = asked(e)[0]["key"]
        script[:] = [use(), "ok"]; ok(not asked(await talk(body(approval={"tools": [key]}))), "also in a later question of the chat")
        script[:] = [use(), "ok"]; ok(not asked(await talk(body(approval={"all": True}))), "or everything that reads")

        # what can change something
        script[:] = [use("item_order"), "ok"]; e = await talk(body(("item_order",), {"all": True}), [{"allow": True, "remember": "always"}, {"allow": True}]); ok(asked(e) and asked(e)[0]["changes"] and [x["answer"] for x in e if "answer" in x] == [400, 200][:len([x for x in e if "answer" in x])], "a tool that changes something is asked anyway, and never for always", e)
        script[:] = [use("item_order"), "ok"]; e = await talk(body(("item_order",), {}), [{"allow": True, "remember": "tool"}]); k2 = asked(e)[0]["key"]; script[:] = [use("item_order"), "ok"]; ok(not asked(await talk(body(("item_order",), {"tools": [k2]}))), "but for the rest of a chat")

        # for always
        script[:] = [use(), "ok"]; await talk(body(), [{"allow": True, "remember": "always"}]); script[:] = [use(), "ok"]; ok(not asked(await talk(body())), "always allowed")
        s, r = await call("GET", "/v1/approvals", key=K["ann"]); ok([x["name"] for x in r["always"]] == ["item_stock"], "in the list", r); s, r = await call("GET", "/v1/approvals", key=K["bob"]); ok(r["always"] == [], "only for that person")
        await call("PUT", "/v1/tools/item_stock", {**look, "url": "http://127.0.0.1:9999/other/{sku}"}, K["ann"]); script[:] = [use(), "ok"]; ok(len(asked(await talk(body(), [{"allow": True}]))) == 1, "a changed address asks again")
        await call("PUT", "/v1/tools/item_stock", look, K["ann"]); await call("DELETE", f"/v1/approvals?key={urllib.request.quote(key)}", {}, K["ann"]); script[:] = [use(), "ok"]; ok(len(asked(await talk(body(), [{"allow": True}]))) == 1, "taken back")

        # who may answer, stopping, programs
        t = asyncio.create_task(talk(body(), [])); script[:] = [use(), "never"]
        while not Ap.waiting: await asyncio.sleep(.02)
        i = next(iter(Ap.waiting)); s, r = await call("POST", f"/v1/approvals/{i}", {"allow": True}, K["bob"]); ok(s == 404, "nobody else can answer", s); s, r = await call("POST", f"/v1/approvals/{i}", {"allow": "yes"}, K["ann"]); ok(s == 400, "yes or no")
        n = len(project_calls); s, r = await call("POST", "/v1/cancel", {"client_id": "client-ann"}, K["ann"]); e = await asyncio.wait_for(t, 5); ok(r["cancelled"] == 1 and not Ap.waiting and len(project_calls) == n, "Stop also ends the waiting", r); script.clear()
        Ap.WAIT_S, w = .5, Ap.WAIT_S; script[:] = [use(), "late"]; e = await talk(body()); ok(text(e) == "late" and len(project_calls) == n, "nobody answers: that is a no"); Ap.WAIT_S = w
        script[:] = [use(), "ok"]; ok(not asked(await talk(body(approval=None))), "a program is not asked"); script[:] = [use(), "ok"]; s, r = await call("POST", "/v1/chat/completions", {**body(), "stream": False}, K["ann"]); ok(s == 200, "nor without a stream")
        s, r = await call("POST", "/v1/chat/completions", body(approval={"x": 1}), K["ann"]); ok(s == 400, "nonsense refused", r); script[:] = [{"call": "calculator", "args": {"expression": "1+1"}}, "2"]; ok(not asked(await talk(body(("calculator",)))), "the calculator stays on this machine: no question")
        for m, tools, want in (("changes", "item_stock", 0), ("changes", "item_order", 1), ("off", "item_order", 0)):
            await call("PUT", "/admin/settings", {"tool_approval": m}); script[:] = [use(tools), "ok"]; ok(len(asked(await talk(body((tools,)), [{"allow": True}]))) == want, f"the admin chose {m}: {tools}")
        await call("PUT", "/admin/settings", {"tool_approval": "first"})

        # an agent, and an agent that is asked by the model
        s, g = await call("POST", "/v1/agents", {"name": "Stock helper", "description": "Knows the stock", "instructions": "x", "tools": ["item_stock"], "notes": "write"}, K["ann"]); await call("PUT", f"/v1/agents/{g['id']}/people/bob", {"role": "user"}, K["ann"])
        b = body(); b.pop("use_tools"); script[:] = [use(), "ok"]; e = await talk({**b, "agent": g["id"]}, [{"allow": True, "remember": "always"}], "bob"); ok(asked(e)[0]["agent"] == "Stock helper" and asked(e)[0]["by"] == "bob", "in an agent: whoever uses it is asked", e)
        script[:] = [use(), "ok"]; ok(len(asked(await talk(body(), [{"allow": True}]))) == 1, "which does not count for the tool elsewhere")
        script[:] = [{"call": "notes_add", "args": {"text": "hi"}}, "ok"]; ok(asked(await talk({**b, "agent": g["id"]}, [{"allow": True}], "bob"))[0]["changes"], "saving a shared note asks")
        script[:] = [{"call": "ask_agent", "args": {"agent": "stock_helper", "message": "how many?"}}, use(), "Seven.", "It is seven."]; e = await talk(body(("ask_agent",)), [{"allow": True}]); ok(len(asked(e)) == 1 and asked(e)[0]["agent"] == "Stock helper" and text(e) == "It is seven.", "the question of an agent that was asked comes through", asked(e), text(e))

        # time limits
        s, r = await call("PUT", "/v1/tools/slow", {**look, "timeout": 300}, K["ann"]); ok(s == 400 and "60" in str(r), "not longer than the admin allows", r); await call("PUT", "/admin/settings", {"tool_max_s": 600}); s, r = await call("PUT", "/v1/tools/slow", {**look, "timeout": 300}, K["ann"]); ok(s == 200, "the admin can allow more", r)
        for v in (1, 99999, "x"): s, r = await call("PUT", "/admin/settings", {"tool_max_s": v}); ok(s == 400, f"refused: {v}")
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client")); import llm_tools as L
        L.TOOLS.clear()
        @L.tool("Waits a while", changes=False, timeout=1)
        def sleepy(s: float): time.sleep(s); return "done"
        @L.tool("Samples of whoever asks", tell_user=True)
        def my_samples(): return f"for {L.user()}"
        @L.tool("Says nothing about people")
        def anonymous(): return f"for {L.user()}"
        srv = L.server(0, "lab", "k"); threading.Thread(target=srv.serve_forever, daemon=True).start(); url = f"http://127.0.0.1:{srv.server_port}"; T.httpx = httpx
        await call("PUT", "/admin/settings", {"tool_hosts": [f"127.0.0.1:{srv.server_port}"]}); s, r = await call("POST", "/v1/tools/_import", {"url": url, "headers": {"X-Tool-Key": "k"}}, K["ann"]); ok(s == 200 and len(r["added"]) == 3, "a tool server", r)
        t0 = time.time(); s, r = await call("POST", "/v1/tools/sleepy", {"s": 3}, K["ann"]); ok("within 1 seconds" in str(r) and time.time() - t0 < 2, "stopped at its limit", r)
        async def slowly(i): await asyncio.sleep(1.5)
        script[:] = [{"call": "sleepy", "args": {"s": .1}}, "ok"]; e = await talk(body(("sleepy",)), [{"allow": True}], before=slowly); ok([x["tool_runs"][0]["result"] for x in e if "tool_runs" in x] == [{"result": "done"}], "thinking longer than the limit before you allow it is no problem", e)

        # who is asking
        s, r = await call("POST", "/v1/tools/my_samples", {}, K["ann"]); ok(r == {"result": "for ann"}, "a tool that asks for it hears who it is", r); s, r = await call("POST", "/v1/tools/anonymous", {}, K["ann"]); ok(r == {"result": "for None"}, "another one does not", r)
        s, g2 = await call("POST", "/v1/agents", {"name": "Mine", "description": "x", "instructions": "x", "tools": ["my_samples"], "notes": "off"}, K["ann"]); await call("PUT", f"/v1/agents/{g2['id']}/people/bob", {"role": "user"}, K["ann"]); script[:] = [{"call": "my_samples", "args": {}}, "ok"]
        e = await talk({**b, "agent": g2["id"]}, [{"allow": True}], "bob"); ok([x["tool_runs"][0]["result"] for x in e if "tool_runs" in x] == [{"result": "for bob"}], "in an agent: the person, not the owner of the tool", e)
        s, r = await call("PUT", "/v1/tools/forged", {**look, "url": url + "/tools/my_samples", "headers": {"X-LLM-User": "bob"}}, K["ann"]); ok(s == 400, "nobody can fill in another name", r); s, r = await call("GET", "/v1/me/tools", key=K["ann"]); ok([t["name"] for t in r["tools"] if t["tells"]] == ["my_samples"], "and people can see which tools get it")

        # what admins changed
        s, r = await call("GET", "/admin/log", key=K["ann"]); ok(s == 403, "the log is for admins"); await call("PUT", "/admin/settings", {"max_requests": 7, "sso": {"client_id": "x", "client_secret": "very-secret"}}); s, r = await call("GET", "/admin/log"); d = r["log"][0]
        ok(d["account"] == "admin" and d["what"] == "changed settings" and "max_requests: 4 -> 7" in d["details"] and "sso.client_secret: changed" in d["details"] and "very-secret" not in json.dumps(r), "who, what, from and to, without secrets", d)
        n = len(r["log"]); await call("PUT", "/admin/settings", {"max_requests": 7}); await call("PUT", "/admin/settings", {"max_requests": -1}); await call("GET", "/admin/accounts"); await call("POST", "/admin/manifest", {"toml": "version = 1", "dry_run": True}); s, r = await call("GET", "/admin/log"); ok(len(r["log"]) == n, "nothing changed: nothing written", r["log"][:2])
        s, x = await call("POST", "/admin/accounts", {"name": "cas", "password": "a long password"}); await call("PATCH", "/admin/accounts/cas", {"role": "admin"}); await call("DELETE", "/admin/accounts/cas", {}); s, r = await call("GET", "/admin/log?limit=3"); ok([l["what"] for l in r["log"]] == ["deleted account cas", "changed account cas", "made an account"] and "a long password" not in json.dumps(r) and x["key"] not in json.dumps(r), "accounts and rights", r)
        await call("PUT", "/v1/tools/for_all", {**look, "shared": True, "headers": {"X-Key": "hidden"}}); s, r = await call("GET", "/admin/log?q=for_all"); ok(len(r["log"]) == 1 and "hidden" not in json.dumps(r), "a tool shared with everyone", r)
        s, r = await call("DELETE", "/admin/log", {}); ok(s == 405, "no call to delete it", s)
        srv.shutdown()
    done()

asyncio.run(main())
