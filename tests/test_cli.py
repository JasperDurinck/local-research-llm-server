"""The page Command line: who may use it, what it lets through, the words, undo, and what the text for an assistant holds. .venv/bin/python tests/test_cli.py"""
import asyncio, json, re, subprocess
from harness import *

ROOT, K_ = Path(__file__).resolve().parent.parent, G.Cli.K
sys.path.insert(0, str(ROOT / "client")); import llmctl


async def main():
    async with server() as call:
        K = {}
        for n in ("ann", "bob"):
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None); K[n] = r["key"]
        chk = lambda l, who="ann": call("POST", "/v1/cli/check", {"calls": [dict(zip("mpb", x)) if len(x) == 3 else dict(zip("mp", x)) for x in l]}, K.get(who, who))
        run = lambda m, p, b=None, who="ann", **k: call("POST", "/v1/cli/run", {"m": m, "p": p, **({"b": b} if b is not None else {}), **k}, K.get(who, who))

        # who
        for m, u, b in (("GET", "/v1/cli/guide", None), ("POST", "/v1/cli/check", {"calls": []}), ("POST", "/v1/cli/run", {"m": "GET", "p": "/v1/me"})):
            s, r = await call(m, u, b, K["ann"]); ok(s == 403, f"closed at first: {u}", s)
        s, r = await call("GET", "/v1/me", key=K["ann"]); ok(r["cli"] is None, "and not on the page"); s, r = await call("GET", "/v1/cli/guide"); ok(s == 200 and "PUT /admin/machine" in r and "POST /v1/agents" in r, "an admin always has it, with the admin commands")
        await call("PUT", "/admin/settings", {"cli": {"enabled": True}}); s, r = await call("GET", "/v1/me", key=K["ann"]); ok(list(r["cli"]["words"]) == list(K_.AREAS), "opened by the admin")
        for bad in ({"x": 1}, {"enabled": 1}, {"areas": ["all"]}, {"source": "http://x"}, {"source": "https://x/ y"}): s, r = await call("PUT", "/admin/settings", {"cli": bad}); ok(s == 400, f"refused: {bad}")

        # run, $id, undo
        s, r = await run("POST", "/v1/agents", {"name": "Note checker", "description": "Checks notes", "instructions": "Be short."}); aid = r["id"]; ok(s == 200 and r["status"] == 200 and r["undo"] == {"m": "DELETE", "p": f"/v1/agents/{aid}"}, "an agent is made, with its undo", r)
        s, r = await run("POST", "/v1/agents/$id/memory", {"text": "Wants mg/L."}, id=aid); ok(r["status"] == 200 and r["undo"]["p"].startswith(f"/v1/agents/{aid}/memory/"), "$id stands for it", r); ok(r["id"] is None, "after a memory or note, $id still means the agent", r); s, r = await run("GET", "/v1/agents/$id"); ok(s == 400 and "$id" in str(r), "without one: said so"); s, r = await run("GET", "/v1/agents/$id", id="../x"); ok(s == 400, "an id is only an id")
        s, r = await chk([("PATCH", f"/v1/agents/{aid}", {"instructions": "Be very short.", "name": "Note checker"}), ("DELETE", f"/v1/agents/{aid}"), ("PUT", f"/v1/agents/{aid}/people/bob", {"role": "user"}), ("POST", "/v1/agents/$id/notes", {"text": "x"})]); c = r["calls"]
        ok(c[0]["words"] == "Change the agent “Note checker”" and c[0]["changes"] == ['instructions: "Be short." -> "Be very short."'], "in words, and only what really changes", c[0]); ok([x["kind"] for x in c] == ["change", "delete", "share", "share"] and "bob" in c[2]["words"] and not any(x["no"] for x in c), "deleting and giving access stand out", c)
        s, r2 = await chk([("POST", "/v1/agents", {"name": "X", "description": "d", "instructions": "line 1\nline 2"})]); ok(r2["calls"][0]["changes"] == ["name: X", "description: d", "instructions: line 1\nline 2"], "something new: all that is in it is shown", r2)
        s, r = await call("GET", f"/v1/agents/{aid}", key=K["ann"]); ok(r["instructions"] == "Be short.", "checking changes nothing"); s, r = await run("PATCH", f"/v1/agents/{aid}", {"instructions": "New."}); u = r["undo"]; ok(u == {"m": "PATCH", "p": f"/v1/agents/{aid}", "b": {"instructions": "Be short."}}, "undo of a change", u); await run(u["m"], u["p"], u["b"]); s, r = await call("GET", f"/v1/agents/{aid}", key=K["ann"]); ok(r["instructions"] == "Be short.", "puts it back")
        s, r = await run("PUT", "/v1/me/tools", {"tools": {"weather": False}}); ok(r["undo"]["b"] == {"tools": {"weather": True}}, "also for the choice of tools", r); s, r = await run("PUT", "/v1/me/limit", {"tokens_per_day": 5000}); ok(r["undo"]["b"] == {"tokens_per_day": 0}, "and the own limit", r)
        s, r = await run("PUT", "/v1/tasks/grade", {"instructions": "Grade it."}); ok(r["undo"] == {"m": "DELETE", "p": "/v1/tasks/grade"}, "something new: undo deletes it", r); s, r = await run("PUT", "/v1/tasks/grade", {"instructions": "Other."}); s, r2 = await run(**{"m": r["undo"]["m"], "p": r["undo"]["p"], "b": r["undo"]["b"]}); ok(r2["status"] == 200 and (await call("GET", "/v1/tasks/grade", key=K["ann"]))[1]["instructions"] == "Grade it.", "something replaced: undo puts the old one back", r, r2)

        # tools keep their key, and nobody can send it elsewhere
        await call("PUT", "/admin/settings", {"tool_hosts": ["127.0.0.1:9999", "127.0.0.1:9998"]}); tool = {"description": "Stock", "url": "http://127.0.0.1:9999/i/{sku}", "parameters": {"sku": {"type": "string"}}}
        await call("PUT", "/v1/tools/stock", {**tool, "headers": {"X-Key": "s3cret-db-key"}}, K["ann"]); s, r = await run("PUT", "/v1/tools/stock", {**tool, "description": "Stock of an item"}); ok(r["status"] == 200 and "s3cret" not in json.dumps(r) and A.item_get("ann", "tool", "stock")["headers"] == {"X-Key": "s3cret-db-key"}, "a changed tool keeps its key, which is not shown", r)
        s, r = await run("PUT", "/v1/tools/stock", {**tool, "url": "http://127.0.0.1:9998/i/{sku}"}); ok(r["status"] == 400 and A.item_get("ann", "tool", "stock")["url"] == tool["url"], "not for another address", r); s, r = await chk([("PUT", "/v1/tools/stock", {**tool, "url": "http://127.0.0.1:9998/i/{sku}"})]); ok("9998" in r["calls"][0]["words"] and r["calls"][0]["kind"] == "share", "and the address is shown before", r)

        # what a pasted text cannot do
        n = len(A.key_list("ann"))
        for m, p, b in (("POST", "/v1/me/keys", {"label": "x"}), ("GET", "/v1/me/keys", None), ("POST", "/v1/me/password", {"new": "x"}), ("POST", "/v1/me/rotate", {}), ("GET", "/v1/webchats", None), ("PUT", "/v1/webchats/c/people/bob", {}), ("GET", "/v1/requests", None), ("POST", f"/v1/agents/{aid}/keys", {}),
                        ("GET", "/admin/accounts", None), ("PUT", "/admin/settings", {"registration": "open"}), ("POST", "/v1/tools/_import", {"url": "http://127.0.0.1:9999"}), ("PUT", "/v1/tools/x", {**tool, "headers": {"A": "b"}}), ("POST", f"/v1/agents/{aid}/notes", {"text": "key sk-" + "a1B2" * 8}), ("GET", "/v1/attachments", None),
                        ("POST", "/v1/logout", {}), ("DELETE", "/v1/me/limit?x=1", {}), ("POST", "/v1/chat/completions", {}), ("POST", "/v1/tasks/grade/run", {"inputs": [1] * 21})):
            s, r = await run(m, p, b); s2, r2 = await chk([(m, p, b)]); ok(s == 403 and r2["calls"][0]["no"], f"not possible: {m} {p}", s, r2)
        for p in ("http://evil.test/v1/me", "/v1/../admin/state", "/v1//me", "/etc/passwd", "/v1/cli/run", "/v1/me\nX: y", "/v1/agents/%2e%2e/x"): s, r = await run("GET", p); ok(s in (400, 403), f"no path: {p!r}", s, r)
        ok(len(A.key_list("ann")) == n, "no key was made"); s, r = await run("DELETE", f"/v1/agents/{aid}", who="bob"); ok(r["status"] == 404, "nobody reaches the things of someone else", r); s, r = await chk([("DELETE", f"/v1/agents/{aid}")], "bob"); ok("not yours" in r["calls"][0]["no"] and "Note checker" not in str(r), "and is told nothing about them", r)
        s, k = await call("POST", f"/v1/agents/{aid}/keys", {"label": "x"}, K["ann"]); s, r = await run("GET", "/v1/me", who=k["key"]); ok(s == 401, "a key of an agent opens no command line", s)

        # areas and groups
        await call("PUT", "/admin/settings", {"cli": {"areas": ["look", "agents"]}}); s, r = await run("PUT", "/v1/me/limit", {"tokens_per_day": 1}); s2, g = await call("GET", "/v1/cli/guide", key=K["ann"]); ok(s == 403 and "PUT /v1/me/limit" not in g and "POST /v1/agents`" in g, "only the areas the admin chose, also in the guide", s)
        await call("PUT", "/admin/settings", {"cli": {"areas": list(K_.AREAS)}, "tiers": {"member": {}, "new": {"cli": []}, "some": {"cli": ["look"]}}}); await call("PATCH", "/admin/accounts/bob", {"tier": "new"}); s, r = await run("GET", "/v1/me", who="bob"); ok(s == 403 and (await call("GET", "/v1/me", key=K["bob"]))[1]["cli"] is None, "a group without it")
        await call("PATCH", "/admin/accounts/bob", {"tier": "some"}); s, r = await run("GET", "/v1/models", who="bob"); s2, r2 = await run("POST", "/v1/agents", {"name": "x", "description": "x"}, "bob"); ok(s == 200 and s2 == 403, "a group with less"); s, r = await call("PUT", "/admin/settings", {"tiers": {"member": {"cli": ["x"]}, "new": {}, "some": {}}}); ok(s == 400, "unknown area refused")

        # the text for an assistant
        await call("PUT", f"/v1/agents/{aid}/people/bob", {"role": "user"}, K["ann"]); await call("PUT", "/v1/webchats/c1", {"title": "private title", "messages": [{"role": "user", "content": "secret chat"}]}, K["ann"]); await call("POST", "/v1/projects", {"name": "Spectra"}, K["ann"])
        s, g = await call("GET", "/v1/cli/guide", key=K["ann"]); ok("Note checker" in g and aid in g and "Be short." in g and "Spectra" in g and "`stock`" in g, "it holds what there is", g[-1500:]); ok(not any(x in g for x in ("s3cret", "secret chat", "private title", "bob", "name: ann", "9999", "Wants mg/L", "/admin/machine", K["ann"])) and not re.search(r"\bann\b", g), "no keys, chats, people, addresses, memory", [x for x in ("s3cret", "secret chat", "private title", "bob", "name: ann", "9999", "Wants mg/L", "/admin/machine") if x in g])
        s, g = await call("GET", "/v1/cli/guide?with=memory", key=K["ann"]); ok("Wants mg/L" in g and "Be short." not in g, "memory only when asked for"); await call("PUT", "/admin/settings", {"cli": {"context": False, "source": "https://github.com/x/y"}}); s, g = await call("GET", "/v1/cli/guide?with=agents,memory", key=K["ann"]); ok("Note checker" not in g.split("## Commands")[1] and "Wants mg/L" not in g and "https://github.com/x/y" in g, "or only the guide, if the admin wants that")

        # for an admin
        s, r = await chk([("PUT", "/admin/settings", {"max_requests": 9}), ("PUT", "/admin/machine", {"THREADS": 3}), ("PATCH", "/admin/accounts/bob", {"role": "admin"})], "master-key"); c = r["calls"]; ok(c[0]["changes"] == ["max_requests: 4 -> 9"] and c[1]["changes"] and c[2]["words"] == "Change account bob" and c[2]["changes"] == ['role: "user" -> "admin"'], "admin commands in words too", c)
        s, r = await run("PUT", "/admin/settings", {"max_requests": 9}, "master-key"); u = r["undo"]; ok(A.settings()["max_requests"] == 9 and u["b"] == {"max_requests": 4}, "with undo", r); s, r = await call("GET", "/admin/log"); ok(r["log"][0]["what"] == "changed settings" and "4 -> 9" in r["log"][0]["details"], "and in the admin log"); s, r = await run("GET", "/v1/cli/guide", who="master-key"); ok(s == 400, "not itself")

        # the guide, the docs and the two parsers
        ok((ROOT / "docs/CLI.md").read_text() == subprocess.run([sys.executable, "gateway/commands.py"], cwd=ROOT, capture_output=True, text=True).stdout, "docs/CLI.md is up to date (python3 gateway/commands.py > docs/CLI.md)")
        routes = {re.sub(r"\{\w+(:\w+)?\}", "{}", r.path): r.methods for r in G.app.routes if hasattr(r, "methods")}; miss = [c for _, c, *_ in K_.LIST if not any(re.sub(r"\{\w+(:\w+)?\}", "{}", c.split()[1]) == re.sub(r"\{\w+(:\w+)?\}", "{}", r.path) and c.split()[0] in (r.methods or ()) for r in G.app.routes if hasattr(r, "path"))]; ok(not miss, "every command exists", miss)
        answer = 'Sure! I will make an agent for you.\n\nPOST is the method we use.\n\n```\n# first the agent\nPOST /v1/agents {\n  "name": "A", "description": "b"\n}\nPOST /v1/agents/$id/memory {"text": "x"}\n```\n\nAfter this you have an agent. Get back to me!'
        py = llmctl.parse(answer); ok([c[:2] for c in py] == [("POST", "/v1/agents"), ("POST", "/v1/agents/$id/memory")], "a whole answer can be pasted, with the words around it", py)
        js = (ROOT / "web/console.js").read_text().split("(async()=>{const me")[0] + "\nconsole.log(JSON.stringify(parseCalls(JSON.parse(require('fs').readFileSync(0))).map(c=>[c.m,c.p,c.b??null])))"; r = subprocess.run(["node", "-e", js], input=json.dumps(answer), capture_output=True, text=True); ok(r.returncode == 0 and json.loads(r.stdout) == [list(c) for c in py], "the page reads it the same way", r.stderr[-300:])
        ex = re.search(r"\*\*Example\*\*\s+```\n(.*?)```", K_.RULES, re.S)[1]; last = None
        for m, p, b in llmctl.parse(ex): s, r = await run(m, p, b, **({"id": last} if last else {})); last = r.get("id") or last; ok(s == 200 and r["status"] == 200, f"the example in the guide works: {m} {p}", r)
    done()

asyncio.run(main())
