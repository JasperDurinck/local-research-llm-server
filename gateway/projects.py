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

PROFILE_FIELDS = {"description": str, "system": str, "info": str, "use_tools": (str, list, bool, dict), "think": bool,
                  "guard": dict, "agent": bool, "tiers": list, "max_tokens": int, "temperature": (int, float), "model": str, "shared": bool}
PROFILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MAX_INFO = 40_000                 # characters, about 10k tokens: a long first reading on a CPU, then cached


def visible(account, kind):
    """The account's own items plus those the admin shares (with everyone, or with the tiers the item names); own items win."""
    if account == "admin":
        return A.items("admin", kind)
    acc = A.account(account)
    tier = G.Pol.of(acc)["tier"] if acc else None
    out = {n: d for n, d in A.items("admin", kind).items() if d.get("shared") and (not d.get("tiers") or tier is None or tier in d["tiers"])}
    return {**out, **A.items(account, kind)}


# ---------- agents that ask other agents: a profile with "agent": true can be asked by a model through the tool ask_agent ----------
class Chain:
    """Shared by a request and everything it starts: how deep, how many calls and how many tokens are still allowed."""
    def __init__(self, acc):
        a = G.Pol.of(acc)["agents"]
        self.depth, self.calls, self.tokens, self.path = a["depth"], a["calls"], a["tokens"], ()
        self.shared = {"calls": 0, "tokens": 0}

    def below(self, name):
        c = object.__new__(Chain)
        c.__dict__.update(self.__dict__, path=self.path + (name,))
        return c

    def spend(self, n):
        if self.path:
            self.shared["tokens"] += n or 0

    def why_not(self, name):
        if len(self.path) >= self.depth:
            return f"agents may call each other at most {self.depth} deep"
        if name in self.path:
            return f"{name} is already working on this; agents may not call in a circle"
        if self.shared["calls"] >= self.calls:
            return f"the limit of {self.calls} agent calls for this request is used up"
        if self.shared["tokens"] >= self.tokens:
            return f"the limit of {self.tokens} tokens for agents in this request is used up"


def agents_of(acc, chain=None):
    both = {**G.Ag.askable(acc["name"]), **visible(acc["name"], "profile")}
    return {n: d for n, d in both.items() if (d.get("agent") or d.get("id")) and (chain is None or n not in chain.path)}


def agent_tool(acc, chain=None):
    """The tool ask_agent, if this account has agents and may still go deeper."""
    if acc.get("agent"):
        return {}
    chain = chain or Chain(acc)
    ag = agents_of(acc, chain)
    if not ag or len(chain.path) >= chain.depth:
        return {}
    return {"ask_agent": dict(name="ask_agent", set="agents", host=None, manual=True, fn=None, required=["agent", "message"], keywords="", params={
        "agent": {"type": "string", "enum": sorted(ag)}, "message": T.S("the complete question, with all it needs to know")},
        description="Ask a specialist and get its answer. " + " ".join(f"{n}: {(d.get('description') or 'no description')[:150]}." for n, d in sorted(ag.items())))}


async def ask_agent(acc, args, chain, client_id, priority):
    try:
        a = json.loads(args or "{}")
        name, text = a["agent"], a["message"]
        if not isinstance(name, str) or not isinstance(text, str) or not text.strip():
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return {"error": 'give "agent" and "message"'}
    if name not in agents_of(acc):
        return {"error": f"there is no agent {name!r}"}
    if why := chain.why_not(name):
        return {"error": why}
    if G._over_limit(acc):
        return {"error": "the daily limit of this account is used up"}
    chain.shared["calls"] += 1
    sub = chain.below(name)
    try:
        aid, ms = agents_of(acc)[name].get("id"), [{"role": "user", "content": text}]
        if aid:
            acc = G.Ag.enter(acc, j := {"agent": aid, "messages": ms, "memory": False})
        else:
            j = expand(acc, {"profile": name, "messages": ms})
        names = G._tool_names(j.pop("use_tools", None), j["messages"], acc)
        want, e = G._pick(acc, j.get("model"))
        if e:
            raise ValueError(json.loads(e.body)["error"]["message"])
    except ValueError as e:
        return {"error": str(e)}
    j.setdefault("max_tokens", 800)
    j.setdefault("temperature", 0.2)
    j.setdefault("chat_template_kwargs", {"enable_thinking": False})
    r, err = await G._agent_collect(G._agent(acc, "/v1/agents/" + name, j, names, want, None, client_id, priority, sub))
    if err:
        return {"error": str(err.get("message", err))[:300]}
    return {"agent": name, "answer": r["content"].strip(), **({"unfinished": r["finish_reason"]} if r["finish_reason"] != "stop" else {}),
            **({"used": [x["name"] for x in r["tool_runs"]]} if r["tool_runs"] else {})}


