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
import live
import policy as Pol
import projects as P
import tools as T

JOB_DAYS = A.jobs_prune.__defaults__[0]


def facts(acc):
    s, pol = A.settings(), Pol.of(acc)
    me_only = "you"
    keep = [
        {"what": "Chats", "long": "until you delete them", "who": "you, and the people you share a chat with"},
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


@Adm.handler(admin=False)
async def data(request, acc, j):
    s = A.settings()
    if not s["show_data"] and not G._admin(acc):
        return G._err(403, "the admin does not show this", "forbidden")
    return {"shown": s["show_data"], "text": s["data_text"], "short": s["data_short"], **facts(acc)}


routes = [Route("/v1/data", data)]
