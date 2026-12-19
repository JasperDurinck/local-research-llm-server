"""Rules at the first use: nothing works before someone agreed; versions, programs, what is kept. And the tour. .venv/bin/python tests/test_welcome.py"""
import asyncio, json
from harness import *


async def main():
    async with server() as call:
        s, r = await call("POST", "/v1/register", {"name": "ann", "token": A.registration_token(), "password": "a long password"}, None); K = r["key"]; c = call.raw; W = {"x-llm-web": "1"}
        async def web(m, p, b=None):
            r = await c.request(m, p, json=b, headers=W)
            try: return r.status_code, r.json()
            except ValueError: return r.status_code, r.text
        s, r = await web("POST", "/v1/login", {"name": "ann", "password": "a long password"}); ok(s == 200, "signed in on the page", r); s, r = await web("GET", "/v1/agents"); s2, me = await web("GET", "/v1/me"); ok(s == 200 and me["terms"] == {"on": False, "ask": False} and me["tour"], "off at first; the tour is offered", me.get("terms"))
        s, r = await web("POST", "/v1/terms", {"id": "x"}); ok(s == 400, "nothing to agree to then")
        for bad in ({"x": 1}, {"enabled": 1}, {"title": "a\nb"}, {"text": "x" * 10001}, {"version": 0}, {"again": "yes"}): s, r = await call("PUT", "/admin/settings", {"terms": bad}); ok(s == 400, f"refused: {str(bad)[:30]}")
        await call("PUT", "/admin/settings", {"terms": {"enabled": True}}); s, me = await web("GET", "/v1/me"); ok(me["terms"] == {"on": True, "ask": True}, "switched on: ann has to agree")
        for m, p in (("GET", "/v1/agents"), ("POST", "/v1/chat/completions"), ("GET", "/v1/webchats"), ("GET", "/admin/state"), ("POST", "/v1/me/keys"), ("GET", "/stats"), ("PUT", "/v1/me/tour"), ("GET", "/v1/models")):
            s, r = await web(m, p, None if m == "GET" else {"messages": [{"role": "user", "content": "x"}]}); ok(s == 403 and r["error"]["type"] == "terms", f"nothing works before: {m} {p}", s, r)
        ok(not seen, "nothing reached a model"); r = await c.get("/chat"); ok(r.status_code == 200, "the page itself opens, to show them"); s, r = await call("GET", "/v1/agents", key=K); ok(s == 200, "a program with a key goes on"); s, r = await call("GET", "/admin/state"); ok(s == 200, "the master key is never stopped")
        await call("PUT", "/admin/settings", {"terms": {"programs": True}}); s, r = await call("GET", "/v1/agents", key=K); s2, r2 = await call("GET", "/v1/agents", None, None, **{"x-api-key": K}); ok(s == 403 and s2 == 403, "unless the admin wants that too", s, s2); s, r = await call("GET", "/admin/state"); ok(s == 200, "the master key still works")
        s, t = await web("GET", "/v1/terms"); ok("own judgement" in t["text"] and "stays on this server" in t["text"] and "unless that has been approved" in t["text"] and t["agreed"] is None, "the standard text", t)
        ok("The chat asks you before" in t["text"] and "{way}" not in t["text"], "it says that the chat asks"); await call("PUT", "/admin/settings", {"tool_approval": "off", "checks": [{"name": "c", "url": "http://10.0.0.9:5/x"}]}); s, t2 = await web("GET", "/v1/terms"); ok("The chat asks you" not in t2["text"] and "check by the admin" in t2["text"], "but only what is true here", t2["text"]); await call("PUT", "/admin/settings", {"tool_approval": "first", "checks": []})
        await call("PUT", "/admin/settings", {"terms": {"text": "Be careful.\n- Check it."}}); s, r = await web("POST", "/v1/terms", {"id": t["id"]}); ok(s == 409, "changed while reading: read again"); s, t = await web("GET", "/v1/terms"); s, r = await web("POST", "/v1/terms", {"id": t["id"]}); ok(s == 200 and not r["ask"] and r["agreed"], "agreed", r)
        s, r = await web("GET", "/v1/agents"); s2, r2 = await call("GET", "/v1/agents", key=K); ok(s == 200 and s2 == 200, "then everything works, the key too")
        await call("PUT", "/admin/settings", {"terms": {"text": "Be careful!\n- Check it."}}); s, r = await web("GET", "/v1/agents"); ok(s == 200, "a small correction does not ask again"); await call("PUT", "/admin/settings", {"terms": {"again": True}}); s, r = await web("GET", "/v1/agents"); ok(s == 403 and A.settings()["terms"]["version"] == 2 and "again" not in A.settings()["terms"], "a new version does")
        s, r = await call("GET", "/admin/terms"); p = next(x for x in r["people"] if x["account"] == "ann"); ok(not p["ok"] and p["version"] == 1 and r["texts"][p["text"]]["text"] == "Be careful.\n- Check it.", "the admin sees who agreed to what, word for word", r); s, r = await call("GET", "/admin/terms", key=K); ok(s == 403, "only an admin")
        s, r = await call("GET", "/admin/help?setup=1"); ok("Be careful" not in r, "not in the text for an assistant"); s, r = await call("GET", "/admin/manifest"); ok("Be careful" in r, "but in the setup file"); s, r = await call("POST", "/admin/manifest", {"toml": r, "dry_run": True}); ok(s == 200 and not any("terms" in x for x in r["changes"]), "which can be applied again", r)
        s, t = await web("GET", "/v1/terms"); await web("POST", "/v1/terms", {"id": t["id"]}); s, r = await web("PUT", "/v1/me/tour", {"done": True}); s, me = await web("GET", "/v1/me"); ok(me["tour"] is False, "the tour is not offered twice"); await call("POST", "/admin/accounts", {"name": "bob"}); await call("PUT", "/admin/settings", {"tour": False, "terms": {"enabled": False}}); ok(not G.Welcome.offer_tour({"name": "bob"}), "or never, if the admin does not want it")
        await call("DELETE", "/admin/accounts/ann", {}); ok(A.item_get("ann", "terms", "agreed") is None, "gone with the account")
    done()

asyncio.run(main())