def custom_tools(acc):
    if acc.get("agent"):                       # working as an agent: its tools, not those of the account
        return G.Ag.tools_of(acc)
    hosts = None if G._admin(acc) else A.settings()["tool_hosts"]
    own_ok = G.Pol.of(acc)["own_tools"]
    out, mine = {}, A.items(acc["name"], "tool")
    for n, d in visible(acc["name"], "tool").items():
        # what the admin shares is trusted; an own tool only as far as this person may now: someone can have been an admin when it was made
        ok = d.get("shared") if n not in mine else own_ok and T.host_of(d["url"]) in (hosts or ()) and not any(str(v).startswith("env:") for v in (d.get("headers") or {}).values())
        if hosts is None or ok:                    # removing a host disables its tools
            out[n] = T.http_tool(n, d)
    return out


# ---------- which tools the chat page uses: each account chooses for itself ("use_tools": "mine") ----------
WHEN = ("auto", "always", "off")


def my_tools(acc):
    """{"when", "tools": [...]}: every tool this account can use, with whether it is on. Until someone chooses, all tools that only read are on."""
    c, p, own = A.item_get(acc["name"], "choice", "tools") or {}, G.Pol.of(acc), A.items(acc["name"], "tool")
    extra = {**custom_tools(acc), **agent_tool(acc)}
    on = c.get("tools", {})
    return {"when": c.get("when") or ("auto" if A.settings()["chat_tools"] else "off"), "tools": [
        {"name": n, "set": t["set"], "description": t["description"], "parameters": t["params"], "required": t["required"], "host": t["host"], "custom": n in extra,
         "mine": n in own, "shared": bool(t.get("shared")), "changes": bool(t.get("manual")) and n != "ask_agent", "tells": bool(t.get("tells")), "on": bool(on.get(n, not t.get("manual")))}
        for n, t in {**T.TOOLS, **extra}.items() if G.Pol.may_use(p, n)]}


def my_spec(acc):
    c = my_tools(acc)
    on, cat = [t["name"] for t in c["tools"] if t["on"]], {**T.TOOLS, **custom_tools(acc)}
    if c["when"] == "off" or not on:
        return None
    if c["when"] == "always":
        return on
    always = [n for n in on if n == "ask_agent" or cat[n].get("manual")]          # these are never found by keywords
    return {"auto": [n for n in on if n not in always], "always": always}


