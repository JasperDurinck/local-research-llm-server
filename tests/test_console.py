"""Admin console: the two parsers agree, saved configurations restore exactly, nothing secret leaks. tests/test_console.py"""
import asyncio, json, subprocess, sys
from harness import *
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "client"))
import llmctl

GOOD = r'''# a comment
GET /admin/state
PUT /admin/machine {"THREADS": 4, "JOB_HOURS": "22-6"}

```
post /admin/load {
  "model": "lfm2.5-8b-a1b"
}
DELETE /admin/models/x/download
```
$ curl -s http://localhost:8080/admin/usage?by=account -H "Authorization: Bearer $KEY"
curl -X PATCH "http://127.0.0.1:8080/admin/accounts/ann" \
  -H 'Content-Type: application/json' \
  -d '{"note": "it'\''s \"me\"", "disabled": false}'
curl localhost:8080/v1/cancel -d '{
  "all": true
}'
PUT /admin/settings []'''
BAD = ["FETCH /admin/state", "GET http://evil.com//x", "GET /etc/passwd", "GET /admin/../x", "PUT /admin/machine {\"a\": }", "PUT /admin/machine {\"a\": 1\nGET /admin/state", "curl -d '{\"a\": 1", "curl /admin/load -d @file", "curl -X FOO /admin/state", "rm -rf /"]


