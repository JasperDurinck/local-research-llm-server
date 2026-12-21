"""GET /v1/data: what this server keeps, for how long, who can read it and what can leave the machine, for the page "Your data".
The facts come from the present settings, so they stay true when an admin changes them; the admin adds a text of their own
(where the storage is, what may be entered). Shown to others only if the admin switches it on."""
import socket
from urllib.parse import urlsplit

from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import config as C
import db as D
import live
import policy as Pol
import projects as P
import safety
import tools as T

JOB_DAYS = A.jobs_prune.__defaults__[0]


def facts(acc):
    s, pol = A.settings(), Pol.of(acc)
    me_only, h = "you", s["history"]
    keep = [
        {"what": "Chats", "long": {"off": "not stored", "on": "", "choice": ""}[h["mode"]] or ("until you delete them" if not h["days"] else f"until nobody used them for {h['days']} days, or you delete them"), "who": "you, and the people you share a chat with"},
        *([{"what": "Temporary chats", "long": "never stored: only in your browser, until you close the page" + ("; text that a model read from your pictures stays in the memory of the server for at most two hours after the last use" if G.Media.reader() else ""), "who": "only you"}] if h["mode"] != "on" else []),
        {"what": "Files you add to a chat: the text of documents, and pictures", "long": "with the chat; at most a day if they are in no chat", "who": "you, and the people you share the chat with"},
        {"what": "Projects: files, results and instructions", "long": "until they are deleted; a file keeps its last 20 versions", "who": "the members of the project"},
        {"what": "Agents: instructions, notes and people", "long": "until they are deleted; a list of which tools were used, by whom and when, as long as the request log", "who": "the people of the agent; the list of used tools: its owner"},
        *([{"what": "Messages to other people", "long": f"{d} days" if (d := s["talks"]["keep_days"]) else "until they are deleted", "who": "the people in the conversation"}] if s["talks"]["enabled"] else []),
        *([{"what": "That you accepted the rules, when, and their text", "long": "as long as your account", "who": "you and the admins"}] if s["terms"]["enabled"] else []),
        {"what": "What an agent remembers about you", "long": "until you delete it, or leave the agent; when it is full the oldest goes", "who": "only you"},
        {"what": "Answers that nobody came back for", "long": f"up to {live.KEEP_DAYS} days", "who": me_only},
        {"what": "Background jobs and batches: inputs and answers", "long": f"{JOB_DAYS} days after they finish", "who": me_only},
        {"what": "Tasks, profiles and tools you store", "long": "until you delete them", "who": "you; what an admin shares, everyone"},
        {"what": "What admins changed: settings, rights, accounts", "long": f"{s['admin_log_days']} days", "who": "the admins"},
        {"what": "Request log: time, model, number of tokens", "long": f"{s['log_days']} days", "who": "you and the admins"}]
    if s["log_content"]:
        keep.append({"what": "Request log: text of questions and answers", "long": f"{s['log_days']} days", "who": me_only})
    b = sorted((A.DB.parent / "backups").glob("*.db"))
    if b:
        keep.append({"what": "Backups of all of this", "long": "the newest 14 are kept, so what you delete stays in them for a while", "who": "who manages the server"})
    out, named = {}, set()
    for n, t in {**T.TOOLS, **P.custom_tools(acc)}.items():
        if t.get("tells") and t.get("host"):
            named.add(t["host"])
        if Pol.may_use(pol, n) and (h := t.get("host") or (urlsplit(t["url"]).netloc if t.get("url") else None)):
            out.setdefault(h, []).append(n)
    leaves = [{"to": h, "what": "what the tool is asked, such as a search term" + (", and your account name" if h in named else ""), "when": "tools: " + ", ".join(ns)} for h, ns in sorted(out.items())]
    for c in s["checks"]:
        if c.get("url"):
            w = [x for x, on in (("questions", c.get("input", True)), ("answers", c.get("output", True))) if on]
            leaves.append({"to": urlsplit(c["url"]).netloc, "what": " and ".join(w), "when": f"always: the check {c['name']!r} of the admin"})
    return {"server": socket.gethostname(), "folder": str(A.DB.parent.resolve()), "kept": keep, "leaves": leaves, "idle_min": G._idle_min(), "tasks_folder": str(G.TASKS.resolve())}


def protection():
    s = A.settings()
    return safety.facts(C.ROOT, A.DB.parent, C.config().get("HOST", "127.0.0.1"), s["sso"].get("public_url", "").startswith("https://"), D.kind(A.db_url()), G.Media.files_dir(), s)


@Adm.handler(admin=False)
async def data(request, acc, j):
    s = A.settings()
    if not s["show_data"] and not G._admin(acc):
        return G._err(403, "the admin does not show this", "forbidden")
    f, show = facts(acc), set(s["data_show"])
    admin = G._admin(acc)
    f["safety"] = [x if admin else {k: v for k, v in x.items() if k != "do"} for x in protection()]
    out = {"shown": s["show_data"], "text": s["data_text"], "short": s["data_short"], "show": sorted(show), "idle_min": f["idle_min"]}
    for part, keys in (("place", ("server", "folder", "tasks_folder")), ("safety", ("safety",)), ("kept", ("kept",)), ("leaves", ("leaves",))):
        if part in show or admin:
            out.update({k: f[k] for k in keys})
    return out


routes = [Route("/v1/data", data)]
