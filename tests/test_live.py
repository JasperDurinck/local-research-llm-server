"""Answers that go on without their reader, and tools that appear later in a conversation: .venv/bin/python tests/test_live.py"""
import asyncio, json
from harness import *
import live as L


def events(text):
    return [json.loads(l[6:]) for l in text.split("\n") if l.startswith("data: {")]


def said(text):
    return "".join(c["delta"].get("content") or "" for e in events(text) for c in e.get("choices") or [])


async def main():
    async with server() as call:
        raw = call.raw
        s, r = await call("POST", "/v1/register", {"name": "ann", "token": A.registration_token()}, None); K = r["key"]
        s, r = await call("POST", "/v1/register", {"name": "bob", "token": A.registration_token()}, None); K2 = r["key"]
        H = lambda cid, k=K, **h: {"Authorization": f"Bearer {k}", "X-Client-Id": cid, "X-Keep-Running": "1", **h}
        body = lambda t="hi", **k: {"messages": [{"role": "user", "content": t}], "stream": True, **k}
        post = lambda cid, b, k=K: raw.post("/v1/chat/completions", json=b, headers=H(cid, k)); get = lambda cid, k=K: raw.get("/v1/live/" + cid, headers={"Authorization": f"Bearer {k}"})
        async def leave(cid, b, after=0.4):           # start, and close the page
            t = asyncio.create_task(post(cid, b)); await asyncio.sleep(after); t.cancel(); await asyncio.gather(t, return_exceptions=True)

        for name, b in (("plain", body()), ("with tools", body(use_tools="math"))):
            cid = "client-" + name[:4]; script[:] = ["hello there"]; r = await post(cid, b); ok(said(r.text) == "hello there" and r.text.endswith("[DONE]\n\n"), f"{name}: the first reader gets everything", r.text)
            r = await get(cid); ok(said(r.text) == "hello there" and r.text.endswith("[DONE]\n\n"), f"{name}: it can be read again", r.text); ok((await get(cid, K2)).status_code == 404, f"{name}: but not by another account")
            script[:] = ["SLOW"]; await leave(cid + "2", b); ok(open_streams[0] == 1 and ("ann", cid + "2") in L.runs, f"{name}: leaving does not stop it", open_streams, list(L.runs))
            ok((await get(cid + "2", K2)).status_code == 404, f"{name}: a running one is private too"); t = asyncio.create_task(get(cid + "2")); await asyncio.sleep(0.3)
            s, n = await call("POST", "/v1/cancel", {"client_id": cid + "2"}, K2); ok(n["cancelled"] == 0 and open_streams[0] == 1, f"{name}: others cannot stop it")
            s, n = await call("POST", "/v1/cancel", {"client_id": cid + "2"}, K); r = await asyncio.wait_for(t, 3); ok(n["cancelled"] == 1 and open_streams[0] == 0 and 5 < len(said(r.text)) < 100, f"{name}: Stop ends it; the second reader had all of it", n, len(said(r.text)))
            script[:] = ["SLOW"]; await leave(cid + "3", b); s, n = await call("DELETE", "/v1/live/" + cid + "3", key=K); await asyncio.sleep(0.05); ok(n["deleted"] and not open_streams[0] and not L.runs and (await get(cid + "3")).status_code == 404, f"{name}: DELETE stops and forgets it", n, open_streams)
        script[:] = ["SLOW"]; t = asyncio.create_task(raw.post("/v1/chat/completions", json=body(), headers={"Authorization": f"Bearer {K}", "X-Client-Id": "script-1234"})); await asyncio.sleep(0.4); t.cancel(); await asyncio.gather(t, return_exceptions=True); await asyncio.sleep(0.05); ok(open_streams[0] == 0 and not L.runs, "without the header leaving stops it, as before", open_streams)
        r = await post("client-bad", body(use_tools="nonsense")); ok(r.status_code == 400, "errors come through as before", r.text); r = await get("client-bad"); ok("unknown tool" in events(r.text)[0]["error"]["message"], "and are kept", r.text)
        await call("DELETE", "/v1/live/client-bad", key=K); ok((await get("client-bad")).status_code == 404, "fetched answers are forgotten")
        script[:] = ["SLOW"]; await leave("client-dup", body()); r = await post("client-dup", body()); ok(r.status_code == 409, "one id, one answer")
        await call("PATCH", "/admin/accounts/ann", {"limits": {"max_requests": 1}}); r = await post("client-more", body()); ok(r.status_code == 429, "left answers count for the limit", r.status_code, r.text); await call("DELETE", "/v1/live/client-dup", key=K); await call("PATCH", "/admin/accounts/ann", {"limits": {}})
        run = L.Run(); [run.feed(chunk({"content": x})) for x in "abc"]; run.feed(chunk({"reasoning_content": "t"})); run.feed(chunk({}, "stop")); ok(len(run.events) == 3 and said("".join(map(L.sse, run.events))) == "abc", "text is stored as one piece", run.events)

        # a tool that comes up later is described there; what was sent before stays the same
        ask = lambda m, spec="auto": call("POST", "/v1/chat/completions", {"messages": m, "use_tools": spec}, K); U = lambda t: {"role": "user", "content": t}; B = lambda t: {"role": "assistant", "content": t}
        for first, plain in (("what is 2 * 3", False), ("hello, who are you?", True)):
            h = [U(first)]; await ask(h); one = seen[-1]; h2 = h + [B("hello"), U("what is the weather in Gent")]; await ask(h2); two = seen[-1]; n = len(one["messages"]); late = two["chat_template_kwargs"]["late_tools"]; say = "after a plain question" if plain else "after a question with a tool"
            ok(("tools" not in one and one["messages"] == h) if plain else (T.NOTE in one["messages"][0]["content"] and one["tools"][0]["function"]["name"] == "calculator"), f"{say}: the first question", one)
            ok("weather" in " ".join(late) and "late_tools" not in (one.get("chat_template_kwargs") or {}), f"{say}: the weather tool comes later", late)
            strip = lambda ms: [m["content"].split("\n(Call the tool")[0] for m in ms]; ok(strip(two["messages"][:n]) == strip(one["messages"]), f"{say}: the start of the prompt is unchanged"); last = two["messages"][-1]["content"]
            ok(late[0] in last and (T.NOTE in last) == plain and {t["function"]["name"] for t in two["tools"]} >= set(late), f"{say}: it is described in the question", last)
            h3 = h2 + [B("rain"), U("thanks")]; await ask(h3); three = seen[-1]; ok(three["messages"][:n + 2] == two["messages"] and three["chat_template_kwargs"]["late_tools"] == late and "tools" not in three["messages"][-1]["content"], f"{say}: and stays there in the next turn")
        await ask(h2, "all"); ok("late_tools" not in (seen[-1].get("chat_template_kwargs") or {}), "a fixed list of tools stays at the top")
        G._late_ok.cache_clear(); old, G._places_tools = G._places_tools, lambda m, only=False: False; await ask(h2); ok("List of" not in str(seen[-1]["messages"]) and T.NOTE in seen[-1]["messages"][0]["content"] and "late_tools" not in str(seen[-1]), "a template that does not know it: as before"); G._places_tools = old
asyncio.run(main()); done()
