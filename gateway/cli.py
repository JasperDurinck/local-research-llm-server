"""The page Command line: people let an assistant of their choice, also one in a browser elsewhere, write commands, and run them here.

  GET  /v1/cli/guide   one text to copy: how to write commands, and (if allowed) what this person has and may do
  POST /v1/cli/check   what each command would do, in words, and what would change from what to what; runs nothing
  POST /v1/cli/run     one command, as this person; also gives the command that undoes it

A pasted text is not trusted. A command runs with the rights of whoever is signed in, never more, through the same handlers as the page
itself, so every limit and log holds. On top of that, people who are not admins can only run what is in commands.py: no keys,
passwords or chats. An admin opens the page (setting "cli") and chooses the areas, for everyone or per group (tier rule "cli").
"""
import json, re

import httpx
from starlette.responses import PlainTextResponse
from starlette.routing import Route

import accounts as A
import admin as Adm
import adminlog as AL
import app as G
import commands as K
import guard as Gd

CONTEXT = ("agents", "tools", "projects", "memory")
PASS = ("authorization", "x-api-key", "cookie", "x-llm-web", "x-llm-view", "host")
DO = {"changed": "Change", "made": "Make", "deleted": "Delete", "withdrew": "Withdraw", "added": "Add", "downloaded": "Download", "stopped": "Stop", "applied": "Apply", "saved": "Save", "restored": "Restore", "decided": "Decide"}
KEY = Gd.Filter({"secret": "block"})


def areas_of(acc):
    if acc["role"] == "admin":
        return list(K.AREAS)
    s = A.settings()["cli"]
    return [a for a in K.AREAS if a in G.Pol.of(acc)["cli"]] if s["enabled"] else []


def check_settings(c):
    old = A.settings()["cli"]
    if not isinstance(c, dict) or set(c) - set(old):
        raise ValueError(f"cli takes {', '.join(old)}")
    for k in ("enabled", "context"):
        if k in c and not isinstance(c[k], bool):
            raise ValueError(f"cli: {k} must be true or false")
    if "areas" in c:
        check_areas(c["areas"])
    if c.get("source") and not re.fullmatch(r"https://[\w.-]+(/[\w./~%-]*)?", str(c["source"])):
        raise ValueError("cli: source must be an https address")
    return {**old, **c}


def check_areas(l):
    if not isinstance(l, list) or not all(a in K.AREAS for a in l):
        raise ValueError(f"cli: areas are {', '.join(K.AREAS)}")


async def _call(request, method, path, body=None):
    """One request to this server itself, with the same sign-in. (status, answer)"""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=G.app), base_url=str(request.base_url), timeout=None) as c:
        r = await c.request(method, path, json=None if method == "GET" else body if body is not None else {}, headers={k: request.headers[k] for k in PASS if k in request.headers})
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r.text


def _one(x):
    """A command as the page sends it: {"m", "p", "b"}."""
    if not isinstance(x, dict) or x.get("m") not in ("GET", "POST", "PUT", "PATCH", "DELETE") or not isinstance(x.get("p"), str):
        raise ValueError("a command has a method, a path and perhaps JSON")
    if not re.fullmatch(r"/(admin|v1|stats)\b[\w./~%:@$?&=+,-]*", x["p"]) or ".." in x["p"] or "//" in x["p"] or re.match(r"/v1/cli\b", x["p"]):
        raise ValueError(f"{x['p'][:80]} is not a command of this server")
    return x["m"], x["p"], x.get("b")


def _why_not(acc, m, p, b):
    """None if this person may use the command here, else the reason in words."""
    if acc["role"] == "admin":
        return None
    hit = K.find(m, p)
    if hit is None:
        return "this is not one of the commands for this page"
    if hit[0] not in areas_of(acc):
        return f"the admin has not opened this here: {K.AREAS[hit[0]]}"
    if isinstance(b, dict) and b.get("headers"):
        return "keys do not belong in a command: add it yourself on the page Tools"
    if KEY.found(json.dumps(b, ensure_ascii=False) if b is not None else ""):
        return "this holds something that looks like a key or password"
    if p.endswith("/run") and isinstance(b, dict) and isinstance(b.get("inputs"), list) and len(b["inputs"]) > 20:
        return "at most 20 inputs here; use the API for more"
    return None


