"""Projects, sharing, and the admin's view as a normal user: .venv/bin/python tests/test_projects.py"""
import asyncio, json
from harness import *


async def main():
    async with server() as call:
        K = {}
        for n in ("ann", "bob", "eve"): K[n] = (await call("POST", "/v1/register", {"name": n, "token": A.registration_token()}, None))[1]["key"]
        as_ = lambda n: (lambda m, p, b=None: call(m, p, b if b is not None or m == "GET" else {}, K.get(n, "master-key"))); ann, bob, eve, adm = map(as_, ("ann", "bob", "eve", "admin"))
        s, r = await ann("POST", "/v1/projects", {"name": "Spectra", "instructions": "Use British spelling."}); P = "/v1/projects/" + r["id"]; pid = r["id"]
        s, f = await ann("POST", P + "/files", {"name": "notes.md", "text": "secret peak 1296"}); s, f2 = await ann("POST", P + "/files", {"name": "b.csv", "text": "x,y"}); F = P + "/files/" + f["id"]; ok(f["version"] == 1, "file added", f)
        await ann("PUT", "/v1/webchats/w1", {"title": "priv", "project": pid, "messages": [{"role": "user", "content": "secret chat", "steps": ["hidden"]}], "updated": 5})
        tries = lambda who: [who(*x) for x in [("GET", P), ("PATCH", P, {"name": "x"}), ("DELETE", P), ("GET", F), ("GET", F + "?raw=1"), ("PATCH", F, {"name": "x"}), ("DELETE", F), ("POST", P + "/files", {"name": "x", "text": "x"}), ("PUT", P + "/members/eve", {"role": "editor"}), ("DELETE", P + "/members/ann"),
                                           ("PUT", P + "/chats/w1/share"), ("GET", P + "/shared/ann/w1")]]
        for n, who in (("another account", eve), ("the admin", adm)): codes = [(await t)[0] for t in tries(who)]; ok(set(codes) == {404}, f"{n} cannot reach a project", codes); s, r = await who("GET", "/v1/projects"); ok(r["projects"] == [], "nor see it")
        s, r = await eve("POST", "/v1/chat/completions", {"project": pid, "files": [f["id"]], "messages": [{"role": "user", "content": "x"}]}); ok(s == 400 and "no such project" in str(r), "nor read its files through the model", r)
        s, r = await ann("POST", "/v1/chat/completions", {"project": pid, "files": [f["id"], f2["id"]], "messages": [{"role": "system", "content": "Own."}, {"role": "user", "content": "x"}]}); a = seen[-1]["messages"]; ok(a[0]["content"].startswith("Use British spelling.") and "=== notes.md ===\nsecret peak 1296" in a[0]["content"] and a[0]["content"].endswith("Own.") and "project" not in seen[-1] and "files" not in seen[-1], "instructions and ticked files reach the model", a)
        await ann("POST", "/v1/chat/completions", {"project": pid, "files": [f2["id"], f["id"]], "messages": [{"role": "system", "content": "Own."}, {"role": "user", "content": "x"}]}); ok(seen[-1]["messages"] == a, "same text whatever the order, so it stays cached"); await ann("POST", "/v1/chat/completions", {"project": pid, "messages": [{"role": "user", "content": "x"}]}); ok("secret" not in json.dumps(seen[-1]), "files that are not ticked are not sent")
        s, j = await ann("POST", "/v1/jobs", {"request": {"project": pid, "files": [f["id"]], "messages": [{"role": "user", "content": "x"}]}}); await ann("GET", f"/v1/jobs/{j['id']}?wait=5"); ok("1296" in seen[-1]["messages"][0]["content"], "also in jobs")
        # members
        s, r = await ann("PUT", P + "/members/nobody", {"role": "viewer"}); ok(s == 400, "unknown account refused"); s, r = await ann("PUT", P + "/members/bob", {"role": "owner"}); ok(s == 400, "no second owner"); s, r = await ann("PUT", P + "/members/bob", {"role": "viewer"}); ok(s == 200, "add a viewer")
        s, r = await bob("GET", P); ok(r["role"] == "viewer" and len(r["files"]) == 2 and r["shared_chats"] == [], "a viewer sees files, but no private chats", r); s, r = await bob("GET", P + "/shared/ann/w1"); ok(s == 404, "a private chat stays closed")
        codes = [(await bob(*x))[0] for x in [("POST", P + "/files", {"name": "x", "text": "x"}), ("DELETE", F), ("PATCH", P, {"name": "x"}), ("DELETE", P), ("PUT", P + "/members/eve", {"role": "viewer"}), ("PUT", P + "/members/bob", {"role": "editor"}), ("DELETE", P + "/members/ann")]]; ok(set(codes) == {400}, "a viewer changes nothing", codes)
        s, r = await bob("PUT", P + "/chats/w1/share"); ok(s == 404, "nobody can share someone else's chat"); await ann("PUT", P + "/chats/w1/share"); s, r = await bob("GET", P + "/shared/ann/w1"); ok(r["messages"] == [{"role": "user", "content": "secret chat"}], "a shared chat can be read", r)
        s, r = await bob("GET", "/v1/webchats"); ok(r["chats"] == [], "but does not become one's own"); await ann("DELETE", P + "/chats/w1/share"); s, r = await bob("GET", P + "/shared/ann/w1"); ok(s == 404, "and can be closed again")
        await ann("PUT", P + "/chats/w1/share"); await ann("PUT", "/v1/webchats/w1", {"title": "priv", "messages": [], "updated": 6}); s, r = await bob("GET", P + "/shared/ann/w1"); ok(s == 404 and (await bob("GET", P))[1]["shared_chats"] == [], "a chat moved out of the project is no longer shared")
        # versions
        await ann("PUT", P + "/members/bob", {"role": "editor"}); s, r = await bob("POST", P + "/files", {"name": "notes.md", "text": "v2"}); ok(r["version"] == 2 and r["id"] == f["id"], "an editor saves a new version", r); s, r = await bob("POST", P + "/files", {"name": "notes.md", "text": "v2"}); ok(r["version"] == 2, "same text: no new version")
        s, r = await ann("GET", F + "?version=1"); ok(r["text"] == "secret peak 1296" and r["by"] == "ann", "the earlier version is kept"); s, r = await ann("GET", F); ok(r["text"] == "v2" and r["by"] == "bob" and [v["version"] for v in r["versions"]] == [1], "with who and when", r)
        for i in range(25): await bob("POST", P + "/files", {"name": "notes.md", "text": f"t{i}"})
        s, r = await ann("GET", F); ok(len(r["versions"]) == 20, "20 versions are kept", len(r["versions"]))
        q = await call.raw.get(F + "?raw=1", headers={"Authorization": f"Bearer {K['ann']}"}); ok(q.headers["content-type"].startswith("text/plain") and "sandbox" in q.headers["content-security-policy"], "raw files never run as a page")
        for b in ({"name": "../x", "text": ""}, {"name": "", "text": ""}, {"name": "x", "text": "a\x00"}, {"name": "x", "text": "a" * 1_000_001}, {"name": "x", "text": 5}, {"name": "x", "text": "", "kind": "exe"}): s, r = await ann("POST", P + "/files", b); ok(s == 400, f"bad file refused: {str(b)[:40]}")
        await call("PUT", "/admin/settings", {"guard": {"input": {"email": "redact"}}}); await ann("POST", P + "/files", {"name": "m.txt", "text": "a@b.be"}); s, r = await ann("GET", P); m = next(x for x in r["files"] if x["name"] == "m.txt"); await ann("POST", "/v1/chat/completions", {"project": pid, "files": [m["id"]], "messages": [{"role": "user", "content": "x"}]}); ok("[email]" in seen[-1]["messages"][0]["content"], "filters also apply to files"); await call("PUT", "/admin/settings", {"guard": {}})
        # leaving and deleting
        s, r = await ann("DELETE", P + "/members/ann"); ok(s == 400, "the owner cannot leave"); await adm("DELETE", "/admin/accounts/ann"); s, r = await bob("GET", P); ok(r["role"] == "owner" and [x["account"] for x in r["members"]] == ["bob"], "when the owner's account is deleted an editor takes over", r)
        s, r = await bob("DELETE", P); ok(s == 200 and not A.db().execute("SELECT COUNT(*) FROM files").fetchone()[0] and not A.db().execute("SELECT COUNT(*) FROM file_versions").fetchone()[0], "deleting a project removes files and versions")

        # the admin's view as a normal user
        V = {"X-LLM-View": "user"}; s, r = await call("GET", "/v1/me", **V); ok(r["role"] == "user" and r["viewing_as_user"] and r["limits"]["max_requests"] == 4 and "qwen3.5-4b" not in r["models"], "the admin gets a user's rights, models and limits", r)
        ok([(await call(m, p, None if m == "GET" else {}, **V))[0] for m, p in (("GET", "/stats"), ("GET", "/admin/accounts"), ("PUT", "/admin/settings"), ("POST", "/admin/unload"))] == [403] * 4, "admin endpoints are closed in that view"); s, r = await call("POST", "/v1/chat/completions", {"model": "qwen3.5-4b", "messages": [{"role": "user", "content": "x"}]}, **V); ok(s == 403, "models of admins as well")
        s, r = await call("GET", "/v1/me", key=K["eve"], **{"X-LLM-View": "admin"}); ok(r["role"] == "user", "the switch can never add rights"); s, r = await call("GET", "/v1/me"); ok(r["role"] == "admin", "without it the admin is back")
asyncio.run(main()); done()
