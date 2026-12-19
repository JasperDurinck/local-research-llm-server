"""Messages between people: one to one, or in a group. Text only, and no model is involved.

Off until an admin switches it on (setting "talks"), and can be left out per group (tier rule "talks": false). Only who is in a conversation can
read it: for everyone else, admins included, it does not exist. Whoever is added later sees what is written from then on. A text someone
deletes is really erased; only an empty place stays. Switching it off hides everything and deletes nothing.
"""
import re, secrets, time

from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import db as D

MAX_TEXT, MAX_PEOPLE, MAX_TALKS, PER_MINUTE = 8000, 100, 500, 60
GONE = "(deleted account)"


def db():
    return A.db()


def init():
    db().executescript("""
        CREATE TABLE IF NOT EXISTS talks(id TEXT PRIMARY KEY, pair TEXT UNIQUE, name TEXT, keeper TEXT, created REAL NOT NULL, updated REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS talk_people(talk TEXT NOT NULL, account TEXT NOT NULL, since INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(talk, account));
        CREATE INDEX IF NOT EXISTS talk_people_account ON talk_people(account);
        CREATE TABLE IF NOT EXISTS talk_messages(id INTEGER PRIMARY KEY AUTOINCREMENT, talk TEXT NOT NULL, account TEXT NOT NULL, text TEXT, created REAL NOT NULL, edited REAL);
        CREATE INDEX IF NOT EXISTS talk_messages_talk ON talk_messages(talk, id);
        CREATE TABLE IF NOT EXISTS talk_blocks(account TEXT NOT NULL, blocked TEXT NOT NULL, PRIMARY KEY(account, blocked));
    """)


def may(acc):
    return bool(acc) and A.settings()["talks"]["enabled"] and (acc["role"] == "admin" or G.Pol.of(acc)["talks"]) and not acc.get("only_agent")


def check_settings(t):
    old = A.settings()["talks"]
    if not isinstance(t, dict) or set(t) - set(old):
        raise ValueError(f"talks takes {', '.join(old)}")
    for k in ("enabled", "groups"):
        if k in t and not isinstance(t[k], bool):
            raise ValueError(f"talks: {k} must be true or false")
    if "keep_days" in t and (isinstance(t["keep_days"], bool) or not isinstance(t["keep_days"], int) or not 0 <= t["keep_days"] <= 36500):
        raise ValueError("talks: keep_days is a number of days; 0 = until people delete it")
    return {**old, **t}


class Missing(Exception):
    pass


def _in(tid, me):
    """The conversation and my place in it, or Missing: not mine and not there look the same."""
    t = db().execute("SELECT t.*, p.since, p.seen FROM talks t JOIN talk_people p ON p.talk=t.id AND p.account=? WHERE t.id=?", (me, tid)).fetchone()
    if t is None:
        raise Missing("no such conversation")
    return dict(t)


def people(tid):
    return [r["account"] for r in db().execute("SELECT account FROM talk_people WHERE talk=? ORDER BY rowid", (tid,))]


def blocked(by, who):
    return bool(db().execute("SELECT 1 FROM talk_blocks WHERE account=? AND blocked=?", (by, who)).fetchone())


def _person(name, me):
    """Someone I can write to."""
    n = str(name or "").strip().lower()
    if n == me:
        raise ValueError("that is you")
    if not may(A.account(n)):
        raise ValueError(f"there is nobody named {n[:40]!r} who uses messages")
    if blocked(n, me) or blocked(me, n):
        raise ValueError(f"you blocked {n}; take that back first" if blocked(me, n) else f"{n} does not receive messages from you")
    return n


def _last(tid):
    return db().execute("SELECT COALESCE(MAX(id), 0) FROM talk_messages WHERE talk=?", (tid,)).fetchone()[0]


def unread(me):
    return db().execute("""SELECT COUNT(*) FROM talk_people p JOIN talk_messages m ON m.talk=p.talk AND m.id>p.seen AND m.id>p.since AND m.account<>p.account AND m.text IS NOT NULL
                           WHERE p.account=?""", (me,)).fetchone()[0]