async def choice(request):
    """GET /v1/me/tools. PUT {"when"?: "auto" | "always" | "off", "tools"?: {name: true | false}}; names that are left out stay as they were."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    acc = request.state.acc
    if request.method == "PUT":
        j, c = await G._json(request), A.item_get(acc["name"], "choice", "tools") or {}
        names = {t["name"] for t in my_tools(acc)["tools"]}
        if not isinstance(j, dict) or set(j) - {"when", "tools"} or j.get("when", "auto") not in WHEN or not isinstance(j.get("tools", {}), dict) \
                or not all(n in names and isinstance(v, bool) for n, v in j.get("tools", {}).items()):
            return G._err(400, 'body: {"when": "auto", "always" or "off", "tools": {name: true or false}} with tools from GET /v1/me/tools', "bad_request")
        A.item_put(acc["name"], "choice", "tools", {**c, **({"when": j["when"]} if "when" in j else {}), "tools": {**c.get("tools", {}), **j.get("tools", {})}})
    return JSONResponse(my_tools(acc))


async def import_tools(request):
    """POST /v1/tools/_import {"url", "headers"?, "shared"?}: add all tools of a tool server; doing it again updates them."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    acc, j = request.state.acc, await G._json(request)
    try:
        if not isinstance(j, dict) or set(j) - {"url", "headers", "shared"}:
            raise ValueError('body: {"url": "http://host:port", "headers"?: {...}, "shared"?: true}')
        if not G.Pol.of(acc)["own_tools"]:
            raise ValueError("this account may not register its own tools")
        if j.get("shared") and not G._admin(acc):
            raise ValueError("only the admin can share with other accounts")
        have = A.items(acc["name"], "tool")
        url = str(j.get("url")).strip().rstrip("/")
        old = {n: d for n, d in have.items() if d.get("server") == url}
        heads = j["headers"] if "headers" in j else next((d["headers"] for d in old.values() if d.get("headers")), {})      # an update needs no key again
        shared = j["shared"] if "shared" in j else any(d.get("shared") for d in old.values())
        found = await T.read_server(url, heads, None if G._admin(acc) else A.settings()["tool_hosts"])
        if taken := [n for n in found if n in have and n not in old]:
            raise ValueError(f"you already have other tools with these names: {', '.join(taken)}")
        if len(have) - len(old) + len(found) > 100:
            raise ValueError("at most 100 tools per account")
    except (ValueError, T.ToolError) as e:
        return G._err(400, str(e), "bad_request")
    if shared or any(d.get("shared") for d in old.values()):
        G.AL.add(acc["name"], f"{'shared' if shared else 'stopped sharing'} the tools of {T.host_of(url)} {'with everyone' if shared else ''}".strip(), ", ".join(found))
    for n in old:
        A.item_delete(acc["name"], "tool", n)
    for n, d in found.items():
        A.item_put(acc["name"], "tool", n, {**d, **({"shared": True} if shared else {})})
    return JSONResponse({"added": [n for n in found if n not in old], "updated": [n for n in found if n in old], "removed": [n for n in old if n not in found]})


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
    T.select(d.get("use_tools") if d.get("use_tools") != "mine" else None, (), {**custom_tools(acc), "ask_agent": {"set": "agents", "manual": True}})
    if d.get("agent") and not d.get("description"):
        raise ValueError("an agent needs a description, so that others know when to ask it")
    if d.get("tiers") and (not d.get("shared") or not all(t in A.settings()["tiers"] for t in d["tiers"])):
        raise ValueError("tiers is a list of known tiers, for shared profiles")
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
    was = bool((A.item_get(acc["name"], kind, name) or {}).get("shared"))
    if request.method == "DELETE":
        if was:
            G.AL.add(acc["name"], f"deleted the shared {kind} {name}")
        return (JSONResponse({"deleted": name}) if A.item_delete(acc["name"], kind, name)
                else G._err(404, f"no {kind} {name!r} of yours", "not_found"))
    d = await G._json(request)
    try:
        if kind == "tool":
            if not G.Pol.of(acc)["own_tools"]:
                raise ValueError("this account may not register its own tools")
            old = A.item_get(acc["name"], "tool", name) or {}
            if isinstance(d, dict) and isinstance(d.get("headers"), dict) and "***" in d["headers"].values():     # shown as ***: not changed
                if T.host_of(str(d.get("url"))) != T.host_of(old.get("url", "")):
                    raise ValueError("the address changed: enter the values of the headers again")
                d["headers"] = {k: old.get("headers", {}).get(k, v) if v == "***" else v for k, v in d["headers"].items()}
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
    if was or d.get("shared"):
        G.AL.add(acc["name"], f"{'changed' if was and d.get('shared') else 'shared' if d.get('shared') else 'stopped sharing'} the {kind} {name}", {k: d[k] for k in ("url", "description") if d.get(k)})
    return JSONResponse({"name": name, **_public(kind, d)})


# ---------- background jobs ----------
wake = None                       # asyncio.Event: set when a job is added
MAX_WAIT_FOR_IDLE_S = 600         # a job starts anyway after waiting this long for interactive requests


