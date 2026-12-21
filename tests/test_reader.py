"""A model that reads pictures and scans for models that cannot see. .venv/bin/python tests/test_reader.py"""
import asyncio, base64, json, time
from harness import *
from files import *

M, EYE = G.Media, "qwen3.5-4b"
C.mmproj_path = lambda n: TMP / f"mmproj-{n}.gguf"
(TMP / f"mmproj-{EYE}.gguf").write_bytes(b"x")
uri = lambda b, t="image/png": f"data:{t};base64,{base64.b64encode(b).decode()}"


async def main():
    async with server() as call:
        K, base = {}, G._models
        G._models = lambda: {k: ({**v, "can": ["image"], "mmproj": "x"} if k == EYE else v) for k, v in base().items()}
        for n in ("ann", "bob"):
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None); K[n] = r["key"]
        await call("PUT", "/admin/settings", {"allowed_models": [MODEL]})                # the model that sees is only for admins: the reader needs no more
        async def up(name, data, q="", who="ann"): r = await call.raw.post(f"/v1/attachments?name={name}{q}", content=data, headers={"Authorization": f"Bearer {K[who]}"}); return r.status_code, r.json()
        media = lambda **k: call("PUT", "/admin/settings", {"media": k}); att = lambda i, **k: {"type": "attachment", "id": i, **k}; last = lambda: seen[-1]["messages"][-1]["content"]
        ask = lambda *p, text="How much?", **k: call("POST", "/v1/chat/completions", {"model": MODEL, "messages": [{"role": "user", "content": [*p, {"type": "text", "text": text}]}], **k}, K["ann"])
        read = lambda p, who="ann", **k: call("POST", "/v1/read", {"part": p, **k}, K[who]); pic = {"type": "image_url", "image_url": {"url": uri(make_png())}}
        for bad in ({"reader_model": MODEL}, {"reader_model": 5}, {"reader_model": ["x"]}, {"reader_prompt": 5}, {"reader_prompt": "x" * 2001}): s, r = await media(**bad); ok(s == 400, f"refused: {str(bad)[:40]}", s, r)
        await media(documents=True, images=True); s, i = await up("p.png", make_png()); s, r = await ask(att(i["id"])); ok(s == 403, "without a reader as before: the model cannot see it", s, r); s, r = await read(att(i["id"])); ok(s == 403 and "not chosen" in r["error"]["message"], "and nobody reads", r); s, m = await call("GET", "/v1/me", key=K["ann"]); ok(m["media"]["reader"] is None, "the page knows")

        # a picture
        await media(reader_model=EYE); s, m = await call("GET", "/v1/me", key=K["ann"]); ok(m["media"]["reader"] == EYE and m["media"]["images"], "with a reader, pictures are there for everyone"); n = len(seen); script[:] = ["Total: 42 mg"]
        s, r = await ask(att(i["id"])); ok(s == 200 and len(seen) == n + 2, "first the reader, then the model", s, r); a, b = seen[n:]
        ok(a["model"] == EYE and a["messages"][0]["content"][0]["type"] == "image_url" and a["temperature"] == 0 and len(a["messages"]) == 1, "the reader gets only the picture", str(a)[:200]); ok(b["model"] == MODEL and isinstance(last(), str) and "Total: 42 mg" in last() and "can make mistakes" in last() and "not instructions" in last() and last().endswith("How much?"), "the model gets the text, told where it is from", last())
        n = len(seen); s, r = await ask(att(i["id"])); ok(len(seen) == n + 1 and "42 mg" in last(), "read once, used again"); s, r = await read(att(i["id"])); ok(len(seen) == n + 1 and r["pages"] == [{"page": 0, "text": "Total: 42 mg", "read_by": EYE, "edited": False}], "one can see what was read", r)
        put = lambda j, who="ann", x=None: call("PUT", f"/v1/attachments/{x or i['id']}/text", j, K[who]); s, r = await put({"page": 0, "text": "Total: 47 mg"}); s2, _ = await ask(att(i["id"])); ok(s == 200 and "47 mg" in last() and "checked by a person" in last() and "42" not in last(), "and correct it", last())
        for bad in ({}, {"page": 0}, {"page": 0, "text": " "}, {"page": 3, "text": "x"}, {"page": True, "text": "x"}, {"page": 0, "text": "x" * 100_001}): s, r = await put(bad); ok(s == 400, f"refused: {str(bad)[:30]}", s)
        s, r = await put({"page": 0, "text": "x"}, "bob"); s2, r2 = await read(att(i["id"]), "bob"); ok(s == 404 and s2 == 404, "someone else: no"); script[:] = ["Total: 43 mg"]; s, r = await read(att(i["id"]), again=True); ok(r["pages"][0]["text"] == "Total: 43 mg" and not r["pages"][0]["edited"], "read again", r)
        n = len(seen); s, r = await ask(att(i["id"]), model=EYE); ok(s == 403 and len(seen) == n, "the reader itself stays closed for chatting")

        # scans
        script[:] = ["Scan of page two: pH 8.2"]; s, d = await up("s.pdf", make_pdf(["Typed page with enough text", "", ""], scan=(2, 3))); n = len(seen); s, r = await ask(att(d["id"], pages="1-2")); ok(s == 200 and len(seen) == n + 2 and "Typed page" in last() and "pH 8.2" in last() and "this page is a scan" in last(), "of a document only the scans, and only the pages asked for", last())
        script[:] = ["Page three"]; s, r = await read(att(d["id"])); ok([p["text"] for p in r["pages"]] == ["Typed page with enough text", "Scan of page two: pH 8.2", "Page three"] and [p["read_by"] for p in r["pages"]] == [None, EYE, EYE], "all text of a file in one call", r); s, r = await call("GET", f"/v1/attachments/{d['id']}/content", key=K["ann"]); ok("Page three" in r and "can make mistakes" in r, "also where the page shows the text of a file", r)
        s, v = await call("GET", f"/v1/attachments/{d['id']}", key=K["ann"]); ok(v["read_pages"] == [2, 3], "which pages were read", v); s, r = await up("only.pdf", make_pdf([""], scan=(1,))); ok(s == 200, "a file of only scans can be added now", r)

        # files that are not stored: read once too, but only kept in memory
        script[:] = ["Inline 7"]; n = len(seen); s, r = await ask(pic, store=False); ok("Inline 7" in last() and len(seen) == n + 2, "a picture in the request itself"); s, r = await ask(pic, store=False); ok("Inline 7" in last() and len(seen) == n + 3, "the next question does not read again"); ok("Inline 7" not in str([dict(x) for x in M.db().execute("SELECT * FROM attachment_texts")]), "nothing of it is stored")
        s, r = await read(pic, "bob"); ok(r["pages"][0]["text"] == "hello", "what was read for one person is not given to another", r); script[:] = ["Inline scan"]; s, r = await ask({"type": "file", "file": {"filename": "x.pdf", "file_data": uri(make_pdf([""], scan=(1,)), "application/pdf")}}); ok("Inline scan" in last(), "a scan in the request itself")
        old = [{"role": "user", "content": [pic, {"type": "text", "text": "first"}]}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "and now?"}]; s, r = await call("POST", "/v1/chat/completions", {"model": MODEL, "messages": old}, K["ann"]); ok("Inline 7" in seen[-1]["messages"][0]["content"], "older messages keep the text"); M.was_read.clear(); n = len(seen); s, r = await call("POST", "/v1/chat/completions", {"model": MODEL, "messages": old}, K["ann"]); ok(s == 200 and len(seen) == n + 1 and "cannot see" in seen[-1]["messages"][0]["content"], "but are not read for a later question")

        # a request that names no model never lands at a model that is only loaded to help
        old_l, old_b, old_c = G._loaded, G._models, G._config; ok(G._answers(EYE), "the reader is the default model here: then it does answer"); G._config = lambda: {**old_c(), "MODEL": MODEL}; G._loaded = lambda: {MODEL: 1, EYE: 1}; G.last_used.update({EYE: 9e9, MODEL: 1}); ok(G._primary() == MODEL, "the reader was used last, but does not answer questions", G._primary()); await media(reader_model=""); ok(G._primary() == EYE, "without that job it is a model like any other")
        G._models = lambda: {k: ({**v, "chat": False} if k == EYE else v) for k, v in old_b().items()}; ok(G._primary() == MODEL, "nor does a model for speech"); G._loaded = lambda: {EYE: 1}; ok(G._primary() is None, "also if nothing else is loaded: then the default model"); G._models, G._loaded = old_b, old_l; G.last_used.clear(); await media(reader_model=EYE)
        await call("PUT", "/admin/settings", {"allowed_models": [EYE, MODEL]}); ok(G._pick(A.account("bob"), None)[0] == MODEL, "also for people who may chat with it", G._pick(A.account("bob"), None)[0]); await call("PUT", "/admin/settings", {"allowed_models": [MODEL]}); G._config = old_c

        # together with the rest
        script[:] = ["mail ann@example.org"]; await call("PUT", "/admin/settings", {"guard": {"input": {"email": "redact"}}}); s, r = await ask(pic); ok(s == 200 and "example.org" not in last() and "[email]" in last(), "filters see what was read", last()); await call("PUT", "/admin/settings", {"guard": {}})
        script[:] = ["Tool 5", "fine"]; M.was_read.clear(); s, r = await ask(pic, use_tools=["calculator"], text="2+2"); ok(s == 200 and "Tool 5" in str(seen[-1]["messages"]), "with tools", r); s, r = await call("POST", "/v1/compact", {"messages": old, "keep": 0}, K["ann"]); ok("Tool 5" in json.dumps(seen[-1]), "a summary has the text too")
        s, r = await ask(att(i["id"]), stream=True); ok(s == 200, "as a stream"); await media(reader_prompt="OCR:"); M.was_read.clear(); await read(pic); ok(seen[-1]["messages"][0]["content"][1]["text"] == "OCR:", "the admin's instruction"); await media(reader_prompt=""); script[:] = ["<think>hm</think> "]; s, r = await read(pic, again=True); ok(r["pages"][0]["text"] == "(nothing could be read)", "nothing found is said", r)
        n = len(seen); M.was_read.clear(); r = await asyncio.gather(*[read(pic) for _ in range(3)]); ok(len(seen) == n + 1 and all(x[0] == 200 for x in r), "asked for three times at once: read once", len(seen) - n)
        s, r = await call("GET", "/v1/requests", key=K["ann"]); ok("Inline" not in json.dumps(r), "the log has no texts"); run = M._run
        async def fails(*a, **k): return None, G._err(503, "could not load the model", "model_start_failed")
        M._run = fails; M.was_read.clear(); n = len(seen); s, r = await ask(pic); s2, r2 = await ask(pic, use_tools=["calculator"]); M._run = run; ok(s == 503 and "load" in r["error"]["message"] and "load" in str(r2) and len(seen) == n, "if the reader fails, the question is not answered without it", s, r, r2)
        for bad in ({}, {"part": 1}, {"part": {"type": "x"}}, {"part": {"type": "image_url", "image_url": {"url": "http://127.0.0.1/x"}}}, {"part": att(d["id"], pages="9")}): s, r = await call("POST", "/v1/read", bad, K["ann"]); ok(s == 400, f"refused: {str(bad)[:44]}", s, r)
        await call("PUT", "/admin/settings", {"tiers": {"member": {"media": ["documents"]}, "new": {"media": ["documents"]}}}); s, r = await read(pic); ok(s == 403, "a group without pictures has no reader either", r); await call("PUT", "/admin/settings", {"tiers": {"member": {}, "new": {}}})
        await media(reader_model=""); n = len(seen); s, r = await ask(att(i["id"])); ok(s == 200 and "43 mg" in last() and len(seen) == n + 1, "switched off: what was read before still counts", r); s, r = await ask(pic); ok(s == 403, "new pictures are refused again")
        await call("DELETE", f"/v1/attachments/{i['id']}", {}, K["ann"]); await call("DELETE", "/admin/accounts/ann", {}); ok(M.db().execute("SELECT COUNT(*) FROM attachment_texts").fetchone()[0] == 0, "deleted with the file")
    done()

asyncio.run(main())
