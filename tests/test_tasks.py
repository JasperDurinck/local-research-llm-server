"""Tasks for many inputs: shared part read once, abstaining, probabilities, streaming, batches: .venv/bin/python tests/test_tasks.py"""
import asyncio, json
from harness import *
Tk = G.Tk
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["quality"], "properties": {"quality": {"type": "string", "enum": ["good", "bad"]}, "n": {"type": "number"}}}
log, plan, now = [], {}, [0, 0]           # (path, body) in order; input text -> reply or status; running now, most at once
delay = [0.0]


class Model:
    """Like llama-server for a model that can only go back to saved points: the end of every /completion prompt and of every chat."""
    points = set()
    async def __call__(self, request):
        path, b = request.url.path, json.loads(request.content or b"{}")
        log.append((path, b))
        render = lambda ms: "".join(f"<{m['role']}>{m['content']}" for m in ms)
        if path == "/apply-template": return httpx.Response(200, json={"prompt": render(b["messages"]) + "<end>"})
        text = b["prompt"] if path == "/completion" else render(b["messages"]) + "<end>"
        have = max((len(p) for p in self.points if text.startswith(p)), default=0)
        self.points.add(text)
        tm = {"prompt_n": len(text) - have, "cache_n": have, "prompt_ms": 10, "predicted_n": 3, "predicted_ms": 10}
        if path == "/completion": return httpx.Response(200, json={"timings": tm})
        now[0] += 1; now[1] = max(now)
        try: await asyncio.sleep(delay[0])
        finally: now[0] -= 1
        want = next((v for k, v in plan.items() if k in b["messages"][-1]["content"]), '{"quality": "good"}')
        if isinstance(want, list): want = want.pop(0) if want else '{"quality": "good"}'
        if isinstance(want, int): return httpx.Response(want, json={"error": {"message": "no"}})
        msg = want if isinstance(want, dict) else {"content": want}
        return httpx.Response(200, json={"choices": [{"message": msg, "finish_reason": "stop", **({"logprobs": msg["lp"]} if "lp" in msg else {})}], "timings": tm})


def tok(t, *alts): return {"token": t, "logprob": -1, "top_logprobs": [{"token": a, "logprob": G.math.log(p)} for a, p in alts]}