def prepare(acc, req):
    """Validate a job's chat request. Returns (account, body, tool names, model or None, keep-alive); raises ValueError.
    The account is the same one, working as an agent if the request names one."""
    if not isinstance(req, dict):
        raise ValueError('"request" must be a chat request: {"messages": [...], ...}')
    j = json.loads(json.dumps(req))
    acc = G.Ag.enter(acc, j)
    j = expand(acc, j)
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
    return acc, j, names, want, G._keep_cap(acc, keep)


async def run_job(job):
    acc = A.account(job["account"])
    if acc is None:
        return A.job_finish(job["id"], "failed", error="the account is disabled or deleted")
    if not job.get("store", 1):
        acc = {**acc, "nostore": True}
    try:
        acc, body, names, want, keep = prepare(acc, job["request"])
        r, e = await G._agent_collect(G._agent(acc, "/v1/jobs", body, names, want, keep, "job:" + job["id"]))
    except ValueError as ex:
        return A.job_finish(job["id"], "failed", error=str(ex))
    if e and e.get("code") == 499:
        A.job_finish(job["id"], "cancelled")
    elif e:
        A.job_finish(job["id"], "failed", error=str(e.get("message", e))[:500])
    elif r["finish_reason"] == "cancelled":
        A.job_finish(job["id"], "cancelled")
    elif r["finish_reason"] == "time_limit":
        A.job_finish(job["id"], "failed", error=G._stopped({"overtime": True})[1])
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
    if G.R.pauser.paused or G.Ag_.now_is("down"):
        return False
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
                    G.Ag.prune()
                    G.Media.prune()
                    G.AL.prune()
                    G.Hist.prune()
                    G.Talks.prune()
                    G.Ag_.prune()
                continue
            if not may_run():
                await asyncio.sleep(5)
                continue
            t0 = time.time()
            while (any(i["priority"] < 2 for i in G.inflight.values()) or any(not a.get("asking") for a in G.agents.values())) and time.time() - t0 < MAX_WAIT_FOR_IDLE_S:
                await asyncio.sleep(0.5)
            if A.job_start(job["id"]):               # False: cancelled while waiting
                with G.D.acting(job["account"]):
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
        if not isinstance(j, dict) or set(j) - {"request", "tag", "store"} or not isinstance(j.get("store", True), bool):
            raise ValueError('body must be {"request": {"messages": [...]}, "tag"?: "...", "store"?: true}')
        prepare(acc, j.get("request"))
    except ValueError as e:
        return G._err(400, str(e), "bad_request")
    if (e := G._over_limit(acc) or G.disk_full()):
        return e
    if A.jobs_open(acc["name"]) + G.Tk.open_count(acc["name"]) >= (cap := G.Pol.of(acc)["max_queued_jobs"]):
        return G._err(429, "too many unfinished jobs for this account" if cap else "this account may not use background jobs", "rate_limit")
    jid = A.job_create(acc["name"], j["request"], str(j["tag"])[:100] if j.get("tag") else None, not G.Hist.pop(j))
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


GUIDES = {"": "API_HANDOFF.md", "tasks": "docs/TASKS.md", "tools": "docs/TOOLS.md", "agents": "docs/AGENTS.md", "media": "docs/MEDIA.md", "cli": "docs/CLI.md", "guide": "docs/GUIDE.md", "deploy": "docs/DEPLOY.md", "database": "docs/DATABASE.md"}


async def help_(request):
    """The API guides, so an agent only needs the URL. They hold no secrets."""
    f = GUIDES.get(request.path_params.get("topic", ""))
    if f is None:
        return G._err(404, f"guides: {', '.join(x for x in GUIDES if x)}", "not_found")
    return PlainTextResponse((Path(G.ROOT) / f).read_text(), media_type="text/markdown; charset=utf-8")


routes = [
    Route("/v1/help", help_), Route("/v1/help/{topic}", help_),
    Route("/v1/profiles", profiles), Route("/v1/profiles/{name}", item, methods=["GET", "PUT", "DELETE"]),
    Route("/v1/me/tools", choice, methods=["GET", "PUT"]), Route("/v1/tools/_import", import_tools, methods=["POST"]),
    Route("/v1/tools/{name}", item, methods=["GET", "PUT", "DELETE"]),
    Route("/v1/jobs", jobs, methods=["GET", "POST"]), Route("/v1/jobs/{jid}", job, methods=["GET", "DELETE"]),
]
