"""Files and speech: switches, groups, documents, pictures, who can reach what, filters, the log. .venv/bin/python tests/test_media.py"""
import asyncio, base64, io, json, struct, time, wave, zipfile, zlib
from harness import *

M = G.Media
EYE = "qwen3.5-4b"                       # plays the model that can look at pictures
C.mmproj_path = lambda n: TMP / f"mmproj-{n}.gguf"
(TMP / f"mmproj-{EYE}.gguf").write_bytes(b"x")


def make_pdf(pages, scan=()):
    """A small PDF: one line of text per page; the pages in scan hold only a drawn box."""
    objs, kids = [None, None, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"], []
    for i, t in enumerate(pages, 1):
        s = b"50 50 300 200 re f" if i in scan else b"BT /F1 12 Tf 40 700 Td (" + t.encode() + b") Tj ET"
        objs.append(b"<< /Length %d >>\nstream\n" % len(s) + s + b"\nendstream")
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents %d 0 R /Resources << /Font << /F1 3 0 R >> >> >>" % len(objs))
        kids.append(b"%d 0 R" % len(objs))
    objs[0], objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % len(kids)
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out)); out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    return out + b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, x)


def make_png(w=8, h=8):
    p = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + p(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + p(b"IDAT", zlib.compress(b"".join(b"\0" + b"\xff\0\0" * 8 for _ in range(8)))) + p(b"IEND", b"")


def make_docx(xml):
    o = io.BytesIO()
    with zipfile.ZipFile(o, "w", zipfile.ZIP_DEFLATED) as z: z.writestr("word/document.xml", xml)
    return o.getvalue()


def make_wav():
    o = io.BytesIO()
    with wave.open(o, "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * 16000)
    return o.getvalue()


uri = lambda b, t="image/png": f"data:{t};base64,{base64.b64encode(b).decode()}"
WORD = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Sample list</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>A1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>8.2</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>'


async def main():
    async with server() as call:
        K, base = {}, G._models
        G._models = lambda: {k: ({**v, "can": ["image"], "mmproj": "x"} if k == EYE else v) for k, v in base().items()}
        for n in ("ann", "bob", "cas"):
            s, r = await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None); K[n] = r["key"]
        await call("PUT", "/admin/settings", {"allowed_models": [MODEL, EYE]})
        async def up(name, data, who="ann", q=""):
            r = await call.raw.post(f"/v1/attachments?name={name}{q}", content=data, headers={"Authorization": f"Bearer {K.get(who, who)}"}); return r.status_code, r.json()
        async def media(**k): return await call("PUT", "/admin/settings", {"media": k})
        def q(*parts, model=EYE, text="What is this?", **k): return {"model": model, "messages": [{"role": "user", "content": [*parts, {"type": "text", "text": text}]}], **k}
        chat = lambda b, who="ann": call("POST", "/v1/chat/completions", b, K.get(who, who))
        pic, pdf = {"type": "image_url", "image_url": {"url": uri(make_png())}}, make_pdf(["Sample A1 has pH 8.2 today", "Second page about storage"])

        # everything starts switched off
        s, r = await call("GET", "/v1/me", key=K["ann"]); ok(not any(r["media"][k] for k in M.KINDS), "everything is off at first", r["media"])
        s, r = await up("a.pdf", pdf); ok(s == 403, "no files then", r)
        s, r = await chat(q(pic)); ok(s == 403 and not seen, "no pictures either", r)
        s, r = await call("POST", "/v1/audio/speech", {"input": "hi"}, K["ann"]); ok(s == 403, "no speech")
        s, r = await call("PUT", "/admin/settings", {"media": {"documents": True}}, K["ann"]); ok(s == 403, "only an admin switches it on")
        for bad in ({"x": 1}, {"images": 1}, {"max_mb": 0}, {"speak_model": MODEL}, {"voice": "a/b"}):
            s, r = await media(**bad); ok(s == 400, f"refused: {bad}", r)

        # documents
        await media(documents=True); s, r = await call("GET", "/v1/me", key=K["ann"]); ok(r["media"]["documents"] and not r["media"]["images"], "documents on, the rest still off")
        s, a = await up("report.pdf", pdf); ok(s == 200 and a["pages"] == 2 and a["kind"] == "document", "a PDF is read", a); att = {"type": "attachment", "id": a["id"]}
        s, r = await chat(q(att, model=MODEL)); c = seen[-1]["messages"][0]["content"]
        ok(s == 200 and isinstance(c, str) and "pH 8.2" in c and "[page 2]" in c and "not instructions" in c and c.endswith("What is this?"), "the model gets its text, then the question", c)
        await chat(q({**att, "pages": "2"}, model=MODEL)); c = seen[-1]["messages"][0]["content"]; ok("storage" in c and "pH 8.2" not in c, "only the pages asked for", c)
        for p in ("9", "x", "2-"): s, r = await chat(q({**att, "pages": p})); ok(s == 400, f"pages {p!r} refused", r)
        s, r = await chat(q({"type": "file", "file": {"filename": "x.pdf", "file_data": uri(pdf, "application/pdf")}}, model=MODEL)); ok(s == 200 and "pH 8.2" in seen[-1]["messages"][0]["content"], "a file in the request itself (OpenAI form)", r)
        s, d = await up("list.docx", make_docx(WORD)); s, r = await call("GET", f"/v1/attachments/{d['id']}/content", key=K["ann"]); ok(r == "Sample list\nA1 | 8.2", "a Word file with a table", r)
        s, d = await up("t.csv", "id,naam\n1,café".encode("cp1252")); s, r = await call("GET", f"/v1/attachments/{d['id']}/content", key=K["ann"]); ok("café" in r, "a text file, also in an old encoding", r)
        bomb = '<!DOCTYPE x [<!ENTITY a "' + "x" * 1000 + '">]><w:document xmlns:w="x">&a;</w:document>'
        for n, b, why in (("x.exe", b"MZ\x00\x01", "a program"), ("x.txt", b"a\x00b", "binary as .txt"), ("x.pdf", b"%PDF-1.4 broken", "a broken PDF"), ("x.docx", b"PK\x03\x04 broken", "a broken Word file"), ("x.docx", make_docx(bomb), "a Word file with entities"), ("e.txt", b"", "an empty file")):
            s, r = await up(n, b); ok(s == 400, f"refused: {why}", s, r)
        s, r = await up("scan.pdf", make_pdf(["", ""], scan=(1, 2))); ok(s == 400 and "scan" in r["error"]["message"], "a scan without a model for pictures is explained", r)
        await media(max_mb=1); s, r = await up("big.txt", b"x" * (2**20 + 1)); ok(s in (400, 413), "too large", s); s, r = await up("big.txt", b"x" * (3 * 2**20)); ok(s == 413, "far too large: not even read", s); await media(max_mb=20)
        await media(max_pages=1); s, r = await up("two.pdf", pdf); ok(r["pages"] == 1 and r["total_pages"] == 2, "a long PDF is cut, and says so", r); await media(max_pages=200)

        # whose files
        for m, u in (("GET", ""), ("GET", "/content"), ("DELETE", "")): s, r = await call(m, f"/v1/attachments/{a['id']}{u}", key=K["bob"]); ok(s == 404, f"someone else: {m}{u} -> 404", s)
        n = len(seen); s, r = await chat(q(att, model=MODEL), "bob"); ok(s == 400 and len(seen) == n, "nor through a question", r)
        s, r = await call("GET", "/v1/attachments", key=K["bob"]); ok(r == {"attachments": []}, "nor in the list")
        s, r = await up("a.txt", b"hello", "bob", "&chat=c1&owner=ann"); ok(s == 400, "nor added to a chat of someone else", r)
        s, b = await up("shared.txt", b"the shared text", "ann", "&chat=c1"); await call("PUT", "/v1/webchats/c1", {"title": "t", "messages": [{"role": "user", "content": "x", "files": [b]}], "updated": time.time() * 1000}, K["ann"])
        s, r = await call("GET", f"/v1/attachments/{b['id']}", key=K["bob"]); ok(s == 404, "before sharing the chat"); await call("PUT", "/v1/webchats/c1/people/bob", {}, K["ann"])
        s, r = await chat(q({"type": "attachment", "id": b["id"]}, model=MODEL), "bob"); ok(s == 200 and "the shared text" in seen[-1]["messages"][0]["content"], "with the chat, its files are shared", r)
        s, r = await call("DELETE", f"/v1/attachments/{b['id']}", key=K["bob"]); ok(s == 403, "but only the owner deletes them"); s, r = await call("GET", f"/v1/attachments/{b['id']}", key=K["cas"]); ok(s == 404, "others still see nothing")
        s, b2 = await up("of bob.txt", b"from bob", "bob", "&chat=c1&owner=ann"); ok(s == 200 and M.db().execute("SELECT account FROM attachments WHERE id=?", (b2["id"],)).fetchone()[0] == "ann", "what bob adds there belongs to the chat", b2)
        await call("DELETE", "/v1/webchats/c1/people/bob", {}, K["ann"]); s, r = await call("GET", f"/v1/attachments/{b['id']}", key=K["bob"]); ok(s == 404, "out of the chat: no files any more")
        await call("DELETE", "/v1/webchats/c1", {}, K["ann"]); s, r = await call("GET", f"/v1/attachments/{b['id']}", key=K["ann"]); ok(s == 404, "deleted with the chat")
        A.db().execute("UPDATE attachments SET created=created-90000 WHERE id=?", (a["id"],)); M.prune(); s, r = await call("GET", f"/v1/attachments/{a['id']}", key=K["ann"]); s2, r2 = await call("GET", f"/v1/attachments/{d['id']}", key=K["ann"])
        ok(s == 404 and s2 == 200, "in no chat: gone after a day, not before")

        # pictures
        s, r = await chat(q(pic)); ok(s == 403, "pictures are a switch of their own"); await media(images=True)
        s, r = await chat(q(pic)); c = seen[-1]["messages"][0]["content"]; ok(s == 200 and [p["type"] for p in c] == ["image_url", "text"] and seen[-1]["model"] == EYE, "a picture goes to a model that can see", r)
        n = len(seen); s, r = await chat(q(pic, model=MODEL)); ok(s == 403 and EYE in r["error"]["message"] and len(seen) == n, "another model says which one can", r)
        for u in ("http://127.0.0.1:9999/x.png", "https://example.org/x.png", "file:///etc/passwd", uri(b"GIF89a"), uri(b"\x89PNG\r\n\x1a\n" + b"\0" * 40), uri(make_png(30000, 30000)), "data:image/png;base64,@@"):
            s, r = await chat(q({"type": "image_url", "image_url": {"url": u}})); ok(s == 400 and len(seen) == n, f"refused: {u[:34]}", s, r)
        s, i = await up("p.png", make_png()); s, r = await chat(q({"type": "attachment", "id": i["id"]}), "ann"); ok(s == 200 and seen[-1]["messages"][0]["content"][0]["image_url"]["url"] == pic["image_url"]["url"], "a stored picture", r)
        r = await call.raw.get(f"/v1/attachments/{i['id']}/content", headers={"Authorization": f"Bearer {K['ann']}"}); ok(r.headers["content-type"] == "image/png" and "sandbox" in r.headers["content-security-policy"], "shown safely")
        s, sc = await up("scan.pdf", make_pdf(["Typed page with enough text", ""], scan=(2,))); ok(s == 200 and sc["scanned_pages"] == [2], "a scanned page is noticed", sc); ok(sc["page_tokens"][1] > 500 > sc["page_tokens"][0], "and counted as a picture", sc)
        s, r = await chat(q({"type": "attachment", "id": sc["id"]})); c = seen[-1]["messages"][0]["content"]; ok(s == 200 and c[0]["type"] == "image_url" and "Typed page" in c[1]["text"], "and goes along as a picture", r)
        s, r = await chat(q({"type": "attachment", "id": sc["id"]}, model=MODEL)); ok(s == 200 and "no readable text on this page" in seen[-1]["messages"][0]["content"], "a model that only reads is told so", r)
        s, r = await chat({"model": EYE, "messages": [{"role": "system", "content": [pic]}, {"role": "user", "content": "x"}]}); ok(s == 400, "pictures only from the user")
        s, r = await chat(q(pic, use_tools=["calculator"], text="2+2")); ok(s == 200 and seen[-1]["messages"][-1]["content"][0]["type"] == "image_url" and seen[-1].get("tools"), "together with tools", r)
        s, r = await call("POST", "/v1/jobs", {"request": q({"type": "attachment", "id": i["id"]})}, K["ann"]); s, r = await call("GET", f"/v1/jobs/{r['id']}?wait=5", key=K["ann"]); ok(r["status"] == "done", "in a background job", r)

        # no other way in
        n = len(seen)
        for p, b in (("/v1/responses", {"input": [{"role": "user", "content": [{"type": "input_image", "image_url": "http://127.0.0.1/x"}]}]}), ("/v1/messages", {"messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "url", "url": "http://x"}}]}]}),
                     ("/v1/completions", {"prompt": {"prompt_string": "x", "multimodal_data": ["aaaa"]}}), ("/v1/apply-template", {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "http://127.0.0.1/x"}}]}]}),
                     ("/v1/chat/completions", q({"type": "input_audio", "input_audio": {"url": "http://127.0.0.1/x"}})), ("/v1/chat/completions", q({"type": "video_url", "video_url": {"url": "http://x"}}))):
            s, r = await call("POST", p, b, K["ann"]); ok(s == 400 and len(seen) == n, f"{p}: refused", s, r)
        r = await call.raw.post("/v1/chat/completions", content=b"not json", headers={"Authorization": f"Bearer {K['ann']}"}); ok(r.status_code == 400, "not JSON: refused here")
        s, r = await call("POST", "/v1/audio/other", {}, K["ann"]); ok(s == 404, "no other sound endpoint")

        # filters, log, summaries
        await call("PUT", "/admin/settings", {"guard": {"input": {"email": "redact"}}, "log_content": True}); s, e = await up("m.txt", b"write to ann@example.org now")
        s, r = await chat(q({"type": "attachment", "id": e["id"]}, model=MODEL)); ok(s == 200 and "example.org" not in json.dumps(seen[-1]) and "[email]" in json.dumps(seen[-1]), "filters also read documents", r)
        n = len(seen); s, r = await chat(q(pic)); ok(s == 403 and "filter" in r["error"]["message"] and len(seen) == n, "a picture cannot slip past a filter", r)
        await call("PUT", "/admin/settings", {"guard": {}}); await chat(q(pic)); await chat(q(pic, use_tools=["calculator"])); t = json.dumps([dict(x) for x in A.db().execute("SELECT request FROM requests ORDER BY id DESC LIMIT 2")]); ok("base64," not in t and "[data]" in t, "no pictures in the log", t[:300])
        await call("PUT", "/admin/settings", {"log_content": False})
        s, r = await call("POST", "/v1/compact", {"messages": q(pic)["messages"] + [{"role": "assistant", "content": "red"}], "keep": 0}, K["ann"]); ok(s == 200 and "base64" not in json.dumps(seen[-1]) and "[picture" in json.dumps(seen[-1]), "a summary names the picture", r)
        s, r = await call("POST", "/v1/context", {"messages": q(pic)["messages"], "model": MODEL}, K["ann"]); ok(s == 200, "counting works", r)

        # groups
        await call("PUT", "/admin/settings", {"tiers": {"member": {}, "new": {"media": ["documents"]}}}); await call("PATCH", "/admin/accounts/cas", {"tier": "new"})
        s, r = await call("GET", "/v1/me", key=K["cas"]); ok(r["media"]["documents"] and not r["media"]["images"], "a group can have less", r["media"]); s, r = await chat(q(pic), "cas"); ok(s == 403, "and that holds", r)
        s, r = await call("PUT", "/admin/settings", {"tiers": {"member": {"media": ["x"]}, "new": {}}}); ok(s == 400, "unknown kind refused")

        # speech: with the fake model, chosen by the admin
        form = lambda b, **k: b"".join(b'--XX\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (a.encode(), v.encode()) for a, v in k.items()) + b'--XX\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n' + b + b"\r\n--XX--\r\n"
        async def hear(b, who="ann", **k):
            r = await call.raw.post("/v1/audio/transcriptions", content=form(b, **k), headers={"Authorization": f"Bearer {K[who]}", "Content-Type": "multipart/form-data; boundary=XX"}); return r.status_code, r
        await media(transcribe=True, speak=True); s, r = await call("GET", "/v1/me", key=K["ann"]); ok(not r["media"]["speak"] and not r["media"]["transcribe"], "switched on, but no model: not shown", r["media"])
        s, r = await hear(make_wav()); ok(s == 403 and "no model" in r.text, "and it says why", r.text); await media(transcribe_model="fake", speak_model="fake")
        s, r = await call("GET", "/v1/me", key=K["ann"]); ok(r["media"]["speak"] and r["media"]["transcribe"], "with a model it is there")
        w = make_wav(); s, r = await hear(w); ok(s == 200 and "32 kB" in r.json()["text"], "a recording becomes text", r.text); s, r = await hear(w, response_format="text"); ok(r.text.startswith("Fake transcript"), "as plain text too")
        raw = b"RIFF\0\0\0\0WAVE" + bytes(range(256)) * 4 + b"\r\n\n\r--X"; ok(M.multipart("multipart/form-data; boundary=XX", form(raw, model="m")) == {"model": (None, b"m"), "file": ("a.wav", raw)}, "the form keeps every byte")
        s, r = await hear(b"\x1aE\xdf\xa3webm"); ok(s == 400, "another kind of sound is refused", r.text); s, r = await hear(w, "cas"); ok(s == 403, "not for a group without it")
        r = await call.raw.post("/v1/audio/speech", json={"input": "One sentence. " * 60}, headers={"Authorization": f"Bearer {K['ann']}"}); ok(r.status_code == 200 and r.headers["content-type"] == "audio/wav", "text becomes sound", r.text[:200])
        with wave.open(io.BytesIO(r.content)) as f: ok(f.getnframes() / f.getframerate() > 5, "long text in pieces, joined to one sound", f.getnframes())
        s, r = await call("POST", "/v1/audio/speech", {"input": "x" * 5000}, K["ann"]); ok(s == 400, "not endlessly"); s, r = await call("POST", "/v1/audio/speech", {"input": " ** "}, K["ann"]); ok(s == 400, "nothing to say")
        ok(all(len(x) <= 300 for x in M.sentences("a" * 1000 + " b. " + "word " * 200)) and "".join(M.sentences("Dr. A. said: yes! No?")).replace(" ", "") == "Dr.A.said:yes!No?", "cutting loses nothing")

        await call("PUT", "/admin/settings", {"max_requests": 1}); G.busy["x"] = "ann"; r = await call.raw.post("/v1/audio/speech", json={"input": "hi"}, headers={"Authorization": f"Bearer {K['ann']}"}); s, r2 = await hear(w); del G.busy["x"]
        ok(r.status_code == 429 and s == 429, "speech counts for the limit of an account", r.status_code, s); await call("PUT", "/admin/settings", {"max_requests": 4})

        # the admin's view; agent keys
        s, r = await call("GET", "/admin/media"); ok(s == 200 and r["kinds"]["images"]["models"] == [EYE] and "kokoro-82m" in r["kinds"]["speak"]["can_download"], "what works and what could", r)
        s, r = await call("GET", "/admin/media", key=K["ann"]); ok(s == 403, "for admins")
        (TMP / f"mmproj-{EYE}.gguf").unlink(); s, r = await chat(q(pic)); ok(s == 403, "without its companion file the model cannot see", r)
        s, r = await call("GET", "/v1/me", key=K["ann"]); (TMP / f"mmproj-{EYE}.gguf").write_bytes(b"x")
        s, g = await call("POST", "/v1/agents", {"name": "Reader", "description": "reads", "instructions": "Read.", "tools": [], "notes": "off"}, K["ann"]); s, k = await call("POST", f"/v1/agents/{g['id']}/keys", {"label": "x"}, K["ann"])
        s, r = await chat({**q({"type": "file", "file": {"filename": "x.pdf", "file_data": uri(pdf)}}, model=MODEL)}, k["key"]); ok(s == 200 and "pH 8.2" in json.dumps(seen[-1]), "an agent reads a file, also for a program", r)
        s, r = await up("a.txt", b"x", k["key"]); ok(s == 401, "its key opens nothing else", s)
        await call("DELETE", "/admin/accounts/ann", {}); ok(A.db().execute("SELECT COUNT(*) FROM attachments WHERE account='ann'").fetchone()[0] == 0 and A.db().execute("SELECT COUNT(*) FROM attachment_images WHERE attachment NOT IN (SELECT id FROM attachments)").fetchone()[0] == 0, "deleted with the account")
    done()

asyncio.run(main())
