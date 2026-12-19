"""Admin endpoints: accounts, access settings, machine settings, models, request log, usage, manifest. And the parts every
account may see about itself: /v1/me, /v1/usage, /v1/requests, /v1/queue."""
import asyncio, contextlib, os, re, shutil, time, tomllib

from pathlib import Path

from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

import accounts as A
import adminlog as AL
import app as G
import config as C
import db as D
import hub
import manifest as M


def handler(fn=None, *, admin=True):
    """Authorisation and errors in one place: ValueError -> 400. fn(request, account, json body)."""
    def deco(fn):
        async def h(request):
            acc = G._authorized(request)
            if not acc:
                return G._err(401, "invalid or missing API key", "auth")
            if admin and not G._admin(acc):
                return G._err(403, "admin only", "forbidden")
            j = None
            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                j = await G._json(request)
                if not isinstance(j, dict):
                    return G._err(400, "the body must be a JSON object", "bad_request")
            old = AL.before(request) if admin else None
            try:
                with D.system() if admin else contextlib.nullcontext():      # admins manage what is not theirs; their own chats go through the other calls
                    r = await fn(request, acc, j)
            except ValueError as e:
                return G._err(409 if "exists" in str(e) else 400, str(e), "bad_request")
            r = r if hasattr(r, "status_code") else JSONResponse(r)
            if admin:
                AL.done(request, acc, j, old, r.status_code)
            return r
        return h
    return deco(fn) if fn else deco


# ---------- about me ----------
@handler(admin=False)
async def me(request, acc, j):
    s, pol = A.settings(), G.Pol.of(acc)
    a = A.get(acc["name"]) or {}
    return {"name": acc["name"], "role": acc["role"], "email": a.get("email"), "models": G._allowed(acc), "built_in_admin": acc["name"] == "admin", "viewing_as_user": bool(acc.get("viewing")),
            "has_password": A.has_password(acc["name"]), "prompts_are_logged": s["log_content"], "load": G._sees_load(acc), "chat_prompt": s["chat_prompt"], "chat_tools": s["chat_tools"], "media": G.Media.about(acc), "agent_can": s["agent_can"], "calendar": s["calendar"]["enabled"] or s["bookings"]["enabled"] and pol["bookings"] != "no", "notice": G.Ag_.notice(), "history": s["history"]["mode"], "terms": G.Welcome.about(acc), "tour": G.Welcome.offer_tour(acc), "talks": G.Talks.may(acc), "cli": {"areas": (ar := G.Cli.areas_of(acc)), "context": s["cli"]["context"] or acc["role"] == "admin", "words": {k: v for k, v in G.Cli.K.AREAS.items() if k in ar}} if G.Cli.areas_of(acc) else None, "data": {"short": s["data_short"]} if s["show_data"] else None,
            "tier": pol["tier"] if len(s["tiers"]) > 1 else None, "bookings": pol["bookings"] if s["bookings"]["enabled"] else None, "may": {"tools": pol["tools"], "own_tools": pol["own_tools"], "jobs": pol["max_queued_jobs"] > 0, "agents": pol["agents"], "priority": pol["priority"]},
            "limits": {"max_requests": pol["max_requests"] or None, "tokens_per_day": pol["tokens_per_day"] or None, "own_tokens_per_day": a.get("self_limit") or 0,
                       "tokens_today": A.tokens_today(acc["name"]), "max_keep_alive_min": pol["max_keep_alive_min"]}}


@handler(admin=False)
async def my_limit(request, acc, j):
    """PUT {"tokens_per_day": n}: a limit for myself; it can only be stricter than what the admin allows. 0 removes it."""
    if acc["name"] == "admin":
        raise ValueError("the built-in admin has no limits")
    A.update(acc["name"], self_limit=j.get("tokens_per_day"))
    return {"own_tokens_per_day": A.get(acc["name"])["self_limit"] or 0}


@handler(admin=False)
async def me_rotate(request, acc, j):
    if acc["name"] == "admin":
        raise ValueError("the master key is set on the server (.env or the key file)")
    return {"name": acc["name"], "key": A.rotate(acc["name"])}


def _days(request):
    return max(1.0, min(3650.0, float(request.query_params.get("days", 30))))


@handler(admin=False)
async def my_usage(request, acc, j):
    d = _days(request)
    return {"days": d, "by_day": A.usage("day", d, acc["name"]), "by_model": A.usage("model", d, acc["name"]), "by_path": A.usage("path", d, acc["name"])}


