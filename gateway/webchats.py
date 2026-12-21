"""Conversations of the web page: one JSON document each, stored under the account that started it (the owner).

The owner can let other accounts in. Everyone in a chat reads all of it and can write in it. "rev" counts the saves: a save of a
shared chat must name the rev it is based on, so two people can never overwrite each other unnoticed (409: load it again).
"pending" is an answer that is being written; its "by" is set here, never by the page, because it decides who may follow the
answer (live.py). Archiving is a private mark: it hides a chat from one's own list only.
"""
import json, re

from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import db as D

MAX_PEOPLE = 50
MAX_CHATS = 5000
OURS = ("owner", "people", "archived")                   # added when a chat is read, not stored


def db():
    return A.db()


def init():
    db().executescript("""
        CREATE TABLE IF NOT EXISTS chat_people(owner TEXT NOT NULL, chat TEXT NOT NULL, account TEXT NOT NULL, PRIMARY KEY(owner, chat, account));
        CREATE INDEX IF NOT EXISTS chat_people_account ON chat_people(account);
        CREATE TABLE IF NOT EXISTS chat_archive(account TEXT NOT NULL, owner TEXT NOT NULL, chat TEXT NOT NULL, PRIMARY KEY(account, owner, chat));
    """)


def people(owner, wid):
    return [r["account"] for r in db().execute("SELECT account FROM chat_people WHERE owner=? AND chat=? ORDER BY rowid", (owner, wid))]


def may(me, owner, wid):
    return me == owner or bool(db().execute("SELECT 1 FROM chat_people WHERE owner=? AND chat=? AND account=?", (owner, wid, me)).fetchone())


def get(me, owner, wid):
    """The chat as this account may see it, or None: not there and not allowed look the same."""
    if not may(me, owner, wid) or not (c := A.item_get(owner, "webchat", wid)):
        return None
    arch = db().execute("SELECT 1 FROM chat_archive WHERE account=? AND owner=? AND chat=?", (me, owner, wid)).fetchone()
    return {**c, "id": wid, "rev": c.get("rev", 0), "owner": owner, "people": people(owner, wid), "archived": bool(arch)}


def follows(me, owner, wid, cid):
    """The account whose running answer "cid" this one may read because it belongs to a chat they share, or None."""
    c = get(me, owner, wid)
    p = (c or {}).get("pending") or {}
    return p.get("by") if p.get("id") == cid else None


@D.server
def _forget(owner, wid):
    G.Media.forget_chat(owner, wid)
    for t in ("chat_people", "chat_archive"):
        db().execute(f"DELETE FROM {t} WHERE owner=? AND chat=?", (owner, wid))
    db().execute("DELETE FROM shared_chats WHERE account=? AND chat=?", (owner, wid))


def forget_account(name):
    """Called before an account is deleted: a chat shared with others goes to the one who has been in it longest."""
    for r in db().execute("SELECT DISTINCT chat FROM chat_people WHERE owner=?", (name,)).fetchall():
        wid, ps = r["chat"], people(name, r["chat"])
        c, heir = A.item_get(name, "webchat", wid), ps[0]
        if c and A.item_get(heir, "webchat", wid) is None:
            A.item_put(heir, "webchat", wid, c)
            G.Media.move_chat(name, wid, heir)
            for p in ps[1:]:
                db().execute("INSERT OR IGNORE INTO chat_people(owner, chat, account) VALUES(?,?,?)", (heir, wid, p))
            db().execute("UPDATE chat_archive SET owner=? WHERE owner=? AND chat=?", (heir, name, wid))
        _forget(name, wid)
    db().execute("DELETE FROM chat_people WHERE account=?", (name,))
    db().execute("DELETE FROM chat_archive WHERE account=? OR owner=?", (name, name))


def _owner(request, me):
    return request.query_params.get("owner") or me


@Adm.handler(admin=False)
async def webchats(request, acc, j):
    """GET: my chats and those others let me in. ?shared=1: only id, owner and rev of shared ones, to notice changes cheaply."""
    me = acc["name"]
    ids = [(r["owner"], r["chat"]) for r in db().execute("SELECT owner, chat FROM chat_people WHERE account=? OR owner=? GROUP BY owner, chat", (me, me))]
    if request.query_params.get("shared") == "1":
        return {"chats": [{"id": w, "owner": o, "rev": r["rev"] or 0, "people": people(o, w)} for o, w in ids if (r := db().execute(
            "SELECT json_extract(data, '$.rev') AS rev FROM items WHERE account=? AND kind='webchat' AND name=?", (o, w)).fetchone())]}
    shared = {}
    for r in db().execute("SELECT chat, account FROM chat_people WHERE owner=? ORDER BY rowid", (me,)):
        shared.setdefault(r["chat"], []).append(r["account"])
    arch = {r["chat"] for r in db().execute("SELECT chat FROM chat_archive WHERE account=? AND owner=?", (me, me))}
    own = [{**c, "id": w, "rev": c.get("rev", 0), "owner": me, "people": shared.get(w, []), "archived": w in arch} for w, c in A.items(me, "webchat").items()]
    return {"chats": sorted(own + [c for o, w in ids if o != me and (c := get(me, o, w))], key=lambda c: -(c.get("updated") or 0))}


