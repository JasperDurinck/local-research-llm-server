"""Own tools: the standard tool server (client/llm_tools.py) over real HTTP, importing, choosing: .venv/bin/python tests/test_toolserver.py"""
import asyncio, json, threading, urllib.request
from harness import *
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "examples"))
import tool_server, llm_tools as L
T.httpx = httpx                           # these calls really go out, to this machine
srv = L.server(0, "micro_lab", "demo-key"); PORT = srv.server_port; URL = f"http://127.0.0.1:{PORT}"; threading.Thread(target=srv.serve_forever, daemon=True).start()
HD = {"X-Tool-Key": "demo-key"}


async def main():
    async with server() as call:
        K = {n: (await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None))[1]["key"] for n in ("ann", "bob")}
        ann, bob = (lambda m, p, b=None: call(m, p, b, K["ann"])), (lambda m, p, b=None: call(m, p, b, K["bob"]))
        s, r = await ann("POST", "/v1/tools/_import", {"url": URL, "headers": HD}); ok(s == 400 and "list of tool hosts" in str(r), "an address the admin did not allow is not contacted", r)
        await call("PUT", "/admin/settings", {"tool_hosts": [f"127.0.0.1:{PORT}"]})
        s, r = await ann("POST", "/v1/tools/_import", {"url": URL}); ok(s == 400 and "X-Tool-Key" in str(r), "without its key the server refuses", r)
        s, r = await ann("POST", "/v1/tools/_import", {"url": URL + "/", "headers": HD}); ok(s == 200 and r["added"] == ["mic_lookup", "add_note"], "all tools are added", r)
        s, r = await ann("GET", "/v1/tools/mic_lookup"); ok(r["headers"] == {"X-Tool-Key": "***"} and r["set"] == "micro_lab" and r["read_only"], "the key is not shown again", r)
        s, r = await ann("POST", "/v1/tools/mic_lookup", {"strain": "kp-014", "antibiotic": "cefepime"}); ok(s == 200 and r["mic_mg_l"] == 8.0, "a call arrives and answers", r)
        s, r = await ann("POST", "/v1/tools/mic_lookup", {"strain": "XX", "antibiotic": "cefepime"}); ok(s == 400 and r["error"].startswith("no MIC for XX"), "an error text for the model", r)
        s, r = await ann("POST", "/v1/tools/add_note", {"text": "hello"}); ok(r == {"result": "saved"}, "plain values are wrapped", r)
        s, r = await ann("POST", "/v1/tools/_import", {"url": URL}); ok(s == 200 and r["updated"] == ["mic_lookup", "add_note"], "updating needs no key again", r)
        ok((await bob("GET", "/v1/tools/mic_lookup"))[0] == 404 and "mic_lookup" not in str((await bob("GET", "/v1/me/tools"))[1]), "only for the account that added it")
        # editing keeps the hidden key, but never sends it to another address
        s, d = await ann("GET", "/v1/tools/mic_lookup"); d.pop("name"); s, r = await ann("PUT", "/v1/tools/mic_lookup", {**d, "description": "MIC of a strain"}); s, r = await ann("POST", "/v1/tools/mic_lookup", {"strain": "KP-014", "antibiotic": "cefepime"}); ok(s == 200, "edited, the key is still there", r)
        await call("PUT", "/admin/settings", {"tool_hosts": [f"127.0.0.1:{PORT}", "127.0.0.1:9"]}); s, r = await ann("PUT", "/v1/tools/mic_lookup", {**d, "url": "http://127.0.0.1:9/x"}); ok(s == 400 and "again" in str(r), "not for another address", r)
        s, r = await ann("POST", "/v1/tools/_import", {"url": URL, "shared": True}); ok(s == 400, "only an admin shares")
        # bad servers
        good = dict(L.TOOLS); bad = lambda **kw: {"x": (lambda: 1, {"name": "x", "description": "d", "parameters": {}, "read_only": True, "required": [], **kw})}
        for kw, why in (({"name": "calculator"}, "a built-in name"), ({"name": "../a"}, "a strange name"), ({"parameters": {"a": {"type": "object"}}}, "a strange type"), ({"url": "http://127.0.0.1:9434"}, "an address of its own"), ({"description": "x" * 601}, "a long description")):
            L.TOOLS.clear(); L.TOOLS.update(bad(**kw)); s, r = await ann("POST", "/v1/tools/_import", {"url": URL}); ok(s == 400, f"refused: {why}", r)
        L.TOOLS.clear(); L.TOOLS.update({"mic_lookup": good["mic_lookup"]}); s, r = await ann("POST", "/v1/tools/_import", {"url": URL}); ok(r["removed"] == ["add_note"], "a tool that is gone is removed", r); L.TOOLS.update(good); await ann("POST", "/v1/tools/_import", {"url": URL})

        # choosing
        s, c = await ann("GET", "/v1/me/tools"); on = {t["name"]: t["on"] for t in c["tools"]}; ok(c["when"] == "auto" and on["calculator"] and on["mic_lookup"] and not on["add_note"], "what only reads is on at the start", on)
        async def given(text, who="ann", **kw):
            seen.clear(); s, r = await call("POST", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": text}], "use_tools": "mine", **kw}, K[who]); return [t["function"]["name"] for t in seen[0].get("tools", [])] if s == 200 else r
        ok(await given("What is the MIC of strain KP-014 for cefepime?") == ["mic_lookup"], "the own tool is found when needed", seen and seen[0].get("tools")); ok(await given("What is ESI?") == [], "a plain question gets none"); ok(await given("what is 12*13") == ["calculator"], "the calculator too")
        s, c = await ann("PUT", "/v1/me/tools", {"tools": {"calculator": False}}); ok(await given("what is 12*13") == [], "switched off is off"); ok(await given("what is 12*13", "bob") == ["calculator"], "but not for others")
        await ann("PUT", "/v1/me/tools", {"tools": {"add_note": True}}); ok(await given("What is ESI?") == ["add_note"], "what changes things is there once it is ticked", await given("What is ESI?"))
        await ann("PUT", "/v1/me/tools", {"when": "always", "tools": {t["name"]: t["name"] in ("weather", "mic_lookup") for t in c["tools"]}}); ok(sorted(await given("What is ESI?")) == ["mic_lookup", "weather"], "always: exactly what is ticked")
        await ann("PUT", "/v1/me/tools", {"when": "off"}); ok(await given("what is the MIC of strain KP-014") == [], "off")
        for b in ({"when": "sometimes"}, {"tools": {"nope": True}}, {"tools": {"weather": 1}}, {"x": 1}): s, r = await ann("PUT", "/v1/me/tools", b); ok(s == 400, f"refused: {b}")
        await call("PUT", "/admin/settings", {"tiers": {"member": {"tools": ["math"]}}}); s, c = await bob("GET", "/v1/me/tools"); ok({t["set"] for t in c["tools"]} == {"math"}, "only what the group may use"); ok(await given("will it rain in Ghent", "bob") == [], "also in a chat"); await call("PUT", "/admin/settings", {"tiers": {"member": {}}, "chat_tools": ""}); s, c = await bob("GET", "/v1/me/tools"); ok(c["when"] == "off", "the admin's start value")
        # the model calls it
        await ann("PUT", "/v1/me/tools", {"when": "auto", "tools": {"add_note": False, "mic_lookup": True}}); script[:] = [{"call": "mic_lookup", "args": {"strain": "KP-014", "antibiotic": "meropenem"}}, "It is 0.12 mg/L."]
        s, r = await ann("POST", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": "MIC of strain KP-014 for meropenem?"}], "use_tools": "mine"}); ok(r["tool_runs"][0]["result"]["mic_mg_l"] == .12 and r["choices"][0]["message"]["content"] == "It is 0.12 mg/L.", "from question to answer through the connector", r)
        s, r = await ann("PUT", "/v1/profiles/lab", {"agent": True, "description": "Knows MICs", "use_tools": ["mic_lookup"]}); s, c = await ann("GET", "/v1/me/tools"); ok(s == 200 and any(t["name"] == "ask_agent" and not t["on"] for t in c["tools"]), "agents appear as a tool, off at the start")
        for t in ("", "/tasks", "/tools"): s, r = await ann("GET", "/v1/help" + t); ok(s == 200 and len(r) > 1000, f"guide{t}")
asyncio.run(main()); srv.shutdown(); done()
