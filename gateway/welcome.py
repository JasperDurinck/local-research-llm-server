"""The first time: rules that people agree to, and whether the tour is offered.

Rules (setting "terms"): off at first. When on, whoever signs in must agree before anything else works; this is checked here, for every request,
not only by the page. Programs with an API key go on, unless "programs" is on. The built-in admin (master key) is never stopped, so nobody can
lock themselves out. A new version asks everyone again. What someone agreed to is kept word for word, with the date.
"""
import hashlib, time
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import db as D

TEXT = """This server runs language models for research. The models are local: what you write and add stays on this server, unless {way}

The models are useful, but they are not always right. So a few simple rules:

- I use my own judgement. The model can be wrong, also when it sounds sure, so I check what matters.
- I think about which tools and applications I let it use, and what I send to them.
- I use it for research only, and not for real use, such as decisions about patients, unless that has been approved.
- I only enter data that I am allowed to use here."""
FREE = {"/v1/me", "/v1/terms", "/v1/logout", "/v1/login", "/v1/login/options", "/v1/register"}


def check_settings(t):
    old = A.settings()["terms"]
    if not isinstance(t, dict) or set(t) - {"enabled", "programs", "title", "text", "version", "again"}:
        raise ValueError("terms takes enabled, programs, title, text, and again: true to ask everyone again")
    for k in ("enabled", "programs", "again"):
        if k in t and not isinstance(t[k], bool):
            raise ValueError(f"terms: {k} must be true or false")
    if "title" in t and (not isinstance(t["title"], str) or len(t["title"]) > 80 or not t["title"].isprintable()):
        raise ValueError("terms: title is one line of at most 80 characters")
    if "text" in t and (not isinstance(t["text"], str) or len(t["text"]) > 10000 or "\x00" in t["text"]):
        raise ValueError("terms: text has at most 10000 characters")
    if "version" in t and (isinstance(t["version"], bool) or not isinstance(t["version"], int) or not 1 <= t["version"] <= 10**6):
        raise ValueError("terms: version is a whole number")
    new = {**old, **{k: v.replace("\r\n", "\n").strip() if isinstance(v, str) else v for k, v in t.items() if k != "again"}}
    if t.get("again"):
        new["version"] = old["version"] + 1
    return new


def standard():
    """The standard text, true for the way this server is set up."""
    s = A.settings()
    away = any(c.get("url") and urlsplit(c["url"]).hostname not in ("127.0.0.1", "localhost", "::1") for c in s["checks"])
    return TEXT.replace("{way}", "you let the model use a tool that sends something to another place" + (", and except for a check by the admin that runs elsewhere (see Your data)" if away else "") + "."
                        + (" The chat asks you before a tool does that." if s["tool_approval"] == "first" else ""))


def now():
    t = A.settings()["terms"]
    text = t["text"] or standard()
    return {**t, "title": t["title"] or "Before you start", "text": text, "id": hashlib.sha256(f"{t['title']}\n{text}".encode()).hexdigest()[:16]}


def agreed(name):
    return A.item_get(name, "terms", "agreed")


def must(acc):
    """Does this account still have to agree?"""
    t = A.settings()["terms"]
    return bool(t["enabled"] and acc["name"] != "admin" and ((agreed(acc["name"]) or {}).get("version") or 0) < t["version"])


def _must(acc):
    with D.acting(acc["name"]):
        return must(acc)


class TooLarge(Exception):
    pass


SMALL, LARGE = 64 * 2**10, 32 * 2**20


def max_body(scope):
    """How many bytes a request may have. Someone who is not signed in only needs a few, whatever the address."""
    p = scope["path"]
    if scope["method"] in ("GET", "HEAD") or p in ("/v1/login", "/v1/register", "/v1/logout"):
        return SMALL
    n = dict(scope["headers"]).get(b"content-length", b"")
    if n.isdigit() and int(n) <= SMALL:
        return SMALL
    r = Request(scope)
    if not (G._account(r) or G.is_master((r.headers.get("authorization") or "").removeprefix("Bearer ") or r.headers.get("x-api-key") or "")):
        return SMALL
    if p in G.WITH_FILES:
        return G.Media.max_body()
    if p == "/v1/attachments" or p.startswith("/v1/audio/"):
        return G.Media.max_bytes() + 2**20
    return LARGE if p.startswith(("/v1/batches", "/v1/tasks/", "/v1/projects/", "/v1/webchats/", "/v1/chats/")) else G.MAX_BODY


