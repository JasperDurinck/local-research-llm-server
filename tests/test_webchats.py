"""Sharing and archiving chats of the web page: .venv/bin/python tests/test_webchats.py"""
import asyncio, json
from harness import *
import live as L


async def main():
    async with server() as call:
        K = {}
        for n in ("ann", "bob", "eve"): K[n] = (await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None))[1]["key"]
        as_ = lambda who: lambda m, p, b=None: call(m, p, b, K[who])
        ann, bob, eve = map(as_, K); W = "/v1/webchats"; doc = lambda *t, **k: {"title": "Peaks", "messages": [{"role": "user", "content": x} for x in t], "updated": 1, **k}
        s, r = await ann("PUT", W + "/c1", doc("secret one")); ok(s == 200 and r["rev"] == 1, "stored", r)
        s, r = await ann("PUT", W + "/c1", doc("secret one", owner="eve", people=["eve"], archived=True)); s, r = await ann("GET", W + "/c1"); ok(r["owner"] == "ann" and r["people"] == [] and r["archived"] is False and r["rev"] == 2, "the page cannot set owner, people or archive by saving; alone, no rev is needed", r)
        for who in (bob, eve):
            got = [await who(m, W + p + "?owner=ann", b) for m, p, b in (("GET", "/c1", None), ("PUT", "/c1", doc("x", rev=2)), ("DELETE", "/c1", {}), ("PUT", "/c1/people/eve", {}), ("PUT", "/c1/people/bob", {}), ("PUT", "/c1/archive", {"archived": True}))]; ok(all(s == 404 for s, _ in got), "strangers find nothing", got)
        s, r = await bob("GET", W + "/nothing?owner=ann"); ok(s == 404 and r == (await bob("GET", W + "/c1?owner=ann"))[1], "a hidden chat looks like one that does not exist")
        s, r = await ann("PUT", W + "/c1/people/nobody", {}); ok(s == 400, "unknown account"); s, r = await ann("PUT", W + "/c1/people/ann", {}); ok(s == 400, "not oneself")
        s, r = await ann("PUT", W + "/c1/people/bob", {}); ok(r["people"] == ["bob"], "bob is let in", r); s, r = await bob("GET", W); ok([(c["id"], c["owner"], c["people"]) for c in r["chats"]] == [("c1", "ann", ["bob"])], "he sees it in his list", r); s, r = await eve("GET", W); ok(r["chats"] == [], "eve does not")
        s, r = await bob("PUT", W + "/c1?owner=ann", doc("secret one", "from bob", rev=2)); ok(s == 200 and r["rev"] == 3, "he writes in it", r); s, r = await ann("PUT", W + "/c1", doc("secret one", "from ann", rev=2)); ok(s == 409, "ann's older version does not overwrite that", r)
        s, r = await ann("PUT", W + "/c1", doc("no rev")); ok(s == 409, "nor does one without a rev"); s, r = await ann("GET", W + "/c1"); ok([m["content"] for m in r["messages"]] == ["secret one", "from bob"], "nothing is lost")
        s, r = await ann("GET", W + "?shared=1"); ok(r["chats"] == [{"id": "c1", "owner": "ann", "rev": 3, "people": ["bob"]}] == (await bob("GET", W + "?shared=1"))[1]["chats"] and (await eve("GET", W + "?shared=1"))[1]["chats"] == [], "changes are noticed cheaply", r)
        s1 = (await bob("DELETE", W + "/c1?owner=ann", {}))[0]; s2 = (await bob("PUT", W + "/c1/people/eve?owner=ann", {}))[0]; ok((s1, s2) == (403, 403), "only the owner deletes it or lets others in")
        await bob("PUT", W + "/c1", doc("bob's own", rev=0)); s, r = await ann("GET", W + "/c1"); ok(r["messages"][0]["content"] == "secret one", "an equal id of bob is another chat"); await bob("DELETE", W + "/c1", {})
        # archive
        s, r = await bob("PUT", W + "/c1/archive?owner=ann", {"archived": True}); ok((await bob("GET", W))[1]["chats"][0]["archived"] is True and (await ann("GET", W))[1]["chats"][0]["archived"] is False, "archiving is for oneself only"); await bob("PUT", W + "/c1/archive?owner=ann", {"archived": False}); ok((await bob("GET", W))[1]["chats"][0]["archived"] is False, "and can be undone")
        # a running answer
        H = lambda who, cid: {"Authorization": f"Bearer {K[who]}", "X-Client-Id": cid, "X-Keep-Running": "1"}; body = {"messages": [{"role": "user", "content": "x"}], "stream": True}; live = lambda who, cid, q="?chat=c1&owner=ann": call.raw.get(f"/v1/live/{cid}{q}", headers=H(who, cid))
        await ann("PUT", W + "/c1", doc("secret one", "q", rev=3, pending={"id": "answer-one", "by": "eve"})); s, r = await bob("GET", W + "/c1?owner=ann"); ok(r["pending"]["by"] == "ann", "who asked is set by the server", r["pending"])
        script[:] = ["for both"]; await call.raw.post("/v1/chat/completions", json=body, headers=H("ann", "answer-one")); t = (await live("bob", "answer-one")).text; ok("both" in t and t.endswith("[DONE]\n\n"), "bob follows ann's answer", t); ok((await live("eve", "answer-one")).status_code == 404 and (await live("bob", "answer-one", "")).status_code == 404, "only through the chat they share")
        script[:] = ["private"]; await call.raw.post("/v1/chat/completions", json=body, headers=H("ann", "answer-two")); await bob("PUT", W + "/c1?owner=ann", doc("secret one", rev=4, pending={"id": "answer-two", "by": "ann"})); ok((await live("bob", "answer-two")).status_code == 404, "bob cannot name another answer of ann to read it")
        s, r = await call("DELETE", "/v1/live/answer-one", {}, K["bob"]); ok(r["deleted"] is False and (await live("ann", "answer-one")).status_code == 200, "nor delete hers")
        # leaving, removing, deleting an account
        await ann("PUT", W + "/c1/people/eve", {}); s, r = await eve("DELETE", W + "/c1/people/bob?owner=ann", {}); ok(s == 403, "members cannot remove each other"); s, r = await eve("DELETE", W + "/c1/people/eve?owner=ann", {}); ok(r["people"] == ["bob"] and (await eve("GET", W + "/c1?owner=ann"))[0] == 404, "one can leave")
        await ann("PUT", W + "/c1/people/eve", {}); await call("DELETE", "/admin/accounts/ann", {}); s, r = await bob("GET", W); c = r["chats"][0]; ok(c["owner"] == "bob" and c["people"] == ["eve"] and c["messages"], "when the owner's account is deleted, the chat goes to the next person", r); ok([(x["owner"], x["id"]) for x in (await eve("GET", W))[1]["chats"]] == [("bob", "c1")], "and the others keep it")
        s, r = await bob("DELETE", W + "/c1", {}); ok((await eve("GET", W))[1]["chats"] == [] and not A.db().execute("SELECT 1 FROM chat_people").fetchone(), "deleting removes it for everyone")
        s, r = await call("GET", "/admin/storage"); ok(s == 200 and r["disk"]["free_gb"] > 0 and set(r["parts_gb"]) == {"models", "data", "backups", "logs", "program"}, "disk space", r); ok((await bob("GET", "/admin/storage"))[0] == 403, "for admins only")
asyncio.run(main()); done()
