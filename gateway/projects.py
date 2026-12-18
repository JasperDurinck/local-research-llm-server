"""What other applications build on: their own HTTP tools, profiles and background jobs (per account, in SQLite).

Imported at the end of app.py; G is that module.
"""
import asyncio, json, re, time
from pathlib import Path

from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

import accounts as A
import app as G
import guard as Gd
import tools as T

PROFILE_FIELDS = {"description": str, "system": str, "info": str, "use_tools": (str, list, bool), "think": bool,
                  "guard": dict, "max_tokens": int, "temperature": (int, float), "model": str, "shared": bool}
PROFILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MAX_INFO = 40_000                 # characters, about 10k tokens: minutes of reading on a CPU, then cached


def visible(account, kind):
    """The account's own items plus those the admin shares with everyone; own items win."""
    out = {} if account == "admin" else {n: d for n, d in A.items("admin", kind).items() if d.get("shared")}
    return {**out, **A.items(account, kind)}


def custom_tools(acc):
    hosts = None if G._admin(acc) else A.settings()["tool_hosts"]
    out = {}
    for n, d in visible(acc["name"], "tool").items():
        if d.get("shared") or hosts is None or T.host_of(d["url"]) in hosts:      # removing a host disables its tools
            out[n] = T.http_tool(n, d)
    return out


# ---------- profiles ----------
def check_profile(acc, d):
    if not isinstance(d, dict) or set(d) - set(PROFILE_FIELDS):
        raise ValueError(f"a profile is a JSON object with any of {sorted(PROFILE_FIELDS)}")
    for k, v in d.items():
        if not isinstance(v, PROFILE_FIELDS[k]) or (isinstance(v, bool) and PROFILE_FIELDS[k] in (int, (int, float))):
            raise ValueError(f'"{k}" has the wrong type')
    if len(d.get("system", "")) + len(d.get("info", "")) > MAX_INFO:
        raise ValueError(f"system + info may be at most {MAX_INFO} characters")
    if d.get("shared") and not G._admin(acc):
        raise ValueError("only the admin can share with other accounts")
    T.select(d.get("use_tools"), (), custom_tools(acc))
    Gd.check(d.get("guard", {}))
    if d.get("model") and d["model"] not in G._allowed(acc):
        raise ValueError(f"model {d['model']!r} is not available")
    return d


def profile_system(p):
    parts = [p.get("system", "").strip()]
    if p.get("info", "").strip():
        parts.append("Background information:\n" + p["info"].strip())
    return "\n\n".join(x for x in parts if x)


def expand(acc, j):
    """Resolve the gateway's extras "profile" and "think" in a chat request, in place. Request values win."""
    if "guard" in j:
        Gd.check(j["guard"])
    if "project" in j or "files" in j:
        G.W.expand(acc, j)
    name = j.pop("profile", None)
    if name:
        p = visible(acc["name"], "profile").get(name)
        if p is None:
            raise ValueError(f"no profile {name!r}; create it with PUT /v1/profiles/{name}")
        for k in ("model", "max_tokens", "temperature", "use_tools"):
            if k in p and k not in j:
                j[k] = p[k]
        if "think" in p and "think" not in j and "enable_thinking" not in (j.get("chat_template_kwargs") or {}):
            j["think"] = p["think"]
        if p.get("guard"):                      # the profile's rules stay, whatever the request adds
            j["guard"] = [p["guard"], *([j["guard"]] if j.get("guard") else [])]
        sys_, msgs = profile_system(p), j.get("messages")
        if sys_ and isinstance(msgs, list):
            if msgs and isinstance(msgs[0], dict) and msgs[0].get("role") == "system" and isinstance(msgs[0].get("content"), str):
                j["messages"] = [{**msgs[0], "content": sys_ + "\n\n" + msgs[0]["content"]}] + msgs[1:]
            else:
                j["messages"] = [{"role": "system", "content": sys_}] + msgs
    if "think" in j:
        j["chat_template_kwargs"] = {**(j.get("chat_template_kwargs") or {}), "enable_thinking": bool(j.pop("think"))}
    return j


# ---------- stored items: GET list, GET / PUT / DELETE one ----------
def _public(kind, d):
    return {**d, "headers": {k: "***" for k in d["headers"]}} if kind == "tool" and d.get("headers") else d


