"""What is kept: temporary chats, "store": false, deleting old chats, files in a folder, and the facts on the page Your data. .venv/bin/python tests/test_history.py"""
import asyncio, base64, json, os, time
from harness import *
from files import make_pdf, make_png
import safety

H = G.Hist


async def main():
    async with server() as call:
        K = {}
        for n in ("ann", "bob"):
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None); K[n] = r["key"]
        ann = lambda m, p, b=None, **h: call(m, p, b, K["ann"], **h)
        everything = lambda: "\n".join(str(tuple(r)) for (t,) in A.db().execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() for r in A.db().execute(f"SELECT * FROM {t}").fetchall())
        ask = lambda t, **k: {"model": MODEL, "messages": [{"role": "user", "content": t}], **k}
        s, me = await ann("GET", "/v1/me"); ok(me["history"] == "choice", "people choose, at first")
        for bad in ({"x": 1}, {"mode": "maybe"}, {"days": -1}, {"days": True}): s, r = await call("PUT", "/admin/settings", {"history": bad}); ok(s == 400, f"refused: {bad}")

        # "store": false leaves no trace, even when the log keeps texts
        await call("PUT", "/admin/settings", {"log_content": True}); await ann("POST", "/v1/chat/completions", ask("normal words")); ok("normal words" in everything(), "normally the log has it, if the admin switched that on")
        for k in ({}, {"stream": True}, {"use_tools": ["calculator"]}, {"use_tools": ["calculator"], "stream": True}):
            script[:] = ["secret answer"]; s, r = await ann("POST", "/v1/chat/completions", ask("secret question", store=False, **k)); ok(s == 200 and "store" not in seen[-1] and not any(x in everything() for x in ("secret question", "secret answer")), f"store: false, {k or 'plain'}: nothing is kept", s, r)
        script[:] = ["secret answer"]; s, r = await ann("POST", "/v1/chat/completions", ask("secret question", store=False, stream=True), **{"X-Keep-Running": "1", "X-Client-Id": "temp-chat-1"}); ok("secret" in str(r) and "secret" not in everything(), "nor an answer that could be picked up later"); s, r = await ann("GET", "/v1/live/temp-chat-1"); ok(s == 404, "so it is not there")
        script[:] = ["kept"]; await ann("POST", "/v1/chat/completions", ask("q", stream=True), **{"X-Keep-Running": "1", "X-Client-Id": "normal-chat"}); s, r = await ann("GET", "/v1/live/normal-chat"); ok(s == 200, "a normal one is"); script[:] = ["sum"]; s, r = await ann("POST", "/v1/compact", {"messages": [{"role": "user", "content": "secret question"}, {"role": "assistant", "content": "x"}], "keep": 0, "store": False}); ok(s == 200 and "secret question" not in everything(), "also when it is shortened", r)
        s, r = await ann("POST", "/v1/jobs", {"request": ask("secret job"), "store": False}); j = r["id"]; s, r = await ann("GET", f"/v1/jobs/{j}?wait=5"); ok(r["status"] == "done" and "secret job" not in everything(), "a job: the question goes when the answer is there", r)
        A.db().execute("UPDATE jobs SET finished=finished-90000"); A.jobs_prune(); ok((await ann("GET", f"/v1/jobs/{j}"))[0] == 404, "and the rest after a day")
        script[:] = ["a", "b"]; s, r = await ann("POST", "/v1/batches", {"task": {"instructions": "x"}, "inputs": ["secret one", "secret two"], "store": False}); b = r["id"]; s, r = await ann("GET", f"/v1/batches/{b}?wait=8"); ok(r["status"] == "done" and r["ok"] == 2 and "secret one" not in everything(), "a batch too", r); s, r = await ann("GET", f"/v1/batches/{b}/results"); ok(len(r["results"]) == 2, "its answers can still be read")
        s, r = await ann("POST", "/v1/jobs", {"request": ask("x"), "store": "no"}); ok(s == 400, "only true or false"); await call("PUT", "/admin/settings", {"history": {"mode": "on"}}); script[:] = ["x"]; await ann("POST", "/v1/chat/completions", ask("must be logged", store=False)); ok("must be logged" in everything(), "always kept: then nobody can leave the log"); await call("PUT", "/admin/settings", {"history": {"mode": "choice"}, "log_content": False})

        # files of a temporary chat
        await call("PUT", "/admin/settings", {"media": {"documents": True, "images": True}}); r = await call.raw.post("/v1/attachments?name=r.pdf&keep=0", content=make_pdf(["Sample A1 has pH 8.2 today", "Page two"]), headers={"Authorization": "Bearer " + K["ann"]}); v = r.json(); ok(v["pages"] == 2 and "id" not in v and A.db().execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0, "a file can be looked at without keeping it", v)
        script[:] = ["x"]; s, r = await ann("POST", "/v1/chat/completions", {"model": MODEL, "store": False, "messages": [{"role": "user", "content": [{"type": "file", "file": {"filename": "r.pdf", "file_data": "data:application/pdf;base64," + base64.b64encode(make_pdf(["Sample A1 has pH 8.2 today", "Page two"])).decode()}, "pages": "1"}, {"type": "text", "text": "?"}]}]}); ok(s == 200 and "pH 8.2" in seen[-1]["messages"][0]["content"] and "Page two" not in seen[-1]["messages"][0]["content"], "and sent along with the question", r)

        # nothing kept at all
        doc = {"title": "old", "messages": [{"role": "user", "content": "old text"}], "updated": time.time() * 1000}; await ann("PUT", "/v1/webchats/c1", doc); s, c = await ann("POST", "/v1/chats", {"title": "api"}); await call("PUT", "/admin/settings", {"history": {"mode": "off"}})
        s, r = await ann("PUT", "/v1/webchats/c2", doc); s2, r2 = await ann("POST", "/v1/chats", {}); s3, r3 = await ann("PUT", "/v1/webchats/c1", doc); ok([s, s2, s3] == [403] * 3 and r["error"]["type"] == "history_off", "switched off: no chat is stored", r); s, r = await ann("GET", "/v1/webchats"); ok(len(r["chats"]) == 1, "what is there can still be read"); s, r = await ann("DELETE", "/v1/webchats/c1", {}); ok(s == 200, "and deleted")
        script[:] = ["x"]; await ann("POST", "/v1/chat/completions", ask("q2", stream=True), **{"X-Keep-Running": "1", "X-Client-Id": "normal-cha2"}); ok((await ann("GET", "/v1/live/normal-cha2"))[0] == 404, "no answers are kept either"); r = await call.raw.post("/v1/attachments?name=a.txt&chat=c9", content=b"x", headers={"Authorization": "Bearer " + K["ann"]}); ok(r.status_code == 403, "nor files with a chat"); await call("PUT", "/admin/settings", {"history": {"mode": "choice"}})

        # old chats
        for c_ in ("new", "old"): await ann("PUT", f"/v1/webchats/{c_}", doc)
        r = await call.raw.post("/v1/attachments?name=a.txt&chat=old", content=b"file of old", headers={"Authorization": "Bearer " + K["ann"]}); await ann("PUT", "/v1/webchats/old/people/bob", {}); A.db().execute("UPDATE items SET updated=updated-11*86400 WHERE name='old'"); A.db().execute("UPDATE chats SET updated=updated-11*86400"); H.prune(); ok(len((await ann("GET", "/v1/webchats"))[1]["chats"]) == 2, "without a limit nothing is deleted")
        await call("PUT", "/admin/settings", {"history": {"days": 10}}); H.prune(); s, r = await ann("GET", "/v1/webchats"); ok([x["id"] for x in r["chats"]] == ["new"] and "file of old" not in everything() and A.db().execute("SELECT COUNT(*) FROM chat_people").fetchone()[0] == 0 and (await ann("GET", "/v1/chats"))[1]["chats"] == [], "older than the admin keeps: gone, with files and sharing", r)

        # pictures in a folder of their own
        d = TMP / "files"; C.ENV.write_text(f"FILES_DIR={d}\n"); up = lambda n, b, q="": call.raw.post(f"/v1/attachments?name={n}{q}", content=b, headers={"Authorization": "Bearer " + K["ann"]}); i = (await up("p.png", make_png())).json(); fs = [f for f in d.rglob("*") if f.is_file()]
        ok(len(fs) == 1 and fs[0].read_bytes() == make_png() and oct(fs[0].stat().st_mode)[-3:] == "600" and oct(fs[0].parent.stat().st_mode)[-3:] == "700", "in the folder, only for the owner", fs); ok(A.db().execute("SELECT LENGTH(data) FROM attachment_images").fetchone()[0] == 0, "not in the database"); r = await call.raw.get(f"/v1/attachments/{i['id']}/content", headers={"Authorization": "Bearer " + K["ann"]}); ok(r.content == make_png(), "and read back"); s, r = await call("GET", f"/v1/attachments/{i['id']}/content", key=K["bob"]); ok(s == 404, "not by someone else")
        os.rename(d, str(d) + "x"); r = await call.raw.get(f"/v1/attachments/{i['id']}/content", headers={"Authorization": "Bearer " + K["ann"]}); ok(r.status_code == 400 and "FILES_DIR" in r.text, "the folder is gone: said so", r.text); os.rename(str(d) + "x", d); await ann("DELETE", f"/v1/attachments/{i['id']}", {}); ok(not [f for f in d.rglob("*") if f.is_file()], "deleted means deleted"); C.ENV.unlink()

        # what people are told
        s, r = await ann("GET", "/v1/data"); ok(s == 403, "only when the admin shows it"); await call("PUT", "/admin/settings", {"show_data": True, "data_show": ["safety", "kept"]}); s, r = await ann("GET", "/v1/data"); ok(s == 200 and "folder" not in r and "leaves" not in r and "server" not in r and r["safety"] and not any("do" in x for x in r["safety"]), "the parts the admin chose, without advice for admins", list(r)); s, r2 = await call("GET", "/v1/data"); ok("folder" in r2 and any("do" in x for x in r2["safety"]), "an admin sees all of it")
        k = {x["what"]: x["long"] for x in r["kept"]}; ok("10 days" in k["Chats"] and "never stored" in k["Temporary chats"], "with the limits that really hold", k); s, r = await call("PUT", "/admin/settings", {"data_show": ["x"]}); ok(s == 400, "unknown part refused"); f = {x["id"]: x for x in r2["safety"]}; ok(f["folder"]["state"] == "good" and f["backups"]["state"] == "warn" and f["log"]["value"] == "Not stored.", "facts of this server", f)
        os.chmod(TMP / "data", 0o755); os.chmod(TMP, 0o755); ok(safety.private(TMP / "data") is False, "a folder others can open is noticed"); os.chmod(TMP / "data", 0o700); f = {x["id"]: x["state"] for x in safety.facts(TMP, TMP, "0.0.0.0", False, "x")}; ok(f["network"] == "bad", "and an open network without HTTPS"); f = {x["id"]: x["state"] for x in safety.facts(TMP, TMP, "127.0.0.1", True, "x")}; ok(f["network"] == "good", "HTTPS in front is fine")
    done()

asyncio.run(main())
