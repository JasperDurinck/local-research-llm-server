"""Agents: people, the owner's tools and keys, notes, keys for programs. .venv/bin/python tests/test_agents.py"""
import asyncio, json
from harness import *


async def main():
    async with server() as call:
        K = {}
        for n in ("ann", "bob", "cas", "dan"):
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None); K[n] = r["key"]
        await call("PUT", "/admin/settings", {"tool_hosts": ["127.0.0.1:9999"]})
        tool = {"description": "Stock of an item", "url": "http://127.0.0.1:9999/items/{sku}", "parameters": {"sku": {"type": "string"}}, "headers": {"X-Key": "s3cret-db-key"}}
        await call("PUT", "/v1/tools/item_stock", tool, K["ann"]); await call("PUT", "/v1/tools/private_one", tool, K["ann"])
        base = {"name": "Stock helper", "description": "Knows the stock", "instructions": "Answer with the number.", "tools": ["item_stock", "calculator"], "notes": "write"}
        s, r = await call("POST", "/v1/agents", {**base, "tools": ["nope"]}, K["ann"]); ok(s == 400, "unknown tool refused", r)
        s, r = await call("POST", "/v1/agents", base, K["bob"]); ok(s == 400 and "item_stock" in r["error"]["message"], "nobody can put someone else's tool in an agent", r)
        s, r = await call("POST", "/v1/agents", base, K["ann"]); ok(s == 200, "agent made", r); a = "/v1/agents/" + r["id"]; aid = r["id"]
        ask = lambda t="how many?", **k: {"messages": [{"role": "user", "content": t}], "agent": aid, **k}

        # outsiders
        for m, u, b in (("GET", a, None), ("PATCH", a, {"name": "x"}), ("DELETE", a, None), ("GET", a + "/notes", None), ("POST", a + "/notes", {"text": "x"}), ("PUT", a + "/people/bob", {"role": "editor"}), ("POST", a + "/keys", {})):
            s, r = await call(m, u, b, K["bob"]); ok(s == 404, f"outsider: {m} {u[-8:]} -> 404", s, r)
        s, r = await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok(s == 400 and "no such agent" in r["error"]["message"], "outsider cannot talk to it", r)
        s, r = await call("GET", "/v1/agents", key=K["bob"]); ok(r == {"agents": []}, "and does not see it")

        # a member uses the tool and its key only through the agent
        s, r = await call("PUT", a + "/people/bob", {"role": "user"}, K["ann"]); ok(s == 200, "invited")
        script[:] = [{"call": "item_stock", "args": {"sku": "A1"}}, "Seven."]; s, r = await call("POST", "/v1/chat/completions", ask(), K["bob"])
        ok(s == 200 and r["choices"][0]["message"]["content"] == "Seven." and project_calls[-1][2] == "s3cret-db-key", "the agent uses the owner's key for a member", r, project_calls[-1:])
        ok("s3cret" not in json.dumps(r) and "s3cret" not in json.dumps(seen), "the key is neither in the answer nor told to the model")
        ok("Answer with the number." in seen[-2]["messages"][0]["content"] and {t["function"]["name"] for t in seen[-2]["tools"]} == {"item_stock", "calculator", "notes_find", "notes_add"}, "its instructions and only its tools", seen[-2]["tools"])
        s, r = await call("POST", "/v1/tools/item_stock", {"sku": "A1"}, K["bob"]); ok(s == 404, "the member cannot call the tool directly")
        n = len(project_calls); script[:] = [{"call": "private_one", "args": {"sku": "1"}}, "no"]; await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok(len(project_calls) == n, "a tool of the owner that is not in the agent is not run")
        for extra in ({"use_tools": ["private_one"]}, {"use_tools": "all"}, {"tools": []}, {"profile": "x"}):
            s, r = await call("POST", "/v1/chat/completions", ask(**extra), K["bob"]); ok(s == 400, f"no other tools through {list(extra)[0]}", r)
        s, r = await call("GET", a, key=K["bob"]); ok(s == 200 and "s3cret" not in json.dumps(r) and r["tools"][0]["has_key"] and "calls" not in r and "keys" not in r, "a member sees that there is a key, not which", r)
        s, r = await call("GET", a, key=K["ann"]); c = r["calls"][1:]; ok(r["calls"][0]["ok"] == 0 and len(c) == 1 and (c[0]["account"], c[0]["tool"], c[0]["ok"]) == ("bob", "item_stock", 1), "the owner sees who used which tool", c)

        # roles
        for m, u, b in (("PATCH", a, {"name": "x"}), ("DELETE", a, None), ("PUT", a + "/people/cas", {"role": "user"}), ("POST", a + "/keys", {})):
            s, r = await call(m, u, b, K["bob"]); ok(s == 400, f"a user may not: {m} {u[-8:]}", s, r)
        await call("PUT", a + "/people/cas", {"role": "editor"}, K["ann"])
        s, r = await call("PATCH", a, {"instructions": "Be brief."}, K["cas"]); ok(s == 200 and r["tools"] == base["tools"], "an editor changes the instructions")
        s, r = await call("PATCH", a, {"tools": ["private_one"]}, K["cas"]); ok(s == 400, "but not the tools")
        s, r = await call("PUT", a + "/people/dan", {"role": "owner"}, K["ann"]); ok(s == 400, "one owner")

        # notes
        s, r = await call("POST", a + "/notes", {"text": "Shelf A is counted on Monday"}, K["bob"]); n1 = r["id"]
        s, r = await call("PATCH", f"{a}/notes/{n1}", {"pinned": True}, K["bob"]); ok(s == 400, "a user cannot pin"); s, r = await call("PATCH", f"{a}/notes/{n1}", {"pinned": True}, K["cas"]); ok(s == 200, "an editor can")
        script[:] = [{"call": "notes_add", "args": {"text": "A1 is nearly empty"}}, "Noted."]; s, r = await call("POST", "/v1/chat/completions", ask("note that A1 is nearly empty"), K["bob"]); ok("Shelf A is counted" in seen[-1]["messages"][0]["content"], "pinned notes are in the prompt")
        s, r = await call("GET", a + "/notes?q=empty", key=K["cas"]); ok([(x["text"], x["by"], x["through"]) for x in r["notes"]] == [("A1 is nearly empty", "bob", 1)], "the agent saved a note, in the name of who asked", r); n2 = r["notes"][0]["id"]
        script[:] = [{"call": "notes_find", "args": {"words": "shelf"}}, "Monday."]; s, r = await call("POST", "/v1/chat/completions", ask("when?"), K["cas"]); ok([x["text"] for x in r["tool_runs"][0]["result"]["notes"]] == ["Shelf A is counted on Monday"], "it finds notes", r["tool_runs"])
        s, r = await call("POST", a + "/notes", {"text": "by cas"}, K["cas"]); s, r = await call("DELETE", f"{a}/notes/{r['id']}", key=K["bob"]); ok(s == 400, "not the notes of others"); s, r = await call("DELETE", f"{a}/notes/{n2}", key=K["bob"]); ok(s == 200, "one's own")
        await call("PATCH", a, {"notes": "read"}, K["ann"]); script[:] = [{"call": "notes_add", "args": {"text": "x"}}, "no"]; s, r = await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok("error" in r["tool_runs"][0]["result"], "read only: it cannot write", r["tool_runs"])
        await call("PATCH", a, {"notes": "off"}, K["ann"]); script[:] = ["x"]; await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok("Shelf" not in json.dumps(seen[-1]) and "notes_find" not in json.dumps(seen[-1]), "off: no notes at all")

        # a key for a program: this agent and nothing else
        s, r = await call("POST", a + "/keys", {"label": "night script"}, K["cas"]); pk = r["key"]; script[:] = [{"call": "item_stock", "args": {"sku": "B"}}, "7"]
        s, r = await call("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}]}, pk); ok(s == 200 and r["tool_runs"][0]["name"] == "item_stock", "a program reaches the agent without naming it", r)
        for m, u, b in (("GET", "/v1/webchats", None), ("GET", "/v1/agents", None), ("GET", a, None), ("GET", a + "/notes", None), ("GET", "/v1/me", None), ("POST", "/v1/jobs", {"request": ask()}), ("POST", "/v1/tools/calculator", {"expression": "1"}), ("GET", "/v1/projects", None),
                        ("POST", "/v1/cancel", {"all": True}), ("GET", "/v1/live/abcdefgh", None), ("GET", "/admin/settings", None), ("POST", "/v1/completions", {"prompt": "x"}), ("GET", "/v1/me/keys", None), ("POST", "/admin/unload", {})):
            s, r = await call(m, u, b, pk); ok(s == 401, f"that key opens nothing else: {u}", s, r)
        s, r = await call("POST", "/v1/login", {"key": pk}, None); ok(s == 403, "nor can it sign in", s, r)
        for b in ({"agent": "a_other"}, {"profile": "x"}, {"project": "p"}, {"use_tools": "all"}):
            s, r = await call("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}], **b}, pk); ok(s == 400, f"nor use {list(b)[0]}", r)
        r = await call.raw.post("/v1/chat/completions", content=b"[]", headers={"Authorization": "Bearer " + pk}); ok(r.status_code == 400, "nor send something else", r.text)
        s, r = await call("GET", "/v1/me", key=K["cas"]); s2, ks = await call("GET", a, key=K["cas"]); ok([k["label"] for k in ks["keys"]] == ["night script"], "listed for editors")
        s, r = await call("POST", a + "/keys", {"label": "by the admin"}, "master-key"); ok(s == 404, "an admin is not in it by being admin")
        await call("PUT", a + "/people/cas", {"role": "user"}, K["ann"]); s, r = await call("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}]}, pk); ok(s == 401, "the key stops when its maker is no longer editor", s)

        s, r = await call("POST", "/v1/agents", {"name": "Of the admin", "description": "x"}); s, r2 = await call("POST", f"/v1/agents/{r['id']}/keys", {}); script[:] = ["fine"]
        s, x = await call("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}]}, r2["key"]); ok(s == 200, "a key made by the built-in admin works", x); s, x = await call("GET", "/admin/settings", key=r2["key"]); ok(s == 401, "without any admin rights"); await call("DELETE", f"/v1/agents/{r['id']}")

        # jobs, asking by itself, limits of the caller
        script[:] = [{"call": "item_stock", "args": {"sku": "C"}}, "done"]; s, r = await call("POST", "/v1/jobs", {"request": ask()}, K["bob"]); s, r = await call("GET", f"/v1/jobs/{r['id']}?wait=5", key=K["bob"]); ok(r["status"] == "done" and r["result"]["tool_runs"][0]["result"] == {"stock": 7}, "background jobs", r)
        await call("PUT", "/admin/settings", {"agents": {"depth": 1, "calls": 4, "tokens": 5000}}); script[:] = [{"call": "ask_agent", "args": {"agent": "stock_helper", "message": "A1?"}}, {"call": "item_stock", "args": {"sku": "A1"}}, "7", "It is 7."]
        s, r = await call("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}], "use_tools": ["ask_agent"]}, K["bob"]); ok(r.get("tool_runs") and r["tool_runs"][0]["result"].get("answer") == "7", "the model can ask it in any chat", r)
        s, r = await call("POST", "/v1/chat/completions", ask(model="qwen3.5-4b"), K["bob"]); ok(s == 403, "a member gets no model that is not allowed to them")

        # losing access
        await call("PUT", "/admin/settings", {"tool_hosts": []}); n = len(project_calls); script[:] = ["x"]; await call("POST", "/v1/chat/completions", ask(), K["bob"]); s, r = await call("GET", a, key=K["bob"]); ok(not r["tools"][0]["works"] and len(project_calls) == n, "the admin takes the address away: the agent loses the tool", r["tools"])
        await call("PUT", "/admin/settings", {"tool_hosts": ["127.0.0.1:9999"]}); await call("DELETE", a + "/people/bob", key=K["ann"]); s, r = await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok(s == 400, "taken out: no access any more")
        await call("PATCH", "/admin/accounts/ann", {"disabled": True}); s, r = await call("POST", "/v1/chat/completions", ask(), K["cas"]); ok(s == 400 and "paused" in r["error"]["message"], "owner disabled: paused", r); await call("PATCH", "/admin/accounts/ann", {"disabled": False})
        await call("PUT", a + "/people/cas", {"role": "editor"}, K["ann"]); s, r = await call("DELETE", "/admin/accounts/ann"); s, r = await call("GET", a, key=K["cas"]); ok(s == 200 and r["role"] == "owner" and [t["name"] for t in r["tools"]] == ["calculator"], "owner deleted: an editor takes over, without the old owner's tools", s, r)
        s, r = await call("DELETE", a, key=K["cas"]); ok(not any(A.db().execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("agents", "agent_people", "agent_notes", "agent_calls")), "deleted with everything")
asyncio.run(main()); done()