def _other(t, me):
    """The other one in a conversation of two, also when they left it or have not seen it yet."""
    x = next((x for x in (t["pair"] or "").split("|") if x and x != me), None)
    return x if x and x != t["id"] and A.account(x) else GONE


def _view(t, me):
    m = db().execute("SELECT account, text, created FROM talk_messages WHERE talk=? AND id>? ORDER BY id DESC LIMIT 1", (t["id"], t["since"])).fetchone()
    ps = people(t["id"])
    n = db().execute("SELECT COUNT(*) FROM talk_messages WHERE talk=? AND id>? AND id>? AND account<>? AND text IS NOT NULL", (t["id"], t["seen"], t["since"], me)).fetchone()[0]
    other = _other(t, me)
    return {"id": t["id"], "group": t["pair"] is None, "name": t["name"] if t["pair"] is None else other, "people": ps, "keeper": t["keeper"], "updated": t["updated"], "unread": n,
            "blocked": t["pair"] is not None and blocked(me, other), "last": {"by": m["account"], "text": (m["text"] or "")[:120], "t": m["created"]} if m else None}


def _drop(tid):
    for t in ("talk_people", "talk_messages"):
        db().execute(f"DELETE FROM {t} WHERE talk=?", (tid,))
    db().execute("DELETE FROM talks WHERE id=?", (tid,))


@D.server
def _leave(tid, who):
    db().execute("DELETE FROM talk_people WHERE talk=? AND account=?", (tid, who))
    left = people(tid)
    if not left:
        return _drop(tid)
    db().execute("UPDATE talks SET keeper=? WHERE id=? AND keeper=?", (left[0], tid, who))


def forget_account(name):
    for r in db().execute("SELECT talk FROM talk_people WHERE account=?", (name,)).fetchall():
        _leave(r["talk"], name)
    for r in db().execute("SELECT id, pair FROM talks WHERE pair IS NOT NULL").fetchall():
        if name in r["pair"].split("|"):      # a later account with this name starts anew
            db().execute("UPDATE talks SET pair=id WHERE id=?", (r["id"],))
    db().execute("UPDATE talk_messages SET account=? WHERE account=?", (GONE, name))
    db().execute("DELETE FROM talk_blocks WHERE account=? OR blocked=?", (name, name))


def prune():
    if days := A.settings()["talks"]["keep_days"]:
        db().execute("DELETE FROM talk_messages WHERE created<?", (time.time() - days * 86400,))


def handler(fn):
    async def h(request, acc, j):
        if not may(acc):
            return G._err(403, "messages are switched off here, or not open to this account", "forbidden")
        try:
            return await fn(request, acc["name"], j, request.path_params.get("tid"))
        except Missing as e:
            return G._err(404, str(e), "not_found")
    return Adm.handler(admin=False)(h)


def _text(x):
    if not isinstance(x, str) or not x.strip() or len(x) > MAX_TEXT or "\x00" in x:
        raise ValueError(f"a message has 1 to {MAX_TEXT} characters")
    return x.strip()


def _name(x):
    if not isinstance(x, str) or not 1 <= len(x.strip()) <= 80 or not x.isprintable():
        raise ValueError("a group has a name of 1 to 80 characters")
    return x.strip()


