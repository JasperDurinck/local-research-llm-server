"""The whole API against a fake model: .venv/bin/python tests/test_api.py (seconds, no model needed)."""
import asyncio, json
from harness import *


async def main():
    async with server() as call:
        msg = lambda t="hi", **k: {"messages": [{"role": "user", "content": t}], **k}
        s, r = await call("POST", "/v1/register", {"name": "proj", "token": A.registration_token()}, None); K = r["key"]
        s, r = await call("POST", "/v1/register", {"name": "other", "token": A.registration_token()}, None); K2 = r["key"]
        s, r = await call("GET", "/v1/models", key="nope"); ok(s == 401, "wrong key refused")
        s, r = await call("POST", "/v1/chat/completions", msg(), K); ok(r["choices"][0]["message"]["content"] == "hello", "plain chat", r)
        s, r = await call("POST", "/v1/chat/completions", msg(model="qwen3.5-4b"), K); ok(s == 403, "model not allowed -> 403")

        # project tools
        tool = {"description": "Stock of an item", "url": "http://127.0.0.1:9999/items/{sku}", "parameters": {"sku": {"type": "string"}, "site": {"type": "string"}},
                "headers": {"X-Key": "s3cret"}, "set": "shop", "keywords": "inventory warehouse"}
        s, r = await call("PUT", "/v1/tools/item_stock", tool, K); ok(s == 400 and "host" in r["error"]["message"], "tool host must be on the admin's list")
        s, r = await call("PUT", "/admin/settings", {"tool_hosts": ["127.0.0.1:9999"]}, K); ok(s == 403, "only admins change settings")
        s, r = await call("PUT", "/admin/settings", {"tool_hosts": ["127.0.0.1:9999"]}); ok(s == 200, "admin allows the host")
        s, r = await call("PUT", "/v1/tools/item_stock", tool, K); ok(s == 200 and r["headers"] == {"X-Key": "***"}, "tool saved, secret header hidden", r)
        for bad, why in [({"url": "http://127.0.0.1:9434/json"}, "other port"), ({"url": "file:///etc/passwd"}, "file url"), ({"url": "http://127.0.0.1:9999@evil.com/"}, "user in url"),
                         ({"url": "http://{sku}:9999/"}, "placeholder host"), ({"shared": True}, "sharing by non-admin"), ({"url": "http://127.0.0.1:9999/{nope}"}, "unknown placeholder"),
                         ({"headers": {"X": "a\r\nb"}}, "header injection"), ({"set": "math"}, "built-in set name")]:
            s, r = await call("PUT", "/v1/tools/bad_tool", {**tool, **bad}, K); ok(s == 400, f"refused: {why}", r)
        s, r = await call("PUT", "/v1/tools/calculator", tool, K); ok(s == 400, "built-in tools cannot be replaced")
        script[:] = [{"call": "item_stock", "args": {"sku": "a/../b?x=1", "site": "gent"}}, "Seven left."]
        s, r = await call("POST", "/v1/chat/completions", msg("stock?", use_tools="shop"), K)
        ok(r["choices"][0]["message"]["content"] == "Seven left." and r["tool_runs"][0]["result"] == {"stock": 7}, "model calls the project's API", r)
        ok(project_calls[-1][:3] == ("GET", "http://127.0.0.1:9999/items/a%2F..%2Fb%3Fx%3D1?site=gent", "s3cret"), "argument cannot leave its place in the url", project_calls[-1])
        ok([m["role"] for m in seen[-1]["messages"]] == ["system", "user", "assistant", "tool"], "result goes back to the model")
        s, r = await call("POST", "/v1/tools/item_stock", {"sku": ".."}, K); ok(s == 400, "'..' refused")
        await call("PUT", "/v1/tools/moved", {**tool, "url": "http://127.0.0.1:9999/moved/{sku}"}, K)
        s, r = await call("POST", "/v1/tools/moved", {"sku": "1"}, K); ok(s == 400 and "302" in r["error"], "redirects are not followed", r)
        s, r = await call("POST", "/v1/tools/item_stock", {"sku": "1"}, K2); ok(s == 404, "other accounts cannot use it")
        s, r = await call("PUT", "/v1/tools/add_item", {**tool, "method": "POST"}, K)
        s, r = await call("GET", "/v1/tools", key=K); ok([t["only_by_name"] for t in r["tools"] if t["name"] in ("item_stock", "add_item")] == [True, False], "POST tools are marked", [t["name"] for t in r["tools"]][-3:])
        script[:] = ["ok"]; await call("POST", "/v1/chat/completions", msg("warehouse inventory", use_tools="auto"), K)
        names = [t["function"]["name"] for t in seen[-1]["tools"]]; ok("item_stock" in names and "add_item" not in names, "auto finds GET tools, never POST tools", names)
        script[:] = [{"call": "add_item", "args": {"sku": "9"}}, "no"]
        n = len(project_calls); await call("POST", "/v1/chat/completions", msg("x", use_tools=["calculator"]), K); ok(len(project_calls) == n, "a tool that was not loaded is not run")
        await call("PUT", "/admin/settings", {"tool_hosts": []}); s, r = await call("POST", "/v1/tools/item_stock", {"sku": "1"}, K); ok(s == 404, "removing the host disables its tools")

        script[:] = [{"call": "calculator", "args": {"expression": "2*3"}}, "6"]; await call("POST", "/v1/chat/completions", msg("what is 2 * 3", use_tools="auto"), K); ok("Call the tool calculator" in seen[-2]["messages"][-1]["content"], "a clear calculation names the tool to call"); ok(seen[-1]["messages"][-3]["content"] == "what is 2 * 3", "only in the first step")
        script[:] = [{"call": "calculator", "args": {"expression": "2*3"}}] * 2 + ["6"]; s, r = await call("POST", "/v1/chat/completions", msg("x", use_tools="math"), K); ok("already have" in r["tool_runs"][1]["result"]["note"] and r["choices"][0]["message"]["content"] == "6", "a repeated call is not run again", r["tool_runs"])
        # profiles
        s, r = await call("PUT", "/v1/profiles/p", {"system": "Be brief.", "info": "Shop opens at 9.", "use_tools": ["calculator"], "temperature": 0.1, "think": False}, K); ok(s == 200, "profile saved", r)
        script[:] = ["ok"]; s, r = await call("POST", "/v1/chat/completions", msg(profile="p", temperature=0.9), K); b = seen[-1]
        ok("Shop opens at 9." in b["messages"][0]["content"] and b["temperature"] == 0.9 and b["tools"] and "profile" not in b and b["logit_bias"], "profile applied, request values win", b)
        s, r = await call("POST", "/v1/chat/completions", msg(profile="p"), K2); ok(s == 400, "profiles are private")
        s, r = await call("PUT", "/v1/profiles/q", {"max_tokens": "5"}, K); ok(s == 400, "wrong type refused")
        s, c = await call("POST", "/v1/chats", {"profile": "p"}, K); ok("Be brief." in c["system"] and c["settings"]["temperature"] == 0.1, "chat from profile", c)
        script[:] = [{"call": "calculator", "args": {"expression": "2*21"}}, "42"]; s, r = await call("POST", f"/v1/chats/{c['id']}/messages", {"content": "2*21?"}, K); ok(r["reply"] == "42" and r["tool_runs"], "tools in a stored chat", r)
        script[:] = ["fine"]; await call("POST", f"/v1/chats/{c['id']}/messages", {"content": "and?"}, K); ok([m["role"] for m in seen[-1]["messages"]] == ["system", "user", "assistant", "tool", "assistant", "user"], "tool history kept")

        # jobs
        script[:] = ["job answer"]; s, r = await call("POST", "/v1/jobs", {"request": msg("long work"), "tag": "t1"}, K); ok(s == 202, "job queued", r); jid = r["id"]
        s, r = await call("GET", f"/v1/jobs/{jid}?wait=10", key=K); ok(r["status"] == "done" and r["result"]["choices"][0]["message"]["content"] == "job answer", "job result", r)
        s, r = await call("GET", f"/v1/jobs/{jid}", key=K2); ok(s == 404, "jobs are private")
        s, r = await call("POST", "/v1/jobs", {"request": {"messages": []}}, K); ok(s == 400, "bad job refused at once")
        script[:] = ["SLOW"]; s, r = await call("POST", "/v1/jobs", {"request": msg()}, K); s, q = await call("POST", "/v1/jobs", {"request": msg()}, K)
        await asyncio.sleep(1); s, x = await call("DELETE", f"/v1/jobs/{r['id']}", key=K); s, x = await call("GET", f"/v1/jobs/{r['id']}?wait=5", key=K); ok(x["status"] == "cancelled" and open_streams[0] == 0, "running job cancelled, model freed", x)
        s, x = await call("GET", f"/v1/jobs/{q['id']}?wait=5", key=K); ok(x["status"] == "done", "next job still runs", x)
        jid = A.job_create("proj", msg()); A.job_start(jid); A.jobs_recover(); ok(A.job_get("proj", jid)["status"] == "queued", "interrupted job is queued again after a restart")
        G.P.wake.set(); await call("GET", f"/v1/jobs/{jid}?wait=5", key=K)

        # interrupting and limits
        script[:] = ["SLOW"] * 4; slow = [asyncio.create_task(call("POST", "/v1/chat/completions", msg(use_tools="math") if i % 2 else msg(stream=False, use_tools="math"), K, **{"X-Client-Id": f"c{i}"})) for i in range(4)]
        await asyncio.sleep(0.7); s, r = await call("POST", "/v1/chat/completions", msg(), K); ok(s == 429, "per-account limit", s, r)
        s, r = await call("POST", "/v1/chat/completions", msg(model="fake"), K2); ok(s == 200, "other accounts are not affected")
        G.samples.append({"cpu": [50.0] * 64, "mem_total": 32 * 2**30, "mem_avail": 24 * 2**30, "inflight": 4}); s, r = await call("GET", "/v1/load", key=K2); ok(s == 200 and r["state"] == "waiting" and (r["running"], r["waiting"], r["cpu_percent"], r["memory_used_gb"]) == (2, 2, 50, 8.0) and not any(n in json.dumps(r) for n in ("account", "path", "c0")), "others see how busy it is, in numbers", r)
        await call("PUT", "/admin/settings", {"show_load": False}); a = [await call("GET", p, key=K2) for p in ("/v1/load", "/admin/state", "/v1/queue", "/v1/me")]; ok(a[0][0] == 403 and a[1][1]["turn"] is None and a[1][1]["inflight"] is None and all(m["inflight"] is None for m in a[1][1]["loaded"]) and a[2][1]["running"] is None and a[3][1]["load"] is False, "unless the admin hides it", a)
        s, r = await call("GET", "/v1/load"); ok(s == 200 and r["running"] == 2, "admins always see it"); s, r = await call("GET", "/v1/queue", key=K); ok(len(r["queue"]) == 2, "and everyone their own place in the queue"); await call("PUT", "/admin/settings", {"show_load": True})
        s, r = await call("GET", "/v1/queue", key=K); ok(r["running"] == 2 and [w["position"] for w in r["queue"]] == [1, 2], "two run on the two slots, two wait", r); s, r = await call("GET", "/v1/queue", key=K2); ok(r["waiting"] == 2 and r["queue"] == [], "others see only numbers")
        s, r = await call("POST", "/v1/cancel", {"client_id": "c0"}, K2); ok(r["cancelled"] == 0, "cannot cancel someone else's request")
        s, r = await call("POST", "/v1/cancel", {"client_id": "c0"}, K); ok(r["cancelled"] == 1, "cancel one", r)
        s, r = await call("POST", "/v1/cancel", {"all": True}, K); ok(r["cancelled"] == 3, "cancel all of mine", r)
        out = await asyncio.gather(*slow); ok(sorted(x[0] for x in out) == [200, 200, 499, 499] and all(x[1]["choices"][0]["finish_reason"] == "cancelled" for x in out if x[0] == 200), "running ones return what they had, waiting ones 499", [x[0] for x in out]); ok(not G.inflight and not G.agents and not G.sched.running and not G.sched.waiting, "nothing leaks", G.inflight, G.agents)
        s, r = await call("POST", "/v1/chat/completions", msg("x" * (G.MAX_BODY + 10)), K); ok(s == 413, "oversized request refused")
        r = await call.raw.get("/"); ok("frame-ancestors 'none'" in r.headers["content-security-policy"], "pages have a content security policy")
        s, r = await call("GET", "/v1/help", key=None); ok(s == 200 and "Tasks and batches" in r, "GET /v1/help returns the guide")
        s, r = await call("DELETE", "/admin/accounts/proj"); ok(not A.items("proj", "tool") and not A.job_list("proj"), "deleting an account removes its data")
asyncio.run(main()); done()