async def _now(request, m, p):
    """The present state of what a command changes, as {field: value}; None if there is no such thing, or nothing to compare."""
    q = p.split("?")[0]
    if m not in ("PATCH", "PUT", "DELETE") or "$id" in q:
        return None
    if q == "/v1/me/limit":
        return {"tokens_per_day": (await _call(request, "GET", "/v1/me"))[1]["limits"]["own_tokens_per_day"]}
    if q == "/v1/me/tools":
        d = (await _call(request, "GET", q))[1]
        return {"when": d["when"], "tools": {t["name"]: t["on"] for t in d["tools"]}}
    if q == "/admin/machine":
        d = (await _call(request, "GET", q))[1]
        return {x["key"]: x["value"] if x["changed"] else None for x in d["settings"]} if isinstance(d, dict) and "settings" in d else None
    if hit := re.fullmatch(r"/admin/models/([^/]+)", q):
        d = (await _call(request, "GET", "/admin/models"))[1]
        return next((x["own"] for x in d.get("models", []) if x["name"] == hit[1]), None) if isinstance(d, dict) else None
    if hit := re.fullmatch(r"/admin/accounts/([^/]+)", q):
        d = (await _call(request, "GET", "/admin/accounts"))[1]
        return next((x for x in d.get("accounts", []) if x["name"] == hit[1]), None) if isinstance(d, dict) else None
    if q == "/admin/settings" or re.fullmatch(r"/v1/(agents|projects|tools|profiles|tasks)/[^/]+", q):
        s, d = await _call(request, "GET", q)
        if s != 200 or not isinstance(d, dict):
            return None
        if q.startswith("/v1/agents/"):
            d["tools"] = [t["name"] for t in d["tools"]]
        return {k: v for k, v in d.items() if k not in ("name", "version") or q.startswith(("/v1/agents/", "/v1/projects/"))}
    return None


def _changes(now, b):
    if not isinstance(now, dict) or not isinstance(b, dict):
        return []
    part = {k: {x: now[k].get(x) for x in v} if isinstance(v, dict) and isinstance(now.get(k), dict) else now.get(k) for k, v in b.items()}
    return [x[:600] for x in AL.diff(part, b)][:40]


def _contents(b):
    """What a command sends along, when there is nothing to compare it with: people must see what is made or shared before they run it."""
    if not isinstance(b, dict):
        return []
    say = lambda k, v: "***" if AL.SECRET.search(k) and isinstance(v, (str, dict)) else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return [f"{k}: {t[:2000] + ' … (' + str(len(t)) + ' characters)' if len(t) > 2000 else t}" for k, t in ((k, say(k, v)) for k, v in list(b.items())[:40])]


async def _names(request):
    """{id: name} of the agents and projects, to speak of them by name."""
    out = {}
    for k in ("agents", "projects"):
        s, d = await _call(request, "GET", f"/v1/{k}")
        out.update({x["id"]: x["name"] for x in d[k]} if s == 200 else {})
    return out


def _words(m, p, names):
    if hit := K.find(m, p):
        n = hit[3]
        return hit[1], hit[2].replace("{}", f"“{names.get(n, n)}”" if n and n != "$id" else "that was just made")
    line = f"{m} {p.split('?')[0]}"
    t = next((w.format(*x.groups()) for rx, w in AL.WORDS if (x := re.fullmatch(rx, line))), None)
    if t:                                     # the words of the log say what was done; here it still has to happen
        first, _, rest = t.partition(" ")
        t = f"{DO.get(first, first)} {rest}"
    return ("read" if m == "GET" else "delete" if m == "DELETE" else "change"), (t if t else "Look up" if m == "GET" else line)