class Gate:
    """In front of the app: nothing of the API works before someone agreed."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        with D.acting(D.NOBODY):                  # until the sign-in is checked (app._authorized), the database shows nothing of anyone
            cap, got, begun = max_body(scope), 0, False
            too_big = G._err(413, f"the request is larger than {cap / 2**20:.3g} MB", "too_large")
            if (n := dict(scope["headers"]).get(b"content-length", b"")).isdigit() and int(n) > cap:
                return await too_big(scope, receive, send)

            async def counted():
                nonlocal got
                if got > cap:
                    raise TooLarge
                m = await receive()
                got += len(m.get("body") or b"")
                if got > cap:
                    raise TooLarge
                return m

            async def sending(m):
                nonlocal begun
                begun = True
                await send(m)
            try:
                await self._go(scope, counted, sending)
            except TooLarge:
                if not begun:
                    await too_big(scope, receive, send)

    async def _go(self, scope, receive, send):
        p = scope.get("path", "")
        if scope["type"] == "http" and p.startswith(("/v1/", "/admin/", "/stats")) and p not in FREE and (t := A.settings()["terms"])["enabled"]:
            r = Request(scope)
            by_key = bool(r.headers.get("authorization") or r.headers.get("x-api-key"))
            if (t["programs"] or not by_key) and (acc := G._account(r)) and _must(acc):
                return await G._err(403, "first read and accept the rules of this server: open its page in the browser", "terms")(scope, receive, send)
        await self.app(scope, receive, send)


def about(acc):
    t = now()
    return {"on": t["enabled"], "ask": must(acc)}


@Adm.handler(admin=False)
async def terms(request, acc, j):
    """GET: the rules, and when I agreed. POST {"id"}: I agree to the text with this id, as I have just read it."""
    t, mine = now(), agreed(acc["name"])
    if request.method == "POST":
        if not t["enabled"]:
            raise ValueError("there are no rules to accept")
        if j.get("id") != t["id"]:
            return G._err(409, "the rules were changed just now; read them again", "conflict")
        with D.system():
            if A.item_get("admin", "terms_text", t["id"]) is None:      # word for word what people agreed to
                A.item_put("admin", "terms_text", t["id"], {"title": t["title"], "text": t["text"], "t": time.time()})
        mine = {"version": t["version"], "id": t["id"], "t": time.time()}
        A.item_put(acc["name"], "terms", "agreed", mine)
    if not t["enabled"]:
        return {"on": False}
    return {"on": True, "ask": must(acc), "title": t["title"], "text": t["text"], "id": t["id"], "agreed": mine["t"] if mine else None}


@Adm.handler
async def people(request, acc, j):
    """GET /admin/terms: who agreed, when, to which version and text; and who did not yet."""
    t, l = now(), []
    for a in A.list_accounts():
        if not a["pending"]:
            g = agreed(a["name"]) or {}
            l.append({"account": a["name"], "t": g.get("t"), "version": g.get("version"), "text": g.get("id"), "ok": (g.get("version") or 0) >= t["version"]})
    return {"terms": t, "standard": standard(), "people": l, "texts": A.items("admin", "terms_text")}


@Adm.handler(admin=False)
async def tour(request, acc, j):
    """PUT {"done": true}: do not offer me the tour again."""
    A.item_put(acc["name"], "choice", "tour", {"t": time.time()})
    return {"done": True}


def offer_tour(acc):
    return A.settings()["tour"] and A.item_get(acc["name"], "choice", "tour") is None


routes = [Route("/v1/terms", terms, methods=["GET", "POST"]), Route("/admin/terms", people), Route("/v1/me/tour", tour, methods=["PUT"])]