@handler
async def talks(request, me, j, tid):
    """GET: my conversations, newest first (?count=1: only how much is unread). POST {"people": [names], "name"?}: with a name a group, else one to one."""
    if request.method == "GET":
        if request.query_params.get("count") == "1":
            return {"unread": unread(me)}
        rows = db().execute("SELECT t.*, p.since, p.seen FROM talks t JOIN talk_people p ON p.talk=t.id AND p.account=? ORDER BY t.updated DESC", (me,)).fetchall()
        # who to suggest: only people this account already shares something with
        known = {r[0] for r in db().execute("""SELECT b.account FROM agent_people a JOIN agent_people b ON a.agent=b.agent WHERE a.account=?1 UNION SELECT b.account FROM members a JOIN members b ON a.project=b.project WHERE a.account=?1
            UNION SELECT account FROM chat_people WHERE owner=?1 UNION SELECT owner FROM chat_people WHERE account=?1 UNION SELECT b.account FROM talk_people a JOIN talk_people b ON a.talk=b.talk WHERE a.account=?1""", (me,))}
        return {"talks": [_view(dict(r), me) for r in rows], "groups": A.settings()["talks"]["groups"], "known": sorted(n for n in known if n != me and may(A.account(n))),
                "blocked": [r["blocked"] for r in db().execute("SELECT blocked FROM talk_blocks WHERE account=? ORDER BY blocked", (me,))]}
    ps = j.get("people")
    if not isinstance(ps, list) or not 1 <= len(ps) < MAX_PEOPLE:
        raise ValueError(f'"people" is a list of 1 to {MAX_PEOPLE - 1} account names')
    ps = list(dict.fromkeys(_person(p, me) for p in ps))
    group = "name" in j or len(ps) > 1
    if group and not A.settings()["talks"]["groups"]:
        raise ValueError("the admin has switched off groups; write to one person at a time")
    pair, now = None if group else "|".join(sorted((me, ps[0]))), time.time()
    if pair and (r := db().execute("SELECT id FROM talks WHERE pair=?", (pair,)).fetchone()):
        tid = r["id"]
        if me not in people(tid):             # I left it before: I see what is written from now on
            db().execute("INSERT INTO talk_people(talk, account, since, seen) VALUES(?,?,?,?)", (tid, me, _last(tid), _last(tid)))
        return _view(_in(tid, me), me)
    if db().execute("SELECT COUNT(*) FROM talk_people WHERE account=?", (me,)).fetchone()[0] >= MAX_TALKS:
        raise ValueError(f"at most {MAX_TALKS} conversations; leave some first")
    name, tid = _name(j.get("name")) if group else None, "t_" + secrets.token_hex(8)
    db().execute("INSERT INTO talks(id, pair, name, keeper, created, updated) VALUES(?,?,?,?,?,?)", (tid, pair, name, me if group else None, now, now))
    for p in [me, *(ps if group else [])]:    # the other person only gets to see it with the first message
        db().execute("INSERT INTO talk_people(talk, account) VALUES(?,?)", (tid, p))
    return _view(_in(tid, me), me)


@handler
async def talk(request, me, j, tid):
    """GET (?before=id for older, at most 100). POST {"text"}. PATCH {"seen": id} or {"name"}. DELETE: leave it; what I wrote stays for the others."""
    t = _in(tid, me)
    if request.method == "GET":
        b = request.query_params.get("before", "")
        rows = db().execute("SELECT id, account, text, created, edited FROM talk_messages WHERE talk=? AND id>? AND id<? ORDER BY id DESC LIMIT 100", (tid, t["since"], int(b) if b.isdigit() else 2**62)).fetchall()
        return {**_view(t, me), "messages": [{"id": r["id"], "by": r["account"], "text": r["text"], "t": r["created"], "edited": bool(r["edited"])} for r in reversed(rows)], "older": len(rows) == 100}
    if request.method == "DELETE":
        _leave(tid, me)
        return {"left": tid}
    if request.method == "PATCH":
        if "seen" in j:
            if isinstance(j["seen"], bool) or not isinstance(j["seen"], int):
                raise ValueError("seen is the number of a message")
            db().execute("UPDATE talk_people SET seen=? WHERE talk=? AND account=? AND seen<?", (n := min(j["seen"], _last(tid)), tid, me, n))
        if "name" in j:
            if t["pair"] is not None or t["keeper"] != me:
                raise ValueError("only who keeps the group can rename it")
            db().execute("UPDATE talks SET name=? WHERE id=?", (_name(j["name"]), tid))
        return {"unread": unread(me)}
    text = _text(j.get("text"))
    if e := G.disk_full():
        return e
    if db().execute("SELECT COUNT(*) FROM talk_messages WHERE account=? AND created>?", (me, time.time() - 60)).fetchone()[0] >= PER_MINUTE:
        return G._err(429, f"at most {PER_MINUTE} messages a minute", "rate_limit")
    if t["pair"] is not None:
        if (other := _other(t, me)) == GONE:
            raise ValueError("this person is no longer here")
        _person(other, me)
        if other not in people(tid):          # not there yet, or left: a new message brings the conversation back, from here on
            db().execute("INSERT INTO talk_people(talk, account, since, seen) VALUES(?,?,?,?)", (tid, other, _last(tid), _last(tid)))
    now = time.time()
    mid = db().execute("INSERT INTO talk_messages(talk, account, text, created) VALUES(?,?,?,?)", (tid, me, text, now)).lastrowid
    db().execute("UPDATE talks SET updated=? WHERE id=?", (now, tid))
    db().execute("UPDATE talk_people SET seen=? WHERE talk=? AND account=?", (mid, tid, me))
    return {"id": mid, "t": now}