async def _undo(m, p, b, now, r):
    """The command that puts it back, or None."""
    q = p.split("?")[0]
    new = r.get("id") if isinstance(r, dict) else None
    if m == "POST" and new and (hit := re.fullmatch(r"(/v1/(?:agents|projects)(?:/[^/]+/(?:memory|notes))?)", q)):
        return {"m": "DELETE", "p": f"{hit[1]}/{new}"}
    if m == "PUT" and re.fullmatch(r"/v1/(tools|profiles|tasks)/[^/]+", q):
        return {"m": "PUT", "p": q, "b": {k: v for k, v in now.items() if k != "headers"}} if now else {"m": "DELETE", "p": q}      # a key that is there stays: see run()
    if m == "DELETE" and now and re.fullmatch(r"/v1/(tools|profiles|tasks)/[^/]+", q) and not now.get("headers"):
        return {"m": "PUT", "p": q, "b": now}
    if m in ("PATCH", "PUT") and now is not None and isinstance(b, dict) and not q.startswith("/admin/accounts"):
        old = {k: {x: now[k].get(x) for x in v if x in now[k]} if isinstance(v, dict) and isinstance(now.get(k), dict) and q == "/v1/me/tools" else now.get(k) for k, v in b.items() if k in now}
        return {"m": m, "p": q, "b": old} if old else None
    return None


def _handler(fn):
    async def h(request, acc, j):
        if not areas_of(acc):
            return G._err(403, "the command line is not open to this account; ask the admin", "forbidden")
        return await fn(request, acc, j)
    return Adm.handler(admin=False)(h)


@_handler
async def check(request, acc, j):
    """POST {"calls": [{"m", "p", "b"}]} -> for each: kind, words, changes, and "no" if it will not run."""
    l, out, names = j.get("calls"), [], await _names(request)
    if not isinstance(l, list) or not 1 <= len(l) <= 100:
        raise ValueError("1 to 100 commands at a time")
    for x in l:
        try:
            m, p, b = _one(x)
        except ValueError as e:
            out.append({"kind": "change", "words": "Not a command", "changes": [], "no": str(e)})
            continue
        kind, words = _words(m, p, names)
        no = _why_not(acc, m, p, b)
        now = await _now(request, m, p) if not no else None
        if not no and m in ("PATCH", "DELETE") and now is None and "$id" not in p and re.fullmatch(r"/v1/(agents|projects|tools|profiles|tasks)/[^/]+", p):
            no = "there is no such thing here, or it is not yours"
        if kind == "share" and m == "PUT" and p.startswith("/v1/tools/"):
            words += f": {str((b or {}).get('url'))[:120]}" if isinstance(b, dict) else ""
        if hit := re.search(r"/(?:people|members)/([^/?]+)$", p):
            words = words.replace("someone", hit[1])
        out.append({"kind": kind, "words": words, "changes": _changes(now, b) if m in ("PATCH", "PUT") and now is not None else _contents(b), "new": m == "PUT" and now is None and p.startswith(("/v1/tools/", "/v1/tasks/", "/v1/profiles/")), "no": no})
    return {"calls": out}


@_handler
async def run(request, acc, j):
    """POST {"m", "p", "b", "id"?: what $id stands for} -> {"status", "result", "id", "undo"}. One command; the page goes on with the next one."""
    last = j.get("id")
    if last is not None and not re.fullmatch(r"[\w.-]{1,64}", str(last)):
        raise ValueError("id is not an id")
    m, p, b = _one(j)
    if "$id" in json.dumps([p, b]):
        if last is None:
            raise ValueError("$id stands for the id of something that was made before in the same run; there is none yet")
        p, b = json.loads(json.dumps([p, b]).replace("$id", str(last)))
    if no := _why_not(acc, m, p, b):
        return G._err(403, no, "forbidden")
    now = await _now(request, m, p)
    if m == "PUT" and p.startswith("/v1/tools/") and isinstance(b, dict) and "headers" not in b and now and now.get("headers"):
        b = {**b, "headers": now["headers"]}          # shown as ***: the stored key stays, and only for the same address
    s, r = await _call(request, m, p, b)
    good = s < 400
    if good and m == "DELETE" and (hit := re.fullmatch(r"(/v1/agents/[^/]+/memory)/\d+", p)) is not None:
        now = None
    new = r.get("id") if good and m == "POST" and isinstance(r, dict) and re.fullmatch(r"/\w+/\w+", p) else None      # an agent or a project, not a note in one: then $id still means the agent
    return {"status": s, "result": r, "id": str(new) if new is not None else None, "undo": await _undo(m, p, b, now, r) if good and m != "GET" else None}