@Adm.handler(admin=False)
async def webchat(request, acc, j):
    """GET, PUT (the whole document), DELETE (owner). ?owner=name for a chat of someone else."""
    me, wid = acc["name"], request.path_params["wid"]
    owner = _owner(request, me)
    missing = lambda: G._err(404, "no such chat", "not_found")
    if not may(me, owner, wid):
        return missing()
    if request.method == "GET":
        return get(me, owner, wid) or missing()
    if request.method == "DELETE":
        if owner != me:
            return G._err(403, "only the owner can delete this chat; you can leave it", "forbidden")
        _forget(owner, wid)
        return {"deleted": A.item_delete(owner, "webchat", wid)}
    if (e := G.Hist.closed()):
        return e
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", wid) or len(json.dumps(j)) > 5_000_000 or not isinstance(j.get("messages"), list):
        raise ValueError("not a conversation, or larger than 5 MB")
    ids = [f.get("id") for m in j["messages"] if isinstance(m, dict) and isinstance(m.get("files"), list) for f in m["files"] if isinstance(f, dict)]
    ids += [j["pending"].get("id")] if isinstance(j.get("pending"), dict) else []
    if any(i is not None and not (isinstance(i, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", i)) for i in ids):       # the pages of others make addresses of them
        raise ValueError("an id in this chat is not valid")
    if (e := G.disk_full()):
        return e
    old = A.item_get(owner, "webchat", wid)
    if old is None and owner == me and A.db().execute("SELECT COUNT(*) FROM items WHERE account=? AND kind='webchat'", (me,)).fetchone()[0] >= MAX_CHATS:
        raise ValueError(f"at most {MAX_CHATS} chats per account; delete some first")
    if old is None and owner != me:
        return missing()
    rev = (old or {}).get("rev", 0)
    if old and people(owner, wid) and j.get("rev") != rev:
        return G._err(409, "someone else has written in this chat meanwhile; load it again", "conflict")
    new = {k: v for k, v in j.items() if k not in OURS}
    if isinstance(new.get("pending"), dict):
        was = (old or {}).get("pending") or {}
        new["pending"] = {**new["pending"], "by": was.get("by", owner) if was.get("id") == new["pending"].get("id") else me}
    else:
        new.pop("pending", None)
    A.item_put(owner, "webchat", wid, {**new, "id": wid, "rev": rev + 1})
    return {"saved": wid, "rev": rev + 1}


@Adm.handler(admin=False)
async def person(request, acc, j):
    """PUT: let an account into my chat. DELETE: take it out again, or leave a chat of someone else."""
    me, wid, who = acc["name"], request.path_params["wid"], request.path_params["account"]
    owner = _owner(request, me)
    if not may(me, owner, wid) or A.item_get(owner, "webchat", wid) is None:
        return G._err(404, "no such chat", "not_found")
    if owner != me and not (request.method == "DELETE" and who == me):
        return G._err(403, "only the owner decides who is in this chat", "forbidden")
    if request.method == "DELETE":
        db().execute("DELETE FROM chat_people WHERE owner=? AND chat=? AND account=?", (owner, wid, who))
        db().execute("DELETE FROM chat_archive WHERE account=? AND owner=? AND chat=?", (who, owner, wid) if who != owner else ("", "", ""))
    else:
        if who == me:
            raise ValueError("you are the owner")
        if A.account(who) is None:
            raise ValueError(f"there is no account {who!r}")
        if len(people(owner, wid)) >= MAX_PEOPLE:
            raise ValueError(f"at most {MAX_PEOPLE} people in a chat")
        db().execute("INSERT OR IGNORE INTO chat_people(owner, chat, account) VALUES(?,?,?)", (owner, wid, who))
    return {"people": people(owner, wid) if may(me, owner, wid) else []}      # who left has nothing to do with it any more


@Adm.handler(admin=False)
async def archive(request, acc, j):
    """PUT {"archived": true | false}: only for my own list."""
    me, wid = acc["name"], request.path_params["wid"]
    owner = _owner(request, me)
    if not may(me, owner, wid) or A.item_get(owner, "webchat", wid) is None:
        return G._err(404, "no such chat", "not_found")
    if j.get("archived") is True:
        db().execute("INSERT OR IGNORE INTO chat_archive(account, owner, chat) VALUES(?,?,?)", (me, owner, wid))
    else:
        db().execute("DELETE FROM chat_archive WHERE account=? AND owner=? AND chat=?", (me, owner, wid))
    return {"archived": j.get("archived") is True}


routes = [
    Route("/v1/webchats", webchats), Route("/v1/webchats/{wid}", webchat, methods=["GET", "PUT", "DELETE"]),
    Route("/v1/webchats/{wid}/people/{account}", person, methods=["PUT", "DELETE"]), Route("/v1/webchats/{wid}/archive", archive, methods=["PUT"]),
]