@handler
async def message(request, me, j, tid):
    """PATCH {"text"} or DELETE a message of mine."""
    t, mid = _in(tid, me), request.path_params["mid"]
    m = db().execute("SELECT * FROM talk_messages WHERE id=? AND talk=? AND id>?", (mid, tid, t["since"])).fetchone()
    if m is None or m["text"] is None:
        raise Missing("no such message")
    if m["account"] != me:
        raise ValueError("you can only change what you wrote")
    db().execute("UPDATE talk_messages SET text=?, edited=? WHERE id=?", (None if request.method == "DELETE" else _text(j.get("text")), time.time(), mid))
    return {"id": mid}


@handler
async def person(request, me, j, tid):
    """PUT / DELETE: add or take out someone; only who keeps the group."""
    t = _in(tid, me)
    if t["pair"] is not None:
        raise ValueError("make a group to talk with more people")
    if t["keeper"] != me:
        raise ValueError("only who keeps the group can change its people")
    if request.method == "DELETE":
        who = request.path_params["account"]
        if who == me or who not in people(tid):
            raise ValueError("leave the group instead" if who == me else "not in this group")
        _leave(tid, who)
    else:
        who, ps = _person(request.path_params["account"], me), people(tid)
        if len(ps) >= MAX_PEOPLE:
            raise ValueError(f"at most {MAX_PEOPLE} people in a group")
        if who not in ps:
            db().execute("INSERT INTO talk_people(talk, account, since, seen) VALUES(?,?,?,?)", (tid, who, _last(tid), _last(tid)))
    return {"people": people(tid)}


@handler
async def block(request, me, j, tid):
    """PUT: this person can no longer write to me or add me. DELETE: take that back. The other one sees it only when trying."""
    who = request.path_params["account"]
    if request.method == "DELETE":
        db().execute("DELETE FROM talk_blocks WHERE account=? AND blocked=?", (me, who))
    else:
        if who == me or A.account(who) is None:
            raise ValueError("no such person")
        db().execute("INSERT OR IGNORE INTO talk_blocks(account, blocked) VALUES(?,?)", (me, who))
    return {"blocked": [r["blocked"] for r in db().execute("SELECT blocked FROM talk_blocks WHERE account=? ORDER BY blocked", (me,))]}


T_ = "/v1/talks/{tid}"
routes = [Route("/v1/talks", talks, methods=["GET", "POST"]), Route("/v1/talks/blocks/{account}", block, methods=["PUT", "DELETE"]), Route(T_, talk, methods=["GET", "POST", "PATCH", "DELETE"]),
          Route(T_ + "/messages/{mid:int}", message, methods=["PATCH", "DELETE"]), Route(T_ + "/people/{account}", person, methods=["PUT", "DELETE"])]
