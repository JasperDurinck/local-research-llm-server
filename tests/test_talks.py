"""Messages between people: who can read, write and manage what. .venv/bin/python tests/test_talks.py"""
import asyncio, json, time
from harness import *

TK = G.Talks


async def main():
    async with server() as call:
        K = {}
        for n in ("ann", "bob", "cas", "dan", "a_n"):
            if n == "a_n": n = "x_n"
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None); K[n] = r["key"]
        do = lambda who, m, p="", b=None: call(m, "/v1/talks" + p, b, K.get(who, who))
        s, r = await do("ann", "GET"); s2, m = await call("GET", "/v1/me", key=K["ann"]); ok(s == 403 and m["talks"] is False, "off at first")
        for bad in ({"x": 1}, {"enabled": 1}, {"keep_days": -1}): s, r = await call("PUT", "/admin/settings", {"talks": bad}); ok(s == 400, f"refused: {bad}")
        await call("PUT", "/admin/settings", {"talks": {"enabled": True}}); s, r = await do("ann", "GET"); ok(s == 200 and r["talks"] == [] and r["known"] == [], "switched on; nobody is suggested that ann shares nothing with", r)

        # one to one
        s, t = await do("ann", "POST", "", {"people": ["Bob"]}); p = "/" + t["id"]; ok(s == 200 and t["name"] == "bob" and not t["group"], "ann starts", t); s, r = await do("bob", "GET"); ok(r["talks"] == [], "bob sees nothing before there is a message")
        s, r = await do("ann", "POST", p, {"text": " hello bob "}); s, r = await do("bob", "GET"); ok(r["talks"][0]["name"] == "ann" and r["talks"][0]["unread"] == 1 and r["talks"][0]["last"]["text"] == "hello bob", "then he does", r); ok((await do("bob", "GET", "?count=1"))[1] == {"unread": 1}, "counted"); s, r = await do("bob", "POST", "", {"people": ["ann"]}); ok(r["id"] == t["id"], "both ways it is one conversation")
        s, r = await do("bob", "GET", p); m1 = r["messages"][0]["id"]; ok(r["messages"][0]["text"] == "hello bob" and r["unread"] == 1, "reading alone does not mark it"); await do("bob", "PATCH", p, {"seen": 10**9}); ok((await do("bob", "GET", "?count=1"))[1]["unread"] == 0, "seen"); await do("ann", "POST", p, {"text": "again"}); ok((await do("bob", "GET", "?count=1"))[1]["unread"] == 1, "a later one is new, whatever number was sent")
        # nobody else, the admin included
        for who in ("cas", "master-key"):
            for m, u, b in (("GET", p, None), ("POST", p, {"text": "x"}), ("PATCH", p, {"seen": 1}), ("DELETE", p, {}), ("PATCH", f"{p}/messages/{m1}", {"text": "x"}), ("DELETE", f"{p}/messages/{m1}", {}), ("PUT", p + "/people/cas", {}), ("DELETE", p + "/people/ann", {})):
                s, r = await do(who, m, u, b); ok(s == 404, f"{who}: {m} {u[-14:]} -> 404", s, r)
        s, r = await do("bob", "PATCH", f"{p}/messages/{m1}", {"text": "forged"}); ok(s == 400, "bob cannot change what ann wrote"); s, r = await do("bob", "DELETE", f"{p}/messages/{m1}", {}); ok(s == 400, "nor delete it")
        await do("ann", "PATCH", f"{p}/messages/{m1}", {"text": "hello Bob"}); s, r = await do("bob", "GET", p); ok(r["messages"][0]["text"] == "hello Bob" and r["messages"][0]["edited"], "ann can, and it shows"); await do("ann", "DELETE", f"{p}/messages/{m1}", {}); s, r = await do("bob", "GET", p); ok(r["messages"][0]["text"] is None and not any(x[0] and "hello" in x[0] for x in A.db().execute("SELECT text FROM talk_messages")), "deleted is erased", r)
        for t_ in ("", "  ", "x" * 8001, 5, "a\x00b"): s, r = await do("ann", "POST", p, {"text": t_}); ok(s == 400, f"refused: {str(t_)[:6]!r}")
        for who in (["ann"], ["nobody"], [], "bob", [5]): s, r = await do("ann", "POST", "", {"people": who}); ok(s == 400, f"refused: {who}", r)
        s, r = await do("bob", "DELETE", p, {}); s, r = await do("bob", "GET"); ok(r["talks"] == [], "bob takes it off his list"); s, r = await do("ann", "GET", p); ok(r["name"] == "bob", "ann keeps it, with his name", r); await do("ann", "POST", p, {"text": "are you there?"}); s, r = await do("bob", "GET", p); ok([x["text"] for x in r["messages"]] == ["are you there?"], "a new message brings it back, without the old ones", r)

        # blocking
        await do("bob", "PUT", "/blocks/ann", {}); s, r = await do("ann", "POST", p, {"text": "hey"}); ok(s == 400 and "does not receive" in r["error"]["message"], "blocked", r); s, r = await do("ann", "POST", "", {"people": ["bob", "cas"], "name": "G"}); ok(s == 400, "nor through a group"); s, r = await do("bob", "POST", p, {"text": "x"}); ok(s == 400 and "you blocked" in r["error"]["message"], "both ways"); await do("bob", "DELETE", "/blocks/ann", {}); s, r = await do("ann", "POST", p, {"text": "hey"}); ok(s == 200, "taken back")

        # groups
        s, g = await do("ann", "POST", "", {"people": ["bob", "cas"], "name": "Plate 12"}); q = "/" + g["id"]; await do("ann", "POST", q, {"text": "one"}); s, r = await do("cas", "GET", q); ok(r["name"] == "Plate 12" and r["people"] == ["ann", "bob", "cas"] and r["messages"][0]["by"] == "ann", "a group", r)
        s, r = await do("ann", "POST", "", {"people": ["bob", "cas"]}); ok(s == 400, "a group has a name"); s, r = await do("bob", "PUT", q + "/people/dan", {}); ok(s == 400, "only who keeps it adds people"); s, r = await do("bob", "PATCH", q, {"name": "x"}); ok(s == 400, "or renames it")
        await do("ann", "PUT", q + "/people/dan", {}); await do("bob", "POST", q, {"text": "two"}); s, r = await do("dan", "GET", q); ok([x["text"] for x in r["messages"]] == ["two"] and r["unread"] == 1, "who is added sees what comes after", r); s, r = await do("dan", "GET", q + "?before=999999"); ok(len(r["messages"]) == 1, "also when asking for older ones"); mid = (await do("ann", "GET", q))[1]["messages"][0]["id"]; s, r = await do("dan", "DELETE", f"{q}/messages/{mid}", {}); ok(s == 404, "what was before does not exist for dan")
        await do("ann", "DELETE", q + "/people/dan", {}); s, r = await do("dan", "GET", q); ok(s == 404, "taken out"); await do("ann", "DELETE", q, {}); s, r = await do("bob", "GET", q); ok(r["keeper"] == "bob" and r["messages"][0]["text"] == "one", "who keeps it leaves: the next one keeps it", r)
        s, r = await do("bob", "GET"); ok("cas" in r["known"] and "dan" not in r["known"], "who you share something with is suggested", r["known"])

        # the admin's switches
        await call("PUT", "/admin/settings", {"talks": {"groups": False}}); s, r = await do("bob", "POST", "", {"people": ["cas"], "name": "G"}); ok(s == 400 and "switched off groups" in str(r), "no new groups"); await call("PUT", "/admin/settings", {"tiers": {"member": {}, "new": {"talks": False}}}); await call("PATCH", "/admin/accounts/cas", {"tier": "new"}); s, r = await do("cas", "GET"); s2, r2 = await do("ann", "POST", "", {"people": ["cas"]}); ok(s == 403 and s2 == 400, "a group of accounts without it", r2)
        s, a = await call("POST", "/v1/agents", {"name": "A", "description": "x"}, K["ann"]); s, k = await call("POST", f"/v1/agents/{a['id']}/keys", {}, K["ann"]); s, r = await do(k["key"], "GET"); ok(s == 401, "a key of an agent does not open messages"); await call("PUT", "/admin/settings", {"cli": {"enabled": True}}); s, r = await call("POST", "/v1/cli/run", {"m": "GET", "p": "/v1/talks"}, K["ann"]); s2, gd = await call("GET", "/v1/cli/guide", key=K["ann"]); ok(s == 403 and "are you there" not in gd, "nor does a pasted command"); s, d = await call("GET", "/v1/data", key="master-key"); ok(any(x["what"].startswith("Messages to other") for x in d["kept"]), "named under Your data")
        await call("PUT", "/admin/settings", {"talks": {"enabled": False}}); s, r = await do("ann", "GET", p); await call("PUT", "/admin/settings", {"talks": {"enabled": True, "keep_days": 1}}); s2, r2 = await do("ann", "GET", p); ok(s == 403 and s2 == 200 and r2["messages"], "off hides, on shows it again"); A.db().execute("UPDATE talk_messages SET created=created-100000 WHERE text='again'"); TK.prune(); s, r = await do("ann", "GET", p); ok("again" not in json.dumps(r) and "hey" in json.dumps(r), "older than the admin keeps: gone")
        TK.PER_MINUTE = 3; l = [(await do("x_n", "POST", "", {"people": ["dan"]}))[1]["id"]]; c = [(await do("x_n", "POST", "/" + l[0], {"text": "spam"}))[0] for _ in range(5)]; ok(c == [200, 200, 200, 429, 429], "not too many a minute", c)

        # a deleted account
        await call("POST", "/admin/accounts", {"name": "xyn"}); kx = (await call("POST", "/admin/accounts/xyn/rotate", {}))[1]["key"]; K["xyn"] = kx; TK.PER_MINUTE = 60; s, o = await do("xyn", "POST", "", {"people": ["dan"]}); await do("xyn", "POST", "/" + o["id"], {"text": "other"})
        await call("DELETE", "/admin/accounts/x_n", {}); s, r = await do("dan", "GET"); names = {t["id"]: t["name"] for t in r["talks"]}; ok(names == {l[0]: TK.GONE, o["id"]: "xyn"}, "a deleted account loses its name, one with a similar name does not", names); s, r = await do("dan", "POST", "/" + l[0], {"text": "hi"}); ok(s == 400, "nobody to write to")
        s, r = await call("POST", "/v1/register", {"name": "x_n", "token": A.registration_token()}, None); K["x_n"] = r["key"]; s, r = await do("x_n", "GET"); s2, r2 = await do("x_n", "POST", "", {"people": ["dan"]}); ok(r["talks"] == [] and r2["id"] != l[0], "a new account with the old name starts empty", r, r2)
        for n in ("dan", "xyn", "ann", "bob", "cas", "x_n"): await call("DELETE", f"/admin/accounts/{n}", {})
        ok(not any(A.db().execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("talks", "talk_people", "talk_messages", "talk_blocks")), "when everyone is gone, nothing is left")
    done()

asyncio.run(main())