def _log(request, account):
    q = request.query_params
    return {"requests": A.log_list(account, int(q.get("limit", 100)), int(q["before"]) if q.get("before") else None, q.get("errors") == "1", q.get("model"), q.get("q"))}


@handler(admin=False)
async def my_requests(request, acc, j):
    return _log(request, acc["name"])


@handler(admin=False)
async def my_request(request, acc, j):
    r = A.log_get(acc["name"], request.path_params["rid"])
    return r or G._err(404, "no such request of yours", "not_found")


def wait_estimate(w):
    """Rough waiting time: how long recent requests of this model took, times those in front, divided by its slots. None without data."""
    took = [r["total_s"] - (r.get("queue_s") or 0) for r in list(G.requests_log)[-200:] if r.get("model") == w["model"] and r["status"] == 200 and r.get("total_s")][-20:]
    if len(took) < 3:
        return None
    n = sum(i["slots"] for i in G._instances(w["model"]))
    return round(sum(took) / len(took) * ((w["position"] - 1) // max(1, n) + 0.5))


@handler(admin=False)
async def queue(request, acc, j):
    """Where my requests are in the queue; other accounts only as numbers."""
    v = G.sched.view()
    for w in v["queue"]:
        w["about_s"] = wait_estimate(w)
    v["booked"], v["paused"] = G.B.message(acc, None) if v["waiting"] else None, G.R.view()
    if not G._sees_load(acc):
        v.update(dict.fromkeys(("model", "running", "waiting", "by_model")))
    return {**v, "queue": v["queue"] if G._admin(acc) else [w for w in v["queue"] if w["account"] == acc["name"]]}


@handler(admin=False)
async def load(request, acc, j):
    """How busy the machine is, in numbers: never who or what. The admin can switch it off for accounts that are not admins."""
    if not G._sees_load(acc):
        return G._err(403, "the admin does not show how busy the machine is", "forbidden")
    v, cores, sm = G.sched.view(), G._cores(G._config().get("CORES", "4-7")), list(G.samples)[-120:]
    cpu = [round(sum(x) / len(x)) if (x := [s["cpu"][c] for c in cores if c < len(s["cpu"])]) else 0 for s in sm]
    now, st, last = cpu[-5:], G._state(), sm[-1] if sm else None
    use = round(sum(now) / len(now)) if now else None
    others = len(now) == 5 and use >= 60 and not v["running"] and not any(s["inflight"] for s in sm[-5:])
    full = v["waiting"] or v["running"] and v["running"] >= sum(i["slots"] for i in G._instances(v["model"]))
    return {"state": "paused" if st["paused"] else "loading" if st["loading"] else "waiting" if v["waiting"] else "busy" if v["running"] else "other_programs" if others else "free",
            "running": v["running"], "waiting": v["waiting"], "about_s": wait_estimate({"model": v["model"], "position": v["waiting"] + 1}) if full and v["model"] else None,
            "cpu_percent": use, "cores": len(cores), "cpu_history": cpu, "loaded": [m["model"] for m in st["loaded"]],
            "memory_used_gb": round((last["mem_total"] - last["mem_avail"]) / 2**30, 1) if last else None, "memory_total_gb": round(last["mem_total"] / 2**30, 1) if last else None}


# ---------- admin ----------
_disk = {"t": 0, "v": None}


def _storage():
    """Sizes in bytes of everything under this folder, and the disk it is on."""
    size, root = {"models": 0, "data": 0, "backups": 0, "logs": 0, "program": 0}, C.ROOT
    for d, dirs, files in os.walk(root):
        rel = Path(d).relative_to(root).parts
        kind = "backups" if rel[:2] == ("data", "backups") else rel[0] if rel and rel[0] in ("models", "data", "logs") else "program"
        for f in files:
            with contextlib.suppress(OSError):
                st = os.lstat(os.path.join(d, f))
                size[kind] += st.st_blocks * 512 if kind == "models" else st.st_size       # downloads may be sparse
    u = shutil.disk_usage(root)
    known = {Path(m["file"]).name: n for n, m in C.models().items() if m.get("file")}
    known.update({C.mmproj_path(n).name: f"{n} (pictures or sound)" for n, m in C.models().items() if m.get("mmproj")})
    here = [{"file": f.name, "model": known.get(f.name), "gb": round(f.stat().st_blocks * 512 / 1e9, 2)} for f in hub.MODELS.glob("*") if f.is_file()] if hub.MODELS.exists() else []
    return size, u, here


@handler
async def storage(request, acc, j):
    """Disk space: the disk, what this server uses of it, and each model file with the time of its last request."""
    if _disk["v"] is None or time.time() - _disk["t"] > 20:
        _disk["v"], _disk["t"] = await asyncio.to_thread(_storage), time.time()
    size, u, here = _disk["v"]
    last = {r["model"]: r["t"] for r in A.db().execute("SELECT model, MAX(t) AS t FROM requests WHERE status=200 GROUP BY model")}
    return {"disk": {"total_gb": round(u.total / 1e9, 1), "free_gb": round(u.free / 1e9, 1), "used_gb": round((u.total - u.free) / 1e9, 1)},
            "ours_gb": round(sum(size.values()) / 1e9, 2), "parts_gb": {k: round(v / 1e9, 3) for k, v in size.items()},
            "models_limit_gb": float(C.config().get("MODELS_DISK_GB", 50)),
            "models": sorted(({**m, "last_used": last.get(m["model"])} for m in here), key=lambda m: -m["gb"])}


@handler
async def accounts(request, acc, j):
    """GET: list. POST {"name", "role"?, "note"?, "email"?, "password"?}: create, returns an API key once."""
    if request.method == "GET":
        use = {u["key"]: u for u in A.usage("account", 30)}
        return {"accounts": [{**a, "usage_30d": use.get(a["name"])} for a in A.list_accounts()], "settings": A.public_settings(), "master_usage_30d": use.get("admin")}
    if j.get("tier") is not None and j["tier"] not in A.settings()["tiers"]:
        raise ValueError("unknown tier")
    key = A.create(str(j.get("name", "")), j.get("role", "user"), j.get("note"), password=j.get("password"), email=j.get("email"), tier=j.get("tier"))
    return {**A.get(j["name"]), "key": key}


@handler
async def account(request, acc, j):
    """PATCH {"role", "disabled", "note", "limits", "password"}; DELETE (with its data); POST .../rotate -> one new key."""
    name = request.path_params["name"]
    if A.get(name) is None:
        return G._err(404, f"no account {name!r}", "not_found")
    if request.url.path.endswith("/rotate"):
        return {"name": name, "key": A.rotate(name)}
    if request.method == "DELETE" or j.get("disabled"):
        if name == acc["name"]:
            raise ValueError("you cannot delete or disable your own account")
        await G.cancel_matching(lambda i: i.get("account") == name)
    if request.method == "DELETE":
        G.Web.forget_account(name)
        G.W.forget_account(name)
        G.Ag.forget_account(name)
        G.Tk.forget_account(name)
        G.Media.forget_account(name)
        G.Talks.forget_account(name)
        A.delete(name)
        shutil.rmtree(G.TASKS / name, ignore_errors=True)
        return {"deleted": name}
    r = A.update(name, **j)
    if j.get("disabled"):
        A.sessions_delete(name)
    return r


@handler
async def invites(request, acc, j):
    """GET. POST {"tier"?, "uses"?: 1, "days"?: 7, "note"?}: a code that lets people in without approval, shown once. DELETE /{id}."""
    if request.method == "GET":
        return {"invites": A.invite_list()}
    if request.method == "DELETE":
        return {"deleted": A.invite_delete(request.path_params["id"])}
    tier, uses, days = j.get("tier") or A.settings()["default_tier"], j.get("uses", 1), j.get("days", 7)
    if tier not in A.settings()["tiers"]:
        raise ValueError("unknown tier")
    if any(isinstance(x, bool) or not isinstance(x, int) or not 1 <= x <= hi for x, hi in ((uses, 1000), (days, 365))):
        raise ValueError("uses must be 1 to 1000 and days 1 to 365")
    return {"code": A.invite_create(tier, uses, days, str(j.get("note") or "")[:200], acc["name"]), "tier": tier, "uses": uses, "days": days}


@handler
async def settings(request, acc, j):
    """Access settings (accounts.py: DEFAULT_SETTINGS)."""
    if request.method == "PUT":
        A.set_settings(A.check_settings(j, C.models()))
    return {**A.public_settings(), "standard_chat_prompt": A.DEFAULT_SETTINGS["chat_prompt"], "registration_token_file": str(A.REG_TOKEN_FILE), "models_on_disk": [m for m in G._models() if m != G.FAKE]}


@handler
async def registration_token(request, acc, j):
    return {"token": A.registration_token()}


@handler
async def machine(request, acc, j):
    """Machine settings (config.py: SETTINGS). PUT {KEY: value}; null = back to the default."""
    if request.method == "PUT":
        C.set_config(j)
    over, eff = C.overrides()["config"], C.config()
    return {"settings": [{"key": k, "label": s[1], "help": s[2], "applies": s[3], "value": eff.get(k, ""), "changed": k in over} for k, s in C.SETTINGS.items()],
            "machine": {"cores": C.CPUS, "ram_gb": round(C.ram_gb(), 1), "models_disk_gb": round(hub.disk_gb(), 1), "gpu_build": (C.ROOT / "bin/llama-server-gpu").exists()}}


@handler
async def models(request, acc, j):
    """POST {"name", "repo", "file", "mmproj"?, "can"?, "download"?: true}: add a Hugging Face model. (GET is /admin/models in app.py.)"""
    await hub.add(str(j.get("name", "")), str(j.get("repo", "")), str(j.get("file", "")), j.get("mmproj"), j.get("can"))
    if j.get("download", True):
        hub.start(j["name"])
    return {"name": j["name"], **C.models()[j["name"]]}


@handler
async def model(request, acc, j):
    """PATCH: change its settings (config.py: MODEL_FIELDS; null = default). DELETE: remove the file from disk."""
    name = request.path_params["name"]
    if name not in C.models():
        return G._err(404, f"no model {name!r}", "not_found")
    if request.method == "PATCH":
        return {"name": name, **C.set_model(name, j)}
    if G._pid(name) or G.life["starting"] == name:
        return G._err(409, f"{name} is loaded; unload it first", "model_busy")
    if (hub.downloads.get(name) or {}).get("state") in ("running", "checking"):
        raise ValueError("stop the download first")
    return {"deleted": name, "freed_gb": hub.delete(name)}


@handler
async def download(request, acc, j):
    """POST: start or resume. DELETE: stop (what was downloaded is kept for resuming)."""
    name = request.path_params["name"]
    if request.method == "DELETE":
        return {"stopped": hub.stop(name)}
    hub.start(name)
    return {"name": name, "download": hub.view(name)}


@handler
async def hub_search(request, acc, j):
    q = request.query_params
    return await hub.files(q["repo"]) if q.get("repo") else {"results": await hub.search(q.get("q", ""))}


@handler
async def usage(request, acc, j):
    """?by=account|model|day|path&days=30&account=name"""
    q, d = request.query_params, _days(request)
    by = [q["by"]] if q.get("by") else ["day", "account", "model", "path"]
    return {"days": d, **{"by_" + b: A.usage(b, d, q.get("account")) for b in by}}


@handler
async def requests(request, acc, j):
    """Every account's requests: numbers only. Prompt and answer text is visible to its own account alone."""
    return _log(request, request.query_params.get("account"))


@handler
async def manifest(request, acc, j):
    """GET: the setup as TOML. POST {"toml": text, "dry_run": true}: check or apply one."""
    if request.method == "GET":
        d, warn = M.export()
        return PlainTextResponse(M.dumps(d), headers={"X-Notes": "; ".join(warn)})
    dry = j.get("dry_run", True) is not False
    d = tomllib.loads(str(j.get("toml", "")))
    ch = M.apply(d, dry=dry)
    return {"dry_run": dry, "changes": ch, "to_download": M.to_download(d)}


# ---------- saved configurations and scripts (for the console) ----------
KEEP_AUTO = 20


def _name(n):
    if not isinstance(n, str) or not re.fullmatch(r"[A-Za-z0-9][\w .-]{0,63}", n):
        raise ValueError("a name has 1 to 64 characters: letters, digits, space, _ . -")
    return n


@handler
async def configs(request, acc, j):
    """GET: saved configurations. POST {"name", "note"?} or {"auto": true}: save the present setup (no secrets, no chats)."""
    if request.method == "GET":
        return {"configs": sorted(({"name": n, **{k: v for k, v in c.items() if k != "toml"}} for n, c in A.items("admin", "config").items()), key=lambda c: -c["t"])}
    auto = j.get("auto") is True
    t = time.time()
    name = f"auto {time.strftime('%Y-%m-%d %H.%M.%S', time.localtime(t))}.{int(t * 1000) % 1000:03}" if auto else _name(j.get("name"))
    if not auto and name in A.items("admin", "config") and j.get("replace") is not True:
        raise ValueError(f"a configuration named {name} exists already; add \"replace\": true to overwrite it")
    A.item_put("admin", "config", name, {"toml": M.dumps(M.export()[0]), "note": str(j.get("note") or "")[:200], "by": acc["name"], "t": t, "auto": auto})
    old = sorted((c["t"], n) for n, c in A.items("admin", "config").items() if c.get("auto"))
    for _, n in old[:-KEEP_AUTO]:
        A.item_delete("admin", "config", n)
    return {"name": name}


@handler
async def config(request, acc, j):
    """GET: as TOML. DELETE. POST .../restore {"dry_run": true | false}: put the setup back; accounts and tools are never removed."""
    n = request.path_params["name"]
    c = A.items("admin", "config").get(n)
    if c is None:
        return G._err(404, f"no configuration {n!r}", "not_found")
    if request.method == "GET":
        return PlainTextResponse(c["toml"])
    if request.method == "DELETE":
        A.item_delete("admin", "config", n)
        return {"deleted": n}
    dry = j.get("dry_run", True) is not False
    d = tomllib.loads(c["toml"])
    return {"dry_run": dry, "changes": M.apply(d, dry=dry, exact=True), "to_download": M.to_download(d)}


@handler
async def scripts(request, acc, j):
    """Calls saved in the console, per admin: GET, PUT {"text"}, DELETE."""
    n = request.path_params.get("name")
    if n is None:
        return {"scripts": [{"name": k, **v} for k, v in A.items(acc["name"], "script").items()]}
    if request.method == "DELETE":
        return {"deleted": A.item_delete(acc["name"], "script", n)}
    if not isinstance(j.get("text"), str) or len(j["text"]) > 200_000:
        raise ValueError('"text" must be a text of at most 200000 characters')
    A.item_put(acc["name"], "script", _name(n), {"text": j["text"], "t": time.time()})
    return {"saved": n}


@handler
async def help_(request, acc, j):
    """The admin guide. ?setup=1 adds the present setup, for an assistant that has no access: without names or secrets."""
    t = (C.ROOT / "ADMIN_API.md").read_text()
    if request.query_params.get("setup") == "1":
        d = M.export()[0]
        d["accounts"], d["sso"] = [], {k: v for k, v in d["sso"].items() if k in ("enabled", "create_accounts")}
        d["tools"] = [{"name": x["name"], "description": x["description"]} for x in d["tools"]]
        d["profiles"] = [{"name": x["name"]} for x in d["profiles"]]
        d["access"] = {k: v for k, v in d["access"].items() if k not in ("site_name", "site_text", "data_text", "data_short", "data_show", "terms", "chat_prompt", "tool_hosts", "guard", "checks", "auto_approve_domains")}
        keys = "\n".join(f"- `{k}` ({s[1]}): {s[2]}. Now: {C.config().get(k, '') or 'empty'}. Applies: {'at the next load' if s[3] == 'load' else 'at once'}" for k, s in C.SETTINGS.items())
        t += f"\n## Machine settings\n\nThis machine has {C.CPUS} cores and {C.ram_gb():.0f} GB of memory.\n\n{keys}\n\n## Present setup\n\n```toml\n{M.dumps(d)}```\n"
    return PlainTextResponse(t, media_type="text/markdown; charset=utf-8")


routes = [
    Route("/admin/configs", configs, methods=["GET", "POST"]), Route("/admin/configs/{name}", config, methods=["GET", "DELETE"]),
    Route("/admin/configs/{name}/restore", config, methods=["POST"]), Route("/admin/scripts", scripts),
    Route("/admin/scripts/{name}", scripts, methods=["PUT", "DELETE"]), Route("/admin/help", help_),
    Route("/admin/invites", invites, methods=["GET", "POST"]), Route("/admin/invites/{id}", invites, methods=["DELETE"]),
    Route("/v1/me/limit", my_limit, methods=["PUT"]), Route("/v1/me", me), Route("/v1/me/rotate", me_rotate, methods=["POST"]), Route("/v1/usage", my_usage), Route("/v1/queue", queue), Route("/v1/load", load),
    Route("/v1/requests", my_requests), Route("/v1/requests/{rid:int}", my_request),
    Route("/admin/accounts", accounts, methods=["GET", "POST"]), Route("/admin/accounts/{name}", account, methods=["PATCH", "DELETE"]),
    Route("/admin/accounts/{name}/rotate", account, methods=["POST"]), Route("/admin/settings", settings, methods=["GET", "PUT"]),
    Route("/admin/registration-token", registration_token), Route("/admin/machine", machine, methods=["GET", "PUT"]),
    Route("/admin/models", models, methods=["POST"]), Route("/admin/models/{name}", model, methods=["PATCH", "DELETE"]),
    Route("/admin/models/{name}/download", download, methods=["POST", "DELETE"]), Route("/admin/hub", hub_search),
    Route("/admin/usage", usage), Route("/admin/storage", storage), Route("/admin/requests", requests), Route("/admin/manifest", manifest, methods=["GET", "POST"]),
]
