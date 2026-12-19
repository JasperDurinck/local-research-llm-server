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
        ok("Answer with the number." in seen[-2]["messages"][0]["content"] and {t["function"]["name"] for t in seen[-2]["tools"]} == {"item_stock", "calculator", "remember", "forget", "notes_add"}, "its instructions and only its tools", seen[-2]["tools"])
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

        # memory: private per person
        mem = lambda who: call("GET", a + "/memory", key=K[who]); save = lambda t, **k: {"call": "remember", "args": {"text": t, **k}}; sys_ = lambda: seen[-1]["messages"][0]["content"]
        script[:] = [save("Wants mg/L."), "Noted."]; s, r = await call("POST", "/v1/chat/completions", ask("always mg/L please"), K["bob"]); ok(r["tool_runs"][0]["result"] == {"remembered": "Wants mg/L."}, "it can save something", r)
        ok("Your name is Stock helper" in sys_() and "remember" in sys_(), "it knows who it is and how to remember"); script[:] = ["hi"]; await call("POST", "/v1/chat/completions", ask("hi"), K["bob"]); ok("Wants mg/L." in sys_(), "the next chat knows it", sys_())
        for w in ("ann", "cas"):
            script[:] = ["hi"]; await call("POST", "/v1/chat/completions", ask("hi"), K[w]); s, r = await mem(w); ok("mg/L" not in sys_() and r["memory"] == [], f"{w} and the owner do not", r) if w == "ann" else ok("mg/L" not in sys_() and r["memory"] == [], "nor do other members", r)
        s, r = await mem("dan"); ok(s == 404, "outsiders: 404"); s, r = await mem("bob"); m1 = r["memory"][0]; s, r = await call("DELETE", f"{a}/memory/{m1['id']}", key=K["ann"]); ok(s == 404 and len((await mem("bob"))[1]["memory"]) == 1, "nobody can delete it for you", s)
        s, x = await call("GET", a, key=K["ann"]); ok("mg/L" not in json.dumps(x), "the owner sees nothing of it")
        script[:] = [save("Wants g/L now.", replaces=m1["id"]), "ok"]; await call("POST", "/v1/chat/completions", ask(), K["bob"]); s, r = await mem("bob"); ok([m["text"] for m in r["memory"]] == ["Wants g/L now."], "a correction replaces the old one", r)
        for t in ("Plate 12 of the long series in the Ghent lab still has to be measured again by Bob", "Plate 13 of the long series in the Ghent lab still has to be measured again by Bob", "plate 13 of the long series in the Ghent lab still has to be measured again by bob."): await call("POST", a + "/memory", {"text": t}, K["bob"])
        s, r = await mem("bob"); ok(len(r["memory"]) == 3, "the same thing twice is kept once, another number is another thing", r)
        since = r["memory"][-1]["created"]; await call("POST", a + "/memory", {"text": "Later news."}, K["bob"]); script[:] = ["x"]; await call("POST", "/v1/chat/completions", ask(memory_until=since + .0001), K["bob"]); ok("Plate 13" in sys_() or "plate 13" in sys_() and "Later news" not in sys_(), "during a chat its start stays the same, so the cache works", sys_()); ok("Later news" not in sys_(), "what was added later is not there")
        script[:] = [{"call": "forget", "args": {"number": m1["id"]}}, "ok"]; s, r = await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok("error" in r["tool_runs"][0]["result"], "forgetting something that is gone: said so"); s, r = await mem("bob"); n0 = len(r["memory"]); script[:] = [{"call": "forget", "args": {"number": r["memory"][0]["id"]}}, "ok"]; await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok(len((await mem("bob"))[1]["memory"]) == n0 - 1, "it can forget")
        script[:] = ["x"]; await call("POST", "/v1/chat/completions", ask(memory=False), K["bob"]); ok("Later news" not in sys_() and not any(t["function"]["name"] == "remember" for t in seen[-1]["tools"]), "left out on request, as in a shared chat"); s, r = await call("POST", "/v1/chat/completions", ask(memory="no"), K["bob"]); ok(s == 400, "only true or false")
        s, pk2 = await call("POST", a + "/keys", {"label": "x"}, K["ann"]); await call("POST", a + "/memory", {"text": "Private to Ann."}, K["ann"]); script[:] = ["x"]; b = ask(); b.pop("agent"); await call("POST", "/v1/chat/completions", b, pk2["key"]); ok("Private to Ann" not in sys_(), "a key for programs does not open the memory of its maker", sys_())
        script[:] = ["{}"]; await call("POST", "/v1/chat/completions", ask(response_format={"type": "json_object"}), K["bob"]); ok("Later news" in sys_() and "save it with the tool" not in sys_(), "a fixed format: it knows, but is not told to save")
        await call("DELETE", a + "/memory", {}, K["bob"]); await call("POST", a + "/memory", {"text": "Uses a cutoff of 2.0 for the quality score."}, K["bob"]); await call("POST", a + "/memory", {"text": "Works in the Ghent lab."}, K["bob"]); script[:] = [save("The quality score cutoff is 1.9 from today."), "ok"]; s, r = await call("POST", "/v1/chat/completions", ask(), K["bob"]); x = r["tool_runs"][0]["result"]; ok("2.0" in x.get("also_in_memory", "") and "forget" in x["check"], "an older one on the same subject is pointed out", x)
        script[:] = [save("Has a dog named Rex."), "ok"]; s, r = await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok("check" not in r["tool_runs"][0]["result"], "but nothing that is not alike", r["tool_runs"])
        for t in ("", "x" * 301, 5): s, r = await call("POST", a + "/memory", {"text": t}, K["bob"]); ok(s == 400, "refused: " + repr(t)[:9])
        for i in range(30): await call("POST", a + "/memory", {"text": f"Number {i} " + "long " * 50}, K["bob"])
        s, r = await mem("bob"); ok(sum(len(m["text"]) for m in r["memory"]) <= 4000 and r["memory"][-1]["text"].startswith("Number 29"), "full: the oldest goes", len(r["memory"])); await call("DELETE", a + "/memory", {}, K["bob"]); ok((await mem("bob"))[1]["memory"] == [] and len((await mem("ann"))[1]["memory"]) == 1, "forget everything: only mine")
        # shortening
        old = [{"role": "user", "content": "our cutoff is 2.0"}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "and now?"}, {"role": "assistant", "content": "x"}]
        script[:] = [save("The cutoff is 2.0."), "done", "Summary: cutoff 2.0."]; s, r = await call("POST", "/v1/compact", {"messages": old, "keep": 0, "agent": aid}, K["bob"]); ok(s == 200 and r["remembered"] == ["The cutoff is 2.0."] and r["summary"].startswith("Summary") and (await mem("bob"))[1]["memory"][0]["text"] == "The cutoff is 2.0.", "before a chat is shortened it saves what matters", r)
        script[:] = ["Summary."]; s, r = await call("POST", "/v1/compact", {"messages": old, "keep": 0, "agent": aid, "memory": False}, K["bob"]); ok(s == 200 and "remembered" not in r, "not in a shared chat", r); s, r = await call("POST", "/v1/compact", {"messages": old, "agent": aid}, K["dan"]); ok(s == 400, "nor by an outsider")
        # what the admin switches off
        await call("PUT", "/admin/settings", {"agent_can": {"memory": False}}); script[:] = ["x"]; await call("POST", "/v1/chat/completions", ask(), K["bob"]); s, r = await mem("bob"); ok("2.0" not in sys_() and not r["on"] and len(r["memory"]) == 1, "memory off: not used, but you can still see and delete it", r); s, r = await call("POST", a + "/memory", {"text": "x"}, K["bob"]); ok(s == 400, "nor added to")
        await call("PUT", "/admin/settings", {"agent_can": {"notes": False, "share": False, "keys": False}}); script[:] = ["x"]; await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok(not any(t["function"]["name"].startswith("notes") for t in seen[-1].get("tools", [])), "notes off"); s, r = await call("PUT", a + "/people/dan", {"role": "user"}, K["ann"]); s2, r2 = await call("POST", a + "/keys", {}, K["ann"]); s3, r3 = await call("POST", a + "/notes", {"text": "x"}, K["ann"]); s4, r4 = await call("POST", "/v1/chat/completions", b, pk2["key"]); ok([s, s2, s3, s4] == [400] * 4, "inviting, keys and notes off", r, r2, r3, r4)
        s, r = await call("PUT", "/admin/settings", {"agent_can": {"fly": True}}); ok(s == 400, "unknown ability refused"); await call("PUT", "/admin/settings", {"agent_can": {k: True for k in ("memory", "notes", "share", "keys")}})

        # losing access
        await call("PUT", "/admin/settings", {"tool_hosts": []}); n = len(project_calls); script[:] = ["x"]; await call("POST", "/v1/chat/completions", ask(), K["bob"]); s, r = await call("GET", a, key=K["bob"]); ok(not r["tools"][0]["works"] and len(project_calls) == n, "the admin takes the address away: the agent loses the tool", r["tools"])
        await call("PUT", "/admin/settings", {"tool_hosts": ["127.0.0.1:9999"]}); await call("DELETE", a + "/people/bob", key=K["ann"]); s, r = await call("POST", "/v1/chat/completions", ask(), K["bob"]); ok(s == 400, "taken out: no access any more")
        await call("PATCH", "/admin/accounts/ann", {"disabled": True}); s, r = await call("POST", "/v1/chat/completions", ask(), K["cas"]); ok(s == 400 and "paused" in r["error"]["message"], "owner disabled: paused", r); await call("PATCH", "/admin/accounts/ann", {"disabled": False})
        await call("PUT", a + "/people/cas", {"role": "editor"}, K["ann"]); s, r = await call("DELETE", "/admin/accounts/ann"); s, r = await call("GET", a, key=K["cas"]); ok(s == 200 and r["role"] == "owner" and [t["name"] for t in r["tools"]] == ["calculator"], "owner deleted: an editor takes over, without the old owner's tools", s, r)
        s, r = await call("DELETE", a, key=K["cas"]); ok(not any(A.db().execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("agents", "agent_people", "agent_notes", "agent_calls", "agent_memory")), "deleted with everything")
asyncio.run(main()); done()