async def profiles(request):
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    ps = visible(request.state.acc["name"], "profile")
    return JSONResponse({"profiles": [{"name": n, **{k: v for k, v in d.items() if k not in ("system", "info")},
                                       "chars": len(profile_system(d))} for n, d in ps.items()]})


async def item(request):
    """/v1/profiles/{name} and /v1/tools/{name}: GET, PUT (create or replace), DELETE."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    acc, name = request.state.acc, request.path_params["name"]
    kind = "tool" if request.url.path.startswith("/v1/tools/") else "profile"
    if request.method == "GET":
        d = visible(acc["name"], kind).get(name)
        return JSONResponse({"name": name, **_public(kind, d)}) if d else G._err(404, f"no {kind} {name!r} of yours", "not_found")
    if request.method == "DELETE":
        return (JSONResponse({"deleted": name}) if A.item_delete(acc["name"], kind, name)
                else G._err(404, f"no {kind} {name!r} of yours", "not_found"))
    d = await G._json(request)
    try:
        if kind == "tool":
            d = T.check_http_tool(name, d, None if G._admin(acc) else A.settings()["tool_hosts"])
            if d.get("shared") and not G._admin(acc):
                raise ValueError("only the admin can share with other accounts")
        else:
            if not PROFILE_NAME.match(name):
                raise ValueError("profile names: 1-64 characters of A-Z a-z 0-9 _ . -")
            d = check_profile(acc, d)
        if name not in A.items(acc["name"], kind) and len(A.items(acc["name"], kind)) >= 100:
            raise ValueError(f"at most 100 {kind}s per account")
    except ValueError as e:
        return G._err(400, str(e), "bad_request")
    A.item_put(acc["name"], kind, name, d)
    return JSONResponse({"name": name, **_public(kind, d)})


# ---------- background jobs ----------
wake = None                       # asyncio.Event: set when a job is added
MAX_WAIT_FOR_IDLE_S = 600         # a job starts anyway after waiting this long for interactive requests


def prepare(acc, req):
    """Validate a job's chat request. Returns (body, tool names, model or None, keep-alive); raises ValueError."""
    if not isinstance(req, dict):
        raise ValueError('"request" must be a chat request: {"messages": [...], ...}')
    j = expand(acc, json.loads(json.dumps(req)))
    for k in ("stream", "stream_options"):
        j.pop(k, None)
    spec, keep = j.pop("use_tools", None), j.pop("keep_alive", None)
    if keep is not None and not isinstance(keep, (int, float)):
        raise ValueError('"keep_alive" must be a number of minutes')
    msgs = j.get("messages")
    if not isinstance(msgs, list) or not msgs or not all(isinstance(m, dict) for m in msgs):
        raise ValueError('"messages" is required')
    if j.get("tools"):
        raise ValueError('jobs run unattended: use "use_tools" instead of "tools"')
    names = G._tool_names(spec, msgs, acc)
    if names and (j.get("response_format") or j.get("json_schema") or j.get("grammar")):
        raise ValueError('"use_tools" cannot be combined with a JSON schema')
    want, e = G._pick(acc, j.get("model"))
    if e:
        raise ValueError(json.loads(e.body)["error"]["message"])
    return j, names, want, G._keep_cap(acc, keep)


async def run_job(job):
    acc = A.account(job["account"])
    if acc is None:
        return A.job_finish(job["id"], "failed", error="the account is disabled or deleted")
    try:
        body, names, want, keep = prepare(acc, job["request"])
        r, e = await G._agent_collect(G._agent(acc, "/v1/jobs", body, names, want, keep, "job:" + job["id"]))
    except ValueError as ex:
        return A.job_finish(job["id"], "failed", error=str(ex))
    if e and e.get("code") == 499:
        A.job_finish(job["id"], "cancelled")
    elif e:
        A.job_finish(job["id"], "failed", error=str(e.get("message", e))[:500])
    elif r["finish_reason"] == "cancelled":
        A.job_finish(job["id"], "cancelled")
    else:
        A.job_finish(job["id"], "done", result=G._completion(r))


def in_hours(spec, hour):
    if not spec:
        return True
    a, b = (int(x) for x in spec.split("-"))
    return a <= hour < b if a < b else hour >= a or hour < b