async def main():
    Tk.WAITS = (0.01, 0.01, 0.01)
    async with server() as call:
        G.client = httpx.AsyncClient(transport=httpx.MockTransport(Model()), mounts={"all://fake": G.fake.Transport()})
        K = {n: (await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None))[1]["key"] for n in ("ann", "bob")}
        ann = lambda m, p, b=None, **h: call(m, p, b, K["ann"], **h); bob = lambda m, p, b=None: call(m, p, b, K["bob"])
        long = "You judge the quality of one spectrum. " * 12
        s, d = await ann("PUT", "/v1/tasks/q", {"instructions": long, "schema": SCHEMA}); ok(s == 200 and len(d["version"]) == 12, "define", d)
        # the shared part is read once
        s, r = await ann("POST", "/v1/tasks/q/run", {"inputs": ["a1", "a2", "a3"]}); new = [x["tokens"]["new"] for x in r["results"]]
        ok(s == 200 and new[0] > 400 and max(new[1:]) < 20, "only the first input pays for the shared part", new); ok([p for p, _ in log].count("/completion") == 1, "read on its own once")
        ok(r["summary"]["n"] == r["summary"]["ok"] == 3 and [x["index"] for x in r["results"]] == [0, 1, 2] and all(x["version"] == d["version"] for x in r["results"]), "summary, order and version", r["summary"])
        ok(now[1] == 1, "on a CPU one at a time", now)
        log.clear(); s, r = await ann("POST", "/v1/tasks/q/run", {"input": "a4", "context": {"instrument": "M2", "note": "x" * 300}}); c1 = r["tokens"]["new"]
        s, r = await ann("POST", "/v1/tasks/q/run", {"input": "a5", "context": {"instrument": "M2", "note": "x" * 300}}); last = [b for p, b in log if p == "/v1/chat/completions"][-1]["messages"][-1]["content"]
        ok(last.startswith('Context:\n{"instrument": "M2"') and last.endswith("\n\nInput:\na5"), "the context goes before the input", last[:60]); ok(300 < c1 < 400 and r["tokens"]["new"] < 20, "and is read once; the instructions were still there", c1, r["tokens"])
        Model.points.clear(); await ann("POST", "/v1/tasks/q/run", {"input": "a6"}); log.clear(); await ann("POST", "/v1/tasks/q/run", {"input": "a7"}); ok("/completion" in [p for p, _ in log], "lost from the cache: read on its own again")
        # abstain, thinking, seed
        plan["unclear"] = '{"quality": "cannot tell", "n": 4}'
        s, r = await ann("POST", "/v1/tasks/_inline/run", {"task": {"instructions": long, "schema": SCHEMA, "abstain": True, "think": True, "think_tokens": 50, "max_tokens": 30, "seed": 5}, "inputs": ["unclear", "clear"]})
        a, b_ = r["results"]; ok(a["ok"] and a["abstained"] == ["quality"] and a["output"] == {"quality": None, "n": 4} and b_["abstained"] == [] and r["summary"]["abstained"] == 1, "the model may abstain", r)
        b = log[-1][1]; ok(b["reasoning_budget_tokens"] == 50 and b["max_tokens"] == 112 and b["seed"] == 5 and b["response_format"]["json_schema"]["schema"]["properties"] == {"quality": {"type": "string", "enum": ["good", "bad", "cannot tell"]}, "n": {"anyOf": [{"type": "number"}, {"const": "cannot tell"}]}} and b["messages"][0]["content"].count("cannot tell") == 3, "limits for thinking and answer are apart", {k: b.get(k) for k in ("max_tokens", "seed")})
        # probabilities
        plan["p1"] = {"content": '{"quality": "bad"}', "lp": {"content": [tok('{"'), tok("quality"), tok('":'), tok(' "'), tok("bad", ("The", .5), ("bad", .3), ("good", .08), ("go", .02)), tok('"}')]}}
        P = {"instructions": long, "schema": SCHEMA, "probabilities": True}; s, r = await ann("POST", "/v1/tasks/_inline/run", {"task": P, "input": "p1"}); ok(r["probabilities"] == {"quality": {"good": .25, "bad": .75}}, "probabilities of the allowed answers", r)
        S2 = {"properties": {"x": {"enum": ["low", "lower"]}, "y": {"type": "boolean"}}}; pr = Tk.probabilities(S2, "", [tok('{"x":'), tok(' "low', (' "low', .9)), tok('er"'), tok(',"y": '), tok("true", ("true", .6), ("false", .2))]); ok(pr == {"x": None, "y": {"true": .75, "false": .25}}, "no number when the first token does not decide", pr)
        for bad in ({"instructions": "x", "abstain": True}, {"instructions": "x", "probabilities": True, "schema": {"type": "object", "properties": {"t": {"type": "string"}}}}, {"instructions": "x", "schema": {"properties": {"a": {"type": "string"}}}, "abstain": True}, {"instructions": "x", "think_tokens": -1}, {"instructions": "x", "think": "yes"}):
            s, r = await ann("PUT", "/v1/tasks/z", bad); ok(s == 400, f"refused: {str(bad)[:60]}", r)
        s, r = await ann("POST", "/v1/tasks/q/run", {"input": 1, "contxt": "x"}); ok(s == 400 and "contxt" in str(r), "a typing error in a field is reported", r)
        # errors: one bad input does not stop the rest, passing trouble is tried again
        plan["boom"] = 500; plan["busy"] = [503, 503, '{"quality": "bad"}']; plan["broken"] = "{"
        s, r = await ann("POST", "/v1/tasks/q/run", {"inputs": ["boom", "busy", "broken", "fine"]}); ok([x["ok"] for x in r["results"]] == [False, True, False, True] and r["results"][1]["output"] == {"quality": "bad"} and r["summary"]["failed"] == 2, "errors stay with their input", r)
        # more inputs than the queue holds; parallel
        await ann("PUT", "/v1/tasks/f", {"instructions": "x", "model": "fake"}); s, r = await ann("POST", "/v1/tasks/f/run", {"inputs": list(range(256))}); ok(r["summary"]["ok"] == 256, "256 inputs do not overflow the queue", r["summary"])
        G._device, dev = (lambda n: "gpu"), G._device; now[1] = 0; delay[0] = .02; s, r = await ann("POST", "/v1/tasks/q/run", {"inputs": ["g"] * 6}); ok(now[1] == 2, "on a GPU as many as there are slots", now); now[1] = 0; await ann("POST", "/v1/tasks/q/run", {"inputs": ["g"] * 4, "parallel": 1}); ok(now[1] == 1, "or fewer on request"); G._device = dev; delay[0] = 0
        # streaming
        async with call.raw.stream("POST", "/v1/tasks/q/run", json={"inputs": ["s1", "boom", "s3"], "stream": True}, headers={"Authorization": f"Bearer {K['ann']}"}) as q: ls = [json.loads(l) async for l in q.aiter_lines() if l]
        ok(q.headers["content-type"].startswith("application/x-ndjson") and [l.get("index") for l in ls] == [0, 1, 2, None] and ls[-1]["summary"]["failed"] == 1, "one line per result, then the summary", ls)
        # filters
        await call("PUT", "/admin/settings", {"guard": {"input": {"email": "redact"}}}); await ann("POST", "/v1/tasks/q/run", {"input": {"t": "a@b.be"}, "context": "c@d.be"}); t = log[-1][1]["messages"][-1]["content"]; ok("@" not in t and t.count("[email]") == 2, "filters see input and context", t); await call("PUT", "/admin/settings", {"guard": {}})
        # stop
        delay[0] = 5; run = asyncio.create_task(ann("POST", "/v1/tasks/q/run", {"input": "slow"}, **{"X-Client-Id": "c1"})); await asyncio.sleep(.1); s, r = await ann("POST", "/v1/cancel", {"client_id": "c1"}); s, r = await asyncio.wait_for(run, 2); ok(s == 499 and not G.inflight and not G.sched.running, "a running task can be stopped", s, r); delay[0] = 0

        # batches
        s, b = await ann("POST", "/v1/batches", {"task": "q", "inputs": ["k1", "boom", "k3", "unclear"], "tag": "night", "context": "ctx"}); B = "/v1/batches/" + b["id"]; ok(s == 202 and b["n"] == 4, "batch accepted", b)
        s, r = await ann("GET", B + "?wait=10"); ok(r["status"] == "done" and r["done"] == 4 and r["ok"] == 3 and r["failed"] == 1 and r["version"] == d["version"], "runs to the end", r)
        s, r = await ann("GET", B + "/results?limit=3"); s, r2 = await ann("GET", f"{B}/results?after={r['next']}"); ok([x["index"] for x in r["results"] + r2["results"]] == [0, 1, 2, 3], "results in parts", r2)
        ok([(await bob(m, p))[0] for m, p in (("GET", B), ("GET", B + "/results"), ("DELETE", B), ("POST", B + "/resume"))] == [404] * 4 and (await bob("GET", "/v1/batches"))[1]["batches"] == [], "nobody else reaches it")
        s, r = await call("GET", B); ok(s == 404, "not the admin either")
        plan["boom"] = '{"quality": "bad"}'; n = len(log); s, r = await ann("POST", B + "/resume"); s, r = await ann("GET", B + "?wait=10"); ok(r["ok"] == 4 and len([1 for p, _ in log[n:] if p == "/v1/chat/completions"]) == 1, "resume does only what failed", r)
        delay[0] = .1; s, b = await ann("POST", "/v1/batches", {"task": "q", "inputs": list(range(8))}); B = "/v1/batches/" + b["id"]; await asyncio.sleep(.35); s, r = await ann("GET", B); ok(r["status"] == "running" and 0 < r["done"] < 8 and r["about_s_left"] is not None, "progress", r)
        done0 = r["done"]; [t.cancel() for t in Tk.active.values()]; Tk.active.clear(); Tk.wake.set(); s, r = await ann("GET", B + "?wait=10"); s, rs = await ann("GET", B + "/results"); ok(r["status"] == "done" and sorted(x["index"] for x in rs["results"]) == list(range(8)), "after a restart it goes on, nothing twice", r)
        s, b = await ann("POST", "/v1/batches", {"task": "q", "inputs": list(range(8))}); B = "/v1/batches/" + b["id"]; await asyncio.sleep(.15); chat = await ann("POST", "/v1/tasks/f/run", {"input": "x"}); s, r = await ann("DELETE", B); ok(r["status"] == "cancelled", "cancel", r); await asyncio.sleep(.05); ok(not G.sched.running, "and the model is free"); s, r = await ann("DELETE", B); ok(r["status"] == "deleted" and (await ann("GET", B))[0] == 404, "delete")
        s, b = await ann("POST", "/v1/batches", {"task": "q", "inputs": list(range(8))}); B = "/v1/batches/" + b["id"]; await asyncio.sleep(.15); n = len(loads); await call("POST", "/admin/unload", {}); await asyncio.sleep(.3); s, r = await ann("GET", B); ok(r["status"] == "paused" and "admin" in r["note"], "unloading by hand pauses it, so the model stays away", r); delay[0] = 0; await ann("POST", B + "/resume"); s, r = await ann("GET", B + "?wait=10"); ok(r["status"] == "done" and r["ok"] == 8, "and resume finishes it", r)
        ok((await bob("POST", "/v1/batches", {"task": "q", "inputs": [1]}))[0] == 404, "a task of someone else does not exist for you")
        for bad in ({"task": "q", "inputs": []}, {"task": "q"}, {"task": "q", "inputs": [1], "x": 1}, {"task": {"instructions": ""}, "inputs": [1]}, {"task": "q", "inputs": [1], "parallel": 0}, {"task": "q", "inputs": [0] * 10001}): s, r = await ann("POST", "/v1/batches", bad); ok(s == 400, f"refused: {str(bad)[:50]}", r)
        await call("PUT", "/admin/settings", {"max_queued_jobs": 1}); delay[0] = .3; await ann("POST", "/v1/batches", {"task": "q", "inputs": [1, 2]}); s, r = await ann("POST", "/v1/batches", {"task": "q", "inputs": [1]}); ok(s == 429, "batches count for the limit on jobs", r); delay[0] = 0
        await call("DELETE", "/admin/accounts/ann"); ok(not A.db().execute("SELECT COUNT(*) FROM batches").fetchone()[0] and not A.db().execute("SELECT COUNT(*) FROM batch_items").fetchone()[0], "deleted with the account")
asyncio.run(main()); done()
