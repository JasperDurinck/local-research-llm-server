"""Sign-in, isolation between accounts, log, usage, limits, context, models, manifest, fake model."""
import asyncio, json, os, time
from urllib.parse import parse_qs, urlsplit
from harness import *
import manifest as M


async def main():
    async with server() as call:
        raw = call.raw; web = {"X-LLM-Web": "1"}; tok = A.registration_token(); msg = lambda t="hi", **k: {"messages": [{"role": "user", "content": t}], **k}
        async def browser(method, path, body=None, cookie=None, **h):
            raw.cookies.clear()
            r = await raw.request(method, path, json=body, headers={**h, **({"Cookie": cookie} if cookie else {})}); return r
        cook = lambda r: r.headers.get("set-cookie", "").split(";")[0]
        # accounts and sign-in
        s, r = await call("POST", "/v1/register", {"name": "boss", "token": "master-key", "password": "a long password"}, None); ok(s == 200 and r["role"] == "admin", "master key registers an admin", r)
        s, r = await call("POST", "/v1/register", {"name": "ann", "token": tok, "password": "correct horse"}, None); ok(r["role"] == "user", "token registers a user"); KA = r["key"]
        s, r = await call("POST", "/v1/register", {"name": "bob", "token": tok, "password": "battery staple"}, None); KB = r["key"]
        s, r = await call("POST", "/v1/register", {"name": "eve", "token": tok, "password": "short"}, None); ok(s == 400, "short password refused")
        r = await browser("POST", "/v1/login", {"name": "ann", "password": "correct horse"}); ca = cook(r); f = r.headers["set-cookie"].lower(); ok(r.status_code == 200 and "httponly" in f and "samesite=strict" in f, "sign in: cookie hidden from scripts", f)
        r = await browser("GET", "/v1/me", cookie=ca); ok(r.json()["name"] == "ann", "the cookie works")
        r = await browser("POST", "/v1/chat/completions", msg(), ca); ok(r.status_code == 401, "cookie without our header refused (CSRF)")
        r = await browser("POST", "/v1/chat/completions", msg(), ca, **web); ok(r.status_code == 200, "with the header it works")
        for i in range(5): r = await browser("POST", "/v1/login", {"name": "bob", "password": f"guess {i}"})
        r = await browser("POST", "/v1/login", {"name": "bob", "password": "battery staple"}); ok(r.status_code == 429, "password guessing is stopped")
        r = await browser("POST", "/v1/login", {"name": "nobody", "password": "x"}); ok(r.status_code == 401, "unknown name looks like a wrong password")
        s, r = await call("POST", "/v1/me/keys", {"label": "laptop"}, KA); K2 = r["key"]; s, r = await call("GET", "/v1/me/keys", key=K2); ok(len(r["keys"]) == 2 and "hash" not in json.dumps(r), "several keys per account")
        await call("DELETE", f"/v1/me/keys/{r['keys'][1]['id']}", key=KA); s, r = await call("GET", "/v1/me", key=K2); ok(s == 401, "a deleted key stops working")
        r = await browser("POST", "/v1/me/password", {"old": "nope", "new": "another password"}, ca, **web); ok(r.status_code == 403, "changing the password needs the old one")
        cb = cook(await browser("POST", "/v1/login", {"name": "ann", "password": "correct horse"})); r = await browser("POST", "/v1/me/password", {"old": "correct horse", "new": "another password"}, ca, **web)
        ok(r.status_code == 200 and (await browser("GET", "/v1/me", cookie=cb)).status_code == 401, "a new password ends other sessions")
        raw_db = A.DB.read_bytes() + (A.DB.parent / "t.db-wal").read_bytes(); ok(KA.encode() not in raw_db and b"another password" not in raw_db and cook(r).split("=")[1].encode() not in raw_db, "no key, password or session in plain text in the database")

        # isolation: everything ann owns, tried by bob and by an admin
        s, c = await call("POST", "/v1/chats", {"title": "private"}, KA); script[:] = ["secret answer"]; s, m = await call("POST", f"/v1/chats/{c['id']}/messages", {"content": "secret question"}, KA)
        await call("PUT", "/v1/webchats/w1", {"title": "web", "messages": [{"role": "user", "content": "secret web"}], "updated": 1}, KA)
        await call("PUT", "/v1/tasks/t1", {"instructions": "secret task"}, KA); await call("PUT", "/v1/profiles/p1", {"system": "secret profile"}, KA); s, jb = await call("POST", "/v1/jobs", {"request": msg("secret job")}, KA)
        await call("GET", f"/v1/jobs/{jb['id']}?wait=5", key=KA)
        await call("PUT", "/admin/settings", {"log_content": True}); await call("POST", "/v1/chat/completions", msg("secret prompt"), KA); rid = (await call("GET", "/v1/requests?limit=1", key=KA))[1]["requests"][0]["id"]
        s, r = await call("GET", f"/v1/requests/{rid}", key=KA); ok("secret prompt" in r["request"] and r["response"] == "hello", "own request with text, when logging text is on", r)
        for who, k in (("another account", KB), ("the admin", "master-key")):
            got = [await call(*x, key=k) for x in [("GET", f"/v1/chats/{c['id']}"), ("PATCH", f"/v1/chats/{c['id']}", {"title": "x"}), ("DELETE", f"/v1/chats/{c['id']}", {}), ("POST", f"/v1/chats/{c['id']}/messages", {"content": "x"}),
                   ("POST", f"/v1/chats/{c['id']}/fork", {}), ("PATCH", f"/v1/chats/{c['id']}/messages/{m['message_id']}", {"content": "x"}), ("DELETE", f"/v1/chats/{c['id']}/messages/{m['message_id']}", {}), ("PUT", f"/v1/chats/{c['id']}/messages", {"messages": []}),
                   ("GET", f"/v1/chats/{c['id']}/context"), ("GET", f"/v1/jobs/{jb['id']}"), ("DELETE", f"/v1/jobs/{jb['id']}", {}), ("GET", "/v1/tasks/t1"), ("GET", "/v1/profiles/p1"), ("GET", f"/v1/requests/{rid}")]]
            ok(all(s == 404 for s, _ in got), f"{who} cannot reach ann's data", [s for s, _ in got])
            lists = json.dumps([await call("GET", p, key=k) for p in ("/v1/chats", "/v1/webchats", "/v1/tasks", "/v1/profiles", "/v1/jobs", "/v1/requests", "/v1/queue")]); ok("secret" not in lists and "private" not in lists, f"nor see it in lists ({who})")
        s, r = await call("GET", "/admin/requests"); ok(s == 200 and any(x["account"] == "ann" for x in r["requests"]) and "secret" not in json.dumps(r), "admin log has all accounts, without text")
        s, r = await call("GET", f"/v1/chats/{c['id']}", key=KA); ok(len(r["messages"]) == 2 and r["title"] == "private", "ann's chat is untouched")
        await call("PUT", "/admin/settings", {"log_content": False}); await call("POST", "/v1/chat/completions", msg("not stored"), KA); ok(b"not stored" not in A.DB.read_bytes() + (A.DB.parent / "t.db-wal").read_bytes(), "text is not stored when logging text is off")
        bad = [(p, s) for mth, p in [("GET", "/stats"), ("GET", "/admin/accounts"), ("GET", "/admin/settings"), ("GET", "/admin/machine"), ("GET", "/admin/usage"), ("GET", "/admin/requests"), ("GET", "/admin/manifest"), ("GET", "/admin/hub?q=x"),
               ("GET", "/admin/registration-token"), ("POST", "/admin/models"), ("DELETE", "/admin/models/x"), ("POST", "/admin/unload"), ("POST", "/admin/keepalive"), ("PATCH", "/admin/accounts/ann"), ("POST", "/admin/accounts/ann/rotate"), ("PUT", "/admin/machine")]
               for s, _ in [await call(mth, p, None if mth == "GET" else {}, KB)] if s != 403]; ok(not bad, "users get 403 on every admin endpoint", bad)
        open_ = [r.path for r in G.app.routes if getattr(r, "methods", None) and "{" not in r.path and r.path not in ("/", "/healthz", "/v1/help", "/v1/login", "/v1/logout", "/v1/login/options", "/v1/register", "/sso/login", "/sso/callback")
                 for mth in r.methods - {"HEAD"} if (await call(mth, r.path, None if mth == "GET" else {}, None))[0] != 401]; ok(not open_, "every other endpoint needs a sign-in", open_)

        # usage and limits
        s, r = await call("GET", "/admin/usage?by=account"); u = {x["key"]: x for x in r["by_account"]}; ok(u["ann"]["requests"] >= 4 and u["ann"]["output_tokens"] > 0 and u["ann"]["compute_s"] > 0, "usage per account", u)
        s, r = await call("GET", "/v1/usage", key=KB); ok(sum(x["requests"] for x in r["by_day"]) == u.get("bob", {"requests": 0})["requests"], "own usage only")
        s, r = await call("PATCH", "/admin/accounts/bob", {"limits": {"tokens_per_day": 10}}); ok(r["limits"] == {"tokens_per_day": 10}, "limit set", r)
        codes = [(await call("POST", "/v1/chat/completions", msg(), KB))[0] for _ in range(3)]; ok(codes == [200, 200, 429], "daily token limit", codes); s, r = await call("POST", "/v1/jobs", {"request": msg()}, KB); ok(s == 429, "also for jobs")
        await call("PATCH", "/admin/accounts/bob", {"limits": {"models": ["qwen3.5-4b"]}}); s, r = await call("GET", "/v1/models", key=KB); ok([x["id"] for x in r["data"]] == ["qwen3.5-4b", "fake"], "models per account", r)
        s, r = await call("PATCH", "/admin/accounts/bob", {"disabled": True}); s, r = await call("GET", "/v1/me", key=KB); ok(s == 401, "a disabled account is locked out")

        # context
        s, r = await call("POST", "/v1/context", msg("one two three"), KA); ok(r["tokens"] == 3 and r["left"] == r["limit"] - 3, "count tokens", r)
        p = f"/v1/chats/{c['id']}"; s, r = await call("PUT", p + "/messages", {"messages": [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]}, KA); ids = [x["id"] for x in r["messages"]]
        await call("PATCH", p + f"/messages/{ids[1]}", {"content": "edited"}, KA); await call("POST", p + "/messages", {"content": "q2"}, KA); ok([x["content"] for x in seen[-1]["messages"]] == ["q1", "edited", "q2"], "replaced and edited history is what the model gets", seen[-1])
        await call("DELETE", p + f"/messages/{ids[0]}", {}, KA); s, r = await call("GET", p, key=KA); ok([x["content"] for x in r["messages"]][0] == "edited", "message removed"); await call("PUT", p + "/messages", {"messages": []}, KA); s, r = await call("GET", p, key=KA); ok(r["messages"] == [], "context cleared")

        # the fake model
        n = len(seen); s, r = await call("POST", "/v1/chat/completions", msg("ping", model="fake"), KA); ok(r["choices"][0]["message"]["content"] == "Fake answer to: ping" and len(seen) == n, "fake model answers without a real one", r)
        s, r = await call("POST", "/v1/chat/completions", msg(model="fake", fake={"error": 503}), KA); ok(s == 503, "fake errors")
        r = await raw.post("/v1/chat/completions", json=msg("a b", model="fake", stream=True), headers={"Authorization": f"Bearer {KA}"}); ok(r.text.count("data: {") == 7 and r.text.endswith("[DONE]\n\n"), "fake streaming", r.text[-300:])
        s, r = await call("POST", "/v1/chat/completions", msg(model="fake", use_tools="math", fake={"tool_calls": [{"name": "calculator", "arguments": {"expression": "6*7"}}]}), KA); ok(r["tool_runs"][0]["result"]["result"] == 42 and "tool result" in r["choices"][0]["message"]["content"], "fake drives the real tool loop", r)
        s, r = await call("PUT", "/v1/tasks/ft", {"instructions": "x", "model": "fake", "schema": {"type": "object", "properties": {"label": {"enum": ["up", "down"]}}}}, KA); s, r = await call("POST", "/v1/tasks/ft/run", {"input": "x"}, KA); ok(r["output"] == {"label": "up"}, "fake task fits the schema", r)

        f = TMP / "models"; f.mkdir(exist_ok=True); rss = G._rss(os.getpid()); keep = G._pid, G._all_models, G.ROOT; (f / "w.gguf").write_bytes(b""); os.truncate(f / "w.gguf", 10**13)
        G._pid, G._all_models, G.ROOT = (lambda n: os.getpid()), (lambda: {"w": {"file": "w.gguf"}}), TMP; G.life.update(starting="w", started=time.time() - 10); p = G._load_progress("w"); ok(p["percent"] == 0 and p["left_s"] is None and p["elapsed_s"] >= 10, "loading: at the start no guess of the time", p)
        os.truncate(f / "w.gguf", 1000); ok(G._load_progress("w")["percent"] == 99, "never 100% before it is ready"); done_ = int(open("/proc/self/io").read().split("rchar:")[1].split()[0]); os.truncate(f / "w.gguf", max(done_, rss) * 2); p = G._load_progress("w"); ok(45 <= p["percent"] <= 55 and 8 <= p["left_s"] <= 13, "half read: about as long again", p)
        (f / "w.gguf").unlink(); ok(G._load_progress("w")["percent"] == 0, "no file: no error"); G._pid, G._all_models, G.ROOT = keep; G.life["starting"] = None
        r = await raw.post("/v1/chat/completions", json=msg("a b", model="fake", stream=True, use_tools="math", return_progress=True), headers={"Authorization": f"Bearer {KA}"}); ok('"prompt_progress"' in r.text, "reading progress is passed on")

        # machine settings, models, manifest
        s, r = await call("PUT", "/admin/machine", {"THREADS": 2, "JOB_HOURS": "22-6"}); ok(C.config()["THREADS"] == "2", "machine setting saved")
        for bad in ({"CORES": "0-999"}, {"THREADS": "2; rm -rf /"}, {"EXTRA_ARGS": "--x"}, {"HOST": "0.0.0.0"}, {"MODEL": "nope"}): s, r = await call("PUT", "/admin/machine", bad); ok(s == 400, f"refused: {bad}", r)
        ok([G.P.in_hours("22-6", h) for h in (21, 22, 3, 6)] == [False, True, True, False] and G.P.in_hours("", 5) and not G.P.in_hours("8-18", 18), "job hours")
        await call("PUT", "/admin/machine", {"JOB_HOURS": None}); s, r = await call("PATCH", f"/admin/models/{MODEL}", {"parallel": 1}); ok(C.models()[MODEL]["parallel"] == 1 and "JOB_HOURS" not in C.overrides()["config"], "model setting saved, default restored")
        e = {"repo": "o/r", "file": "x.gguf", "revision": "a" * 40, "sha256": "b" * 64}
        for k, v in (("file", "../../x.gguf"), ("file", "x.sh"), ("repo", "o/r/../.."), ("revision", "main")):
            try: C.add_model("m1", {**e, k: v}); ok(False, f"bad {k} accepted")
            except ValueError: ok(True, f"model entry refused: {k}={v}")
        await call("PUT", "/admin/settings", {"sso": {"client_secret": "topsecret", "label": "Uni"}}); s, r = await call("GET", "/admin/settings"); ok(r["sso"]["client_secret"] == "***", "SSO secret is never shown")
        C.add_model("m1", {**e, "added": True}); s, text = await call("GET", "/admin/manifest"); ok("topsecret" not in text and "env:SSO_CLIENT_SECRET" in text and "secret" not in text.replace("client_secret", "").replace("SSO_CLIENT_SECRET", ""), "manifest has no secrets or chats", text)
        s, r = await call("POST", "/admin/manifest", {"toml": text}); ok(r["dry_run"] and [x for x in r["changes"] if not x.startswith("MISSING")] in ([], ["access: sso"]), "an exported manifest changes nothing", r)
        A.delete("ann"); A.delete("bob"); C.FILE.unlink(); A.db().execute("DELETE FROM settings")
        before = M.apply(__import__("tomllib").loads(text), dry=True); ok(A.get("ann") is None and len(before) > 5, "check changes nothing"); (TMP / ".env").write_text("SSO_CLIENT_SECRET=topsecret\n")
        s, r = await call("POST", "/admin/manifest", {"toml": text, "dry_run": False}); ok(s == 200 and A.get("ann") and A.get("bob")["limits"] == {"models": ["qwen3.5-4b"]} and C.models()["m1"]["file"] == "x.gguf" and C.config()["THREADS"] == "2" and not any("MISSING" in x for x in r["changes"]), "reinstall from the manifest", r)
        ok(C.secret(A.settings()["sso"]["client_secret"]) == "topsecret" and (TMP / ".env").stat().st_mode & 0o077 == 0, "secrets come from .env, which is made private"); s, t2 = await call("GET", "/admin/manifest"); ok(t2 == text, "and exports the same again")
        for bad in ("version = 2", 'version = 1\n[config]\nCORES = "x"', 'version = 1\n[[accounts]]\nname = "z"\npassword = "x"', "x ="): s, r = await call("POST", "/admin/manifest", {"toml": bad, "dry_run": False}); ok(s == 400, f"bad manifest refused: {bad[:30]!r}", r)

        # single sign-on against a small provider
        who = {"sub": "42", "email": "Carl@uni.be", "email_verified": True, "preferred_username": "ann"}; got = {}
        def idp(q):
            b = "https://idp.test"
            if q.url.path.endswith("openid-configuration"): return httpx.Response(200, json={"issuer": b, "authorization_endpoint": b + "/auth", "token_endpoint": b + "/token", "userinfo_endpoint": b + "/me"})
            if q.url.path == "/token": got.update(parse_qs(q.content.decode())); return httpx.Response(200, json={"access_token": "at"})
            return httpx.Response(200, json=who) if q.headers["authorization"] == "Bearer at" else httpx.Response(401)
        G.Auth.httpx = type("H", (), {"AsyncClient": lambda **k: type(raw)(transport=httpx.MockTransport(idp), **k), "HTTPError": httpx.HTTPError})
        s, r = await call("PUT", "/admin/settings", {"sso": {"enabled": True, "issuer": "http://idp.test", "client_id": "me", "public_url": "https://llm.test"}}); ok(s == 400, "provider must use https")
        s, r = await call("PUT", "/admin/settings", {"sso": {"enabled": True, "issuer": "https://idp.test", "client_id": "me", "public_url": "https://llm.test", "allowed_domains": ["uni.be"]}}); ok(s == 200, "sign-on configured", r)
        async def sso(tamper=False):
            r = await browser("GET", "/sso/login"); q = parse_qs(urlsplit(r.headers["location"]).query); return await browser("GET", f"/sso/callback?code=c&state={q['state'][0]}", cookie="llm_sso_state=x" if tamper else cook(r)), q["state"][0], cook(r)
        r, st, ck = await sso(); sess = next((h.split(";")[0] for h in r.headers.get_list("set-cookie") if h.startswith("llm_session")), ""); m = (await browser("GET", "/v1/me", cookie=sess)).json()
        ok(m["name"] == "ann-2" and m["role"] == "user" and got["client_secret"] == ["topsecret"] and got["code_verifier"], "sign-on creates a new account and never takes over an equal name", m)
        r, _, _ = await sso(); ok(len([a for a in A.list_accounts() if a["sso"]]) == 1, "the second sign-on finds the same account")
        r = await browser("GET", f"/sso/callback?code=c&state={st}", cookie=ck); ok("error" in r.headers["location"], "a sign-on cannot be replayed"); r, _, _ = await sso(True); ok("error" in r.headers["location"], "a sign-on started elsewhere is refused")
        who["email"] = "x@evil.com"; r, _, _ = await sso(); ok("error" in r.headers["location"], "other email domains refused"); who.update(email="y@uni.be", email_verified=False); r, _, _ = await sso(); ok("error" in r.headers["location"], "unverified email refused")
asyncio.run(main()); done()