def may_run():
    """The admin's conditions for background work: hours, and how busy the rest of the machine is."""
    cfg = G._config()
    if not in_hours(cfg.get("JOB_HOURS", ""), time.localtime().tm_hour):
        return False
    cap, last = float(cfg.get("JOB_MAX_CPU", 100)), list(G.samples)[-15:]
    cpu = [sum(s["cpu"]) / len(s["cpu"]) for s in last if s.get("cpu")]
    return cap >= 100 or G.sched.running or not cpu or sum(cpu) / len(cpu) <= cap


async def worker():
    """One job at a time, oldest first, and only while no interactive request is running."""
    while True:
        try:
            job = A.job_next()
            if job is None:
                wake.clear()
                try:
                    await asyncio.wait_for(wake.wait(), 60)
                except asyncio.TimeoutError:
                    A.jobs_prune()
                    A.log_prune()
                continue
            if not may_run():
                await asyncio.sleep(5)
                continue
            t0 = time.time()
            while (G.inflight or G.agents) and time.time() - t0 < MAX_WAIT_FOR_IDLE_S:
                await asyncio.sleep(0.5)
            if A.job_start(job["id"]):               # False: cancelled while waiting
                await run_job(job)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"job worker: {e!r}", flush=True)
            if job:
                A.job_finish(job["id"], "failed", error=repr(e)[:500])
            await asyncio.sleep(1)


async def jobs(request):
    """GET: my jobs, newest first (?status=). POST {"request": <chat request>, "tag"?}: queue it, returns the id."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    acc = request.state.acc
    if request.method == "GET":
        return JSONResponse({"jobs": A.job_list(acc["name"], request.query_params.get("status"))})
    j = await G._json(request)
    try:
        if not isinstance(j, dict) or set(j) - {"request", "tag"}:
            raise ValueError('body must be {"request": {"messages": [...]}, "tag"?: "..."}')
        prepare(acc, j.get("request"))
    except ValueError as e:
        return G._err(400, str(e), "bad_request")
    if (e := G._over_limit(acc)):
        return e
    if A.jobs_open(acc["name"]) >= A.settings()["max_queued_jobs"]:
        return G._err(429, "too many unfinished jobs for this account", "rate_limit")
    jid = A.job_create(acc["name"], j["request"], str(j["tag"])[:100] if j.get("tag") else None)
    wake.set()
    return JSONResponse({"id": jid, "status": "queued"}, status_code=202)


async def job(request):
    """GET (?wait=seconds, up to 60: return as soon as it is finished). DELETE: cancel it, or remove a finished one."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    acc, jid = request.state.acc, request.path_params["jid"]
    d = A.job_get(acc["name"], jid)
    if d is None:
        return G._err(404, f"no job {jid!r}", "not_found")
    if request.method == "DELETE":
        if d["status"] == "running":
            await G.cancel_matching(lambda i: i.get("client_id") == "job:" + jid)
            return JSONResponse({"id": jid, "status": "cancelling"})
        if d["status"] == "queued":
            A.job_finish(jid, "cancelled")
            return JSONResponse({"id": jid, "status": "cancelled"})
        A.job_delete(jid)
        return JSONResponse({"id": jid, "status": "deleted"})
    try:
        end = time.time() + min(60.0, max(0.0, float(request.query_params.get("wait", 0))))
    except ValueError:
        return G._err(400, "wait must be a number of seconds", "bad_request")
    while d and d["status"] in ("queued", "running") and time.time() < end and not await request.is_disconnected():
        await asyncio.sleep(0.5)
        d = A.job_get(acc["name"], jid)
    return JSONResponse(d) if d else G._err(404, f"no job {jid!r}", "not_found")


async def help_(request):
    """The API guide, so an agent only needs the URL. It holds no secrets."""
    return PlainTextResponse((Path(G.ROOT) / "API_HANDOFF.md").read_text(), media_type="text/markdown; charset=utf-8")


routes = [
    Route("/v1/help", help_),
    Route("/v1/profiles", profiles), Route("/v1/profiles/{name}", item, methods=["GET", "PUT", "DELETE"]),
    Route("/v1/tools/{name}", item, methods=["GET", "PUT", "DELETE"]),
    Route("/v1/jobs", jobs, methods=["GET", "POST"]), Route("/v1/jobs/{jid}", job, methods=["GET", "DELETE"]),
]