async def main():
    a = llmctl.parse(GOOD); ok([(m, p) for m, p, _ in a] == [("GET", "/admin/state"), ("PUT", "/admin/machine"), ("POST", "/admin/load"), ("DELETE", "/admin/models/x/download"), ("GET", "/admin/usage?by=account"), ("PATCH", "/admin/accounts/ann"), ("POST", "/v1/cancel"), ("PUT", "/admin/settings")]
                                and a[5][2] == {"note": "it's \"me\"", "disabled": False} and a[2][2] == {"model": "lfm2.5-8b-a1b"}, "calls and curl commands are read", a)
    for b in BAD:
        try: llmctl.parse(b); ok(False, f"accepted {b!r}")
        except ValueError as e: ok("line" in str(e), f"refused: {b.splitlines()[0]}")
    js = (ROOT / "web/console.js").read_text().split("(async()=>{const me")[0] + "\nconst [g,bad]=JSON.parse(require('fs').readFileSync(0));console.log(JSON.stringify([parseCalls(g).map(c=>[c.m,c.p,c.b??null]),bad.map(b=>{try{parseCalls(b);return 'ok'}catch(e){return 'error'}})]))"
    r = json.loads(subprocess.run(["node", "-e", js], input=json.dumps([GOOD, BAD]), capture_output=True, text=True, check=True).stdout); ok(r[0] == [list(x) for x in a] and set(r[1]) == {"error"}, "the page reads them exactly like the command line", r)

    async with server() as call:
        s, r = await call("POST", "/v1/register", {"name": "ann", "token": A.registration_token()}, None); K = r["key"]
        ok([(await call(m, p, None if m == "GET" else {}, K))[0] for m, p in (("GET", "/admin/configs"), ("POST", "/admin/configs"), ("GET", "/admin/scripts"), ("GET", "/admin/help"), ("POST", "/admin/configs/x/restore"))] == [403] * 5, "only for admins")
        await call("PUT", "/admin/machine", {"THREADS": 2}); await call("PATCH", f"/admin/models/{MODEL}", {"parallel": 3}); await call("PUT", "/admin/settings", {"max_requests": 7, "tool_hosts": ["10.0.0.5:99"], "guard": {"words_input": ["hidden word"]}, "sso": {"client_secret": "topsecret", "issuer": "https://idp.test"}})
        s, r = await call("POST", "/admin/configs", {"name": "night"}); ok(s == 200, "saved", r); s, r = await call("POST", "/admin/configs", {"name": "night"}); ok(s == 409, "not overwritten by accident"); s, toml = await call("GET", "/admin/configs/night"); ok("topsecret" not in toml, "without secrets")
        s, r = await call("POST", "/admin/configs/night/restore", {}); ok(r["changes"] == [] or all("MISSING" in c for c in r["changes"]), "restoring at once changes nothing", r)
        await call("PUT", "/admin/machine", {"THREADS": 3, "NICE": 10}); await call("PATCH", f"/admin/models/{MODEL}", {"parallel": 1, "ctx_per_slot": 4096}); await call("PATCH", "/admin/models/qwen3.5-4b", {"parallel": 1}); await call("PUT", "/admin/settings", {"max_requests": 1, "guard": {}})
        s, r = await call("POST", "/admin/configs/night/restore", {"dry_run": True}); ok(len(r["changes"]) >= 6 and C.config()["THREADS"] == "3", "compare shows it and changes nothing", r); s, r = await call("POST", "/admin/configs/night/restore", {"dry_run": False})
        st = A.settings(); ok(C.config()["THREADS"] == "2" and C.config()["NICE"] == "0" and C.models()[MODEL]["parallel"] == 3 and "ctx_per_slot" not in C.overrides()["models"][MODEL] and "qwen3.5-4b" not in C.overrides()["models"] and st["max_requests"] == 7 and st["guard"] == {"words_input": ["hidden word"]}, "restored exactly, with later changes undone", C.overrides(), st)
        ok(st["sso"]["client_secret"] == "topsecret", "a stored secret survives restoring"); ok(A.get("ann") is not None, "accounts stay")
        for _ in range(23): await call("POST", "/admin/configs", {"auto": True})
        s, r = await call("GET", "/admin/configs"); ok(len([c for c in r["configs"] if c["auto"]]) == 20 and any(c["name"] == "night" for c in r["configs"]), "20 automatic ones are kept, named ones always", len(r["configs"]))
        s, t = await call("GET", "/admin/help?setup=1"); ok(all(x not in t for x in ("topsecret", '"ann"', "10.0.0.5", "hidden word", "idp.test")) and "THREADS" in t and "/admin/machine" in t and "parallel = 3" in t, "the text for an assistant has the settings but nothing private", t[-900:])
        s, r = await call("PUT", "/admin/scripts/my calls", {"text": "GET /admin/state"}); s, r = await call("GET", "/admin/scripts"); ok(r["scripts"][0]["text"] == "GET /admin/state", "calls can be saved"); s, r = await call("PUT", "/admin/scripts/a%2Fb", {"text": "x"}); ok(s >= 400, "bad name refused")
        page = lambda p="/login": call.raw.get(p); ok("<title>Sign in · local-research-llm-server</title>" in (await page()).text, "the default name")
        h = (await page("/chat")).text; import re; v = re.findall(r'/static/((?:md|chat|common)\.js)\?v=(\w+)', h); ok(len(v) == 3 and "/static/style.css?v=" in h, "page files carry their version", h[-300:]); f = await call.raw.get(f"/static/md.js?v={v[1][1]}"); ok(f.status_code == 200 and f.headers["cache-control"] == "no-cache" and (await call.raw.get("/static/md.js", headers={"If-None-Match": f.headers["etag"]})).headers["cache-control"] == "no-cache", "and are checked for a newer one")
        s, r = await call("PUT", "/admin/settings", {"site_name": ' Lab "A" <script>x</script> ', "site_text": "Models for {{site}} & us"}); t = (await page()).text; ok(s == 200 and "<title>Sign in · Lab &quot;A&quot; &lt;script&gt;x&lt;/script&gt;</title>" in t and "<script>x" not in t and 'data-about="Models for {{site}} &amp; us"' in t, "an own name, shown as text", t[:300])
        ok((await call("PUT", "/admin/settings", {"site_name": "x" * 61}))[0] == 400 and (await call("PUT", "/admin/settings", {"site_name": "a\nb"}))[0] == 400 and (await call("PUT", "/admin/settings", {"site_name": "x"}, K))[0] == 403, "too long, two lines or not an admin: refused")
        ok('site_name = "Lab' in (await call("GET", "/admin/manifest"))[1] and "Lab" not in (await call("GET", "/admin/help?setup=1"))[1], "it is in the setup file, not in the text for an assistant"); await call("PUT", "/admin/settings", {"site_name": "", "site_text": ""}); ok("· local-research-llm-server</title>" in (await page()).text, "empty: the default again")
        s, r = await call("GET", "/v1/data", key=K); m = (await call("GET", "/v1/me", key=K))[1]; ok(s == 403 and m["data"] is None and (await call("GET", "/v1/data"))[0] == 200, "where data is stored: only admins see it at first")
        await call("PUT", "/admin/settings", {"show_data": True, "data_text": "## Use\r\n<b>ok</b>", "data_short": "No patient names.", "log_days": 12, "log_content": False, "checks": []}); s, r = await call("GET", "/v1/data", key=K); k = {x["what"]: x["long"] for x in r["kept"]}
        ok(s == 200 and r["text"] == "## Use\n<b>ok</b>" and r["folder"] == str(A.DB.parent.resolve()) and k["Request log: time, model, number of tokens"] == "12 days" and not any("text of questions" in x for x in k), "everyone, with the facts of this server", r)
        ok(any("wikipedia" in x["when"] for x in r["leaves"]), "and what tools send out", r["leaves"]); old = A.settings()["tiers"]; t = (await call("GET", "/v1/me", key=K))[1]
        await call("PUT", "/admin/settings", {"tiers": {n: {**v, "tools": ["math"]} for n, v in old.items()}, "log_content": True, "checks": [{"name": "safe", "url": "http://10.1.1.1:5/x", "output": False}]}); s, r = await call("GET", "/v1/data", key=K)
        ok([(x["to"], x["what"]) for x in r["leaves"]] == [("10.1.1.1:5", "questions")] and any("text of questions" in x["what"] for x in r["kept"]), "it follows the settings", r["leaves"])
        for bad in ({"data_text": "x" * 10001}, {"data_text": "a\x00"}, {"data_short": "a\nb"}, {"show_data": 1}): ok((await call("PUT", "/admin/settings", bad))[0] == 400, f"refused: {list(bad)[0]}")
        ok("No patient names" not in (await call("GET", "/admin/help?setup=1"))[1] and "No patient names" in (await call("GET", "/admin/manifest"))[1], "in the setup file, not in the text for an assistant"); await call("PUT", "/admin/settings", {"tiers": old, "checks": [], "log_content": False, "show_data": False})
        doc = (ROOT / "ADMIN_API.md").read_text(); paths = {r.path for r in G.app.routes}; import re
        miss = [p for p in set(re.findall(r"`(?:GET|POST|PUT|PATCH|DELETE) (/[^ `?]+)", doc)) if p not in paths]; ok(not miss, "every call in the guide exists", miss)
asyncio.run(main()); done()