async def context(request, acc, parts):
    """What this person has and may do, as text for an assistant elsewhere. No keys, addresses, chats, files or names of other people."""
    me = (await _call(request, "GET", "/v1/me"))[1]
    on = [k for k, v in me["media"].items() if v is True]
    lim = me["limits"]
    out = ["## What this person has now", "", f"- Rights: {'admin' if me['role'] == 'admin' else 'normal user'}" + (f", group {me['tier']}" if me.get("tier") else ""), f"- Models: {', '.join(me['models'])}",
           f"- Limits: {lim['max_requests'] or 'no limit on'} requests at the same time, {lim['tokens_per_day'] or 'no limit on'} tokens per day", f"- Files and speech that work here: {', '.join(on) or 'none'}",
           f"- May add own tools: {'yes' if me['may']['own_tools'] else 'no'}", "- Agents on this server can: " + (", ".join({"memory": "remember people", "notes": "keep shared notes", "share": "be shared with colleagues", "keys": "have keys for programs"}[k] for k, v in me["agent_can"].items() if v) or "only talk"), ""]
    if "tools" in parts:
        d = (await _call(request, "GET", "/v1/me/tools"))[1]
        out += [f"### Tools in chats: {d['when']}", ""] + [f"- `{t['name']}` ({'on' if t['on'] else 'off'}{', own tool' if t['custom'] and t['name'] != 'ask_agent' else ''}{', can change something' if t['changes'] else ''}): {t['description']}" for t in d["tools"]] + [""]
    ags = (await _call(request, "GET", "/v1/agents"))[1]["agents"] if {"agents", "memory"} & set(parts) else []
    for a in ags:
        d = (await _call(request, "GET", f"/v1/agents/{a['id']}"))[1]
        out += [f"### Agent “{a['name']}”, id `{a['id']}`, {'own' if a['role'] == 'owner' else 'of someone else, may change it' if a['role'] == 'editor' else 'of someone else, may only use it'}", ""]
        if "agents" in parts:
            out += [f"- For: {d['description']}", f"- Model: {d['model'] or 'the one chosen in the chat'}; notes: {d['notes']}; remembers: {'yes' if d['memory'] else 'no'}; tools: {', '.join(t['name'] for t in d['tools']) or 'none'}", "- Instructions:", "", *("  > " + x for x in (d["instructions"] or "none").splitlines()), ""]
        if "memory" in parts:
            ms = (await _call(request, "GET", f"/v1/agents/{a['id']}/memory"))[1]["memory"]
            out += ["- Remembers about this person:" + ("" if ms else " nothing"), *(f"  - number {m['id']}: {m['text']}" for m in ms), ""]
    if "projects" in parts:
        ps = (await _call(request, "GET", "/v1/projects"))[1]["projects"]
        out += ["### Projects", ""] + ([f"- “{p['name']}”, id `{p['id']}`, {p['files']} files, {p['role']}" for p in ps] or ["none"]) + [""]
    return "\n".join(out)


@_handler
async def guide(request, acc, j):
    """GET ?with=agents,tools,projects,memory (what to add about me; default: the first three)."""
    s, mine = A.settings()["cli"], areas_of(acc)
    ask = request.query_params.get("with")
    parts = [x for x in (ask.split(",") if ask is not None else CONTEXT[:3]) if x in CONTEXT and x in mine]
    t = K.guide(mine)
    if s["source"]:
        t += f"\nThe source code and the complete documentation are public: {s['source']}. If you can open web pages, start with docs/CLI.md there.\n"
    if acc["role"] == "admin":
        t += "\n---\n\n" + (await _call(request, "GET", "/admin/help?setup=1"))[1] + "\n---\n"
    if acc["role"] == "admin" or s["context"]:
        t += "\n" + await context(request, acc, parts)
    return PlainTextResponse(t + "\n---\n\nAsk me now what I want to set up or change.\n", media_type="text/markdown; charset=utf-8")


routes = [Route("/v1/cli/guide", guide), Route("/v1/cli/check", check, methods=["POST"]), Route("/v1/cli/run", run, methods=["POST"])]
