"""Asking the person before the model uses a tool.

Only for requests that say someone is there to answer: the chat page sends "tool_approval" with a streamed request. Then, at the moment the
model calls a tool, the stream gets one event {"tool_approval": {...}} and the work waits for POST /v1/approvals/{id}. Nothing runs
meanwhile: no slot is held, and the time limit of the tool starts after the answer. It is a safety step for the person, not an access
right: what an account may use is decided in policy.py and by the owner of an agent, and programs are not asked.

Which tools (setting "tool_approval"):
  first     tools that send something to another address or change something. One that only reads can be allowed for always.
  changes   only tools that can change something. These can be allowed for the rest of a chat, never for always.
  off       nobody is asked
"""
import asyncio, contextlib, json, secrets, time

from starlette.responses import JSONResponse
from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import tools as T

MODES = ("first", "changes", "off")
WAIT_S = 1800                            # then it counts as "no"
waiting = {}                             # id -> {"account", "future", "changes"}
NO = {"error": "The user did not allow this call. Do not try it again; answer without it, or say what you would need it for.", "not_allowed": True}


def key_of(acc, name, tool):
    """What a lasting permission is for: this tool, at this address, of this agent. Anything else asks again."""
    return f"{(acc.get('agent') or {}).get('id', '')}/{name}@{tool.get('where') or tool.get('host') or ''}"


def check(spec):
    """"tool_approval" of a request: what was allowed before in this chat."""
    if spec is None:
        return None
    if not isinstance(spec, dict) or set(spec) - {"all", "tools"} or not isinstance(spec.get("all", False), bool) \
            or not isinstance(spec.get("tools", []), list) or not all(isinstance(t, str) for t in spec.get("tools", [])):
        raise ValueError('"tool_approval" is {"all"?: true, "tools"?: [keys]}')
    return {"all": spec.get("all", False), "tools": set(spec.get("tools", [])[:500])}


class Asker:
    """Shared by a request and the agents it asks."""
    def __init__(self, acc, spec, me):
        self.me, self.who, self.mode = me, acc["name"], A.settings()["tool_approval"] if spec is not None else "off"
        self.all, self.ok = (spec or {}).get("all", False), set((spec or {}).get("tools", ()))
        self.events, self.lock = asyncio.Queue(), asyncio.Lock()

    def _free(self, key, changes):
        return key in self.ok or not changes and (self.all or A.item_get(self.who, "approval", key) is not None)

    async def allowed(self, acc, name, args, tool):
        changes = bool(tool.get("manual")) and name != "ask_agent"
        if self.mode == "off" or not changes and (self.mode == "changes" or not tool.get("host")):
            return True
        key = key_of(acc, name, tool)
        async with self.lock:                          # one question at a time; the answer may settle the next one
            if self._free(key, changes):
                return True
            if self.me["cancelled"]:
                return False
            aid, f = secrets.token_urlsafe(12), asyncio.get_running_loop().create_future()
            waiting[aid] = {"account": self.who, "future": f, "changes": changes, "key": key, "name": name, "agent": (acc.get("agent") or {}).get("name"), "host": tool.get("host")}
            self.me["asking"] = True
            self.events.put_nowait({"object": "chat.completion.chunk", "choices": [], "tool_approval": {
                "id": aid, "key": key, "name": name, "arguments": args if isinstance(args, str) else json.dumps(args), "host": tool.get("host"), "changes": changes,
                "agent": (acc.get("agent") or {}).get("name"), "by": self.who}})
            yes, end = False, time.monotonic() + WAIT_S
            try:
                while not f.done() and not self.me["cancelled"] and time.monotonic() < end:
                    await asyncio.wait({f}, timeout=0.3)
                if f.done():
                    yes, remember = f.result()
                    if yes and remember == "all":
                        self.all = True
                    elif yes and remember in ("tool", "always"):
                        self.ok.add(key)
            finally:
                waiting.pop(aid, None)
                self.me["asking"] = False
                self.events.put_nowait({"object": "chat.completion.chunk", "choices": [], "tool_approval_done": {"id": aid, "allowed": yes}})
            return yes

    async def during(self, task):
        """The events that come up while `task` (the tool calls) runs. Ends when it is done; stops it if the reader goes away."""
        try:
            while not task.done():
                get = asyncio.ensure_future(self.events.get())
                try:
                    await asyncio.wait({task, get}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    if not get.done():
                        get.cancel()
                if get.done() and not get.cancelled():
                    yield get.result()
            while not self.events.empty():
                yield self.events.get_nowait()
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task


@Adm.handler(admin=False)
async def decide(request, acc, j):
    """POST {"allow": true | false, "remember"?: "tool" (this chat) | "all" (all that only read, this chat) | "always"}: only whoever was asked."""
    w = waiting.get(request.path_params["id"])
    if w is None or w["account"] != acc["name"]:
        return G._err(404, "nothing to allow: it was answered already, or the answer was stopped", "not_found")
    r = j.get("remember")
    if not isinstance(j.get("allow"), bool) or r not in (None, "tool", "all", "always"):
        raise ValueError('body: {"allow": true or false, "remember"?: "tool", "all" or "always"}')
    if w["changes"] and r in ("all", "always"):
        raise ValueError("a tool that can change something can only be allowed once or for this chat")
    if j["allow"] and r == "always":
        A.item_put(acc["name"], "approval", w["key"], {k: w[k] for k in ("name", "agent", "host")})
    if not w["future"].done():
        w["future"].set_result((j["allow"], r))
    return {"allowed": j["allow"]}


@Adm.handler(admin=False)
async def approvals(request, acc, j):
    """GET: the tools I always allow. DELETE ?key=...: ask me again (without key: for all of them)."""
    if request.method == "DELETE":
        k = request.query_params.get("key")
        for x in [k] if k else list(A.items(acc["name"], "approval")):
            A.item_delete(acc["name"], "approval", x)
    return {"mode": A.settings()["tool_approval"], "always": [{"key": k, **v} for k, v in sorted(A.items(acc["name"], "approval").items())]}


routes = [Route("/v1/approvals", approvals, methods=["GET", "DELETE"]), Route("/v1/approvals/{id}", decide, methods=["POST"])]
