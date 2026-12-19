"""The calendar: when the server is closed, how much of the processor or the graphics cards is there, bookings, and when background work may run.
Off at first (setting "calendar"). Admins write the entries; everyone can look.

  down      the server is closed: who is not an admin cannot use a model then, and background work waits. Answers that are being written go on
  compute   so much percent of the cpu, the gpu or both is available for this server; the rest is used for something else. An announcement only
  info      anything else that people should know

An entry can repeat: every day, on weekdays, or every week, at the same time on the clock of this machine. (Named agenda because Python itself has a
module calendar.)
"""
import json, secrets, time
from datetime import datetime, timedelta

from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G

KINDS, REPEAT, DEVICES = ("down", "compute", "info"), ("", "daily", "weekdays", "weekly"), ("cpu", "gpu", "all")
MAX_DAYS, MAX_ENTRIES = 62, 500
_cache = (0.0, [])


def db():
    return A.db()


def init():
    db().execute("""CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, start REAL NOT NULL, "end" REAL NOT NULL, repeat TEXT NOT NULL DEFAULT '', until REAL,
        share INTEGER, device TEXT, note TEXT, by TEXT, created REAL NOT NULL)""")
    forget()


def forget():
    global _cache
    _cache = (0.0, [])


def on():
    return A.settings()["calendar"]["enabled"]


def check_settings(c):
    old = A.settings()["calendar"]
    if not isinstance(c, dict) or set(c) - set(old):
        raise ValueError(f"calendar takes {', '.join(old)}")
    if "enabled" in c and not isinstance(c["enabled"], bool):
        raise ValueError("calendar: enabled must be true or false")
    if "notice_h" in c and (isinstance(c["notice_h"], bool) or not isinstance(c["notice_h"], int) or not 0 <= c["notice_h"] <= 720):
        raise ValueError("calendar: notice_h is 0 to 720 hours")
    return {**old, **c}


def _shift(t, days):
    """The same time on the clock, so many days later: also when summer time begins or ends in between."""
    d = datetime.fromtimestamp(t)
    return (d + timedelta(days=days)).timestamp()


def expand(e, a, b):
    """Every time this entry happens between a and b: [(start, end)]."""
    if not e["repeat"]:
        return [(e["start"], e["end"])] if e["start"] < b and e["end"] > a else []
    out, step, long = [], 7 if e["repeat"] == "weekly" else 1, e["end"] - e["start"]
    n = max(0, int((a - long - e["start"]) / 86400 / step) - 1)
    while True:
        s = _shift(e["start"], n * step)
        if s >= b or e["until"] and s > e["until"]:
            return out
        if s + long > a and not (e["repeat"] == "weekdays" and datetime.fromtimestamp(s).weekday() > 4):
            out.append((s, _shift(e["end"], n * step)))
        n += 1


def entries():
    """All entries that are not over; read again every few seconds, because every request asks."""
    global _cache
    now = time.time()
    if not 0 <= now - _cache[0] < 5:
        _cache = (now, [dict(r) for r in db().execute("SELECT * FROM events WHERE \"end\">? OR repeat<>''", (now - 86400,))] if on() else [])
    return _cache[1]


def now_is(kind, t=None):
    """The entry of this kind that holds now, with its end, or None."""
    t = t or time.time()
    for e in entries():
        if e["kind"] == kind:
            for s, x in expand(e, t, t + 0.001):
                return {**e, "start": s, "end": x}
    return None


def closed_for(name):
    """An error response if the server is closed for this account now."""
    e = now_is("down")
    if e is None or name and (acc := A.account(name)) and acc["role"] == "admin":
        return None
    d, today = datetime.fromtimestamp(e["end"]), datetime.now().date()
    return G._err(503, f"the server is closed until {d:%H:%M}{'' if d.date() == today else f' on {d:%d %B}'}: {e['title']}", "closed")


def notice():
    """What people should see on every page: closed or less computing power, now or soon."""
    h = A.settings()["calendar"]["notice_h"]
    if not on():
        return None
    t = time.time()
    l = [{"id": e["id"], "kind": e["kind"], "title": e["title"], "start": s, "end": x, "share": e["share"], "device": e["device"]} for e in entries() if e["kind"] != "info" for s, x in expand(e, t, t + max(h, 0.01) * 3600)]
    return min(l, key=lambda e: (e["kind"] != "down", e["start"]), default=None)


def _hours(spec, a, b):
    """Every day between these hours ("22-6"), as entries."""
    if not spec:
        return []
    x, y = (int(v) for v in spec.split("-"))
    d, out = datetime.fromtimestamp(a).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1), []
    while d.timestamp() < b:
        s, e = d + timedelta(hours=x), d + timedelta(hours=y if y > x else y + 24)
        if e.timestamp() > a and s.timestamp() < b:
            out.append((s.timestamp(), e.timestamp()))
        d += timedelta(days=1)
    return out


@Adm.handler(admin=False)
async def calendar(request, acc, j):
    """GET /v1/calendar?from=&to= (seconds since 1970, at most 62 days): everything in that time that this person may see."""
    if not on() and not A.settings()["bookings"]["enabled"]:
        return G._err(403, "the calendar is switched off", "forbidden")
    q = request.query_params
    try:
        a, b = float(q.get("from", time.time())), float(q.get("to", time.time() + 7 * 86400))
    except ValueError:
        raise ValueError("from and to are times in seconds since 1970") from None
    if not 0 < b - a <= MAX_DAYS * 86400 or not 0 < a < 10**11:
        raise ValueError(f"from lies before to, at most {MAX_DAYS} days")
    out, admin, cfg = [], G._admin(acc), G._config()
    if on():
        for e in (dict(r) for r in db().execute("SELECT * FROM events WHERE start<? AND (\"end\">? OR repeat<>'')", (b, a))):
            base = {"id": e["id"], "kind": e["kind"], "title": e["title"], "note": e["note"], "share": e["share"], "device": e["device"], "repeat": e["repeat"], **({"first": [e["start"], e["end"]], "until": e["until"], "by": e["by"]} if admin else {})}
            out += [{**base, "start": s, "end": x} for s, x in expand(e, a, b)]
        out += [{"kind": "work", "title": "Background work may run", "start": s, "end": x} for s, x in _hours(cfg.get("JOB_HOURS", ""), a, b)]
        if float(cfg.get("PAUSE_CPU") or 0) or cfg.get("PAUSE_FOR") or cfg.get("BACKGROUND") == "1":
            out += [{"kind": "others", "title": "Other programs go first", "start": s, "end": x} for s, x in _hours(cfg.get("POLITE_HOURS", ""), a, b)]
    if A.settings()["bookings"]["enabled"]:
        for r in db().execute("SELECT * FROM bookings WHERE start<? AND \"end\">? AND (status='approved' OR status='requested' AND (account=? OR ?=1)) ORDER BY start", (b, a, acc["name"], admin)).fetchall():
            x = G.B._show(dict(r), acc)
            out.append({**x, "kind": "booking", "title": f"{x['model']}, {x['slots']} {'slot' if x['slots'] == 1 else 'slots'}"})
    for r in db().execute("SELECT * FROM batches WHERE account=? AND started IS NOT NULL AND started<? AND (finished IS NULL OR finished>?)", (acc["name"], b, a)).fetchall():
        v = G.Tk._view(dict(r))
        out.append({"kind": "mine", "title": f"Your batch {v['tag'] or v['task']}: {v['done']} of {v['n']}", "start": v["started"], "end": v["finished"] or time.time() + (v["about_s_left"] or 600)})
    return {"entries": sorted(out, key=lambda e: (e["start"], -e["end"])), "edit": admin and on(), "enabled": on(), "bookings": A.settings()["bookings"]["enabled"], "zone": time.strftime("%Z")}


def _clean(j, old=None):
    if set(j) - {"kind", "title", "start", "end", "repeat", "until", "share", "device", "note"}:
        raise ValueError("an entry takes kind, title, start, end, repeat, until, share, device and note")
    e = {**(old or {"repeat": "", "until": None, "share": None, "device": None, "note": ""}), **j}
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and 0 < x < 10**11
    if e.get("kind") not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}")
    if not isinstance(e.get("title"), str) or not 1 <= len(e["title"].strip()) <= 100 or not e["title"].isprintable():
        raise ValueError("title is one line of 1 to 100 characters")
    if not num(e.get("start")) or not num(e.get("end")) or not 60 <= e["end"] - e["start"] <= 60 * 86400:
        raise ValueError("start and end are times in seconds since 1970; an entry takes a minute to 60 days")
    if e["repeat"] not in REPEAT:
        raise ValueError(f"repeat is empty or one of {', '.join(REPEAT[1:])}")
    if e["repeat"] and e["end"] - e["start"] > (7 if e["repeat"] == "weekly" else 1) * 86400:
        raise ValueError("an entry that repeats must be over before it starts again")
    if e["until"] is not None and (not num(e["until"]) or e["until"] < e["start"]):
        raise ValueError("until lies after the start")
    if e["kind"] == "compute":
        if isinstance(e["share"], bool) or not isinstance(e["share"], int) or not 0 <= e["share"] <= 100 or e["device"] not in DEVICES:
            raise ValueError("say how much is available: share 0 to 100 (percent) and device cpu, gpu or all")
    else:
        e["share"] = e["device"] = None
    if not isinstance(e["note"] or "", str) or len(e["note"] or "") > 1000:
        raise ValueError("note is text of at most 1000 characters")
    return {k: e[k] for k in ("kind", "title", "start", "end", "repeat", "until", "share", "device", "note")} | {"title": e["title"].strip(), "start": float(e["start"]), "end": float(e["end"])}


@Adm.handler
async def entry(request, acc, j):
    """POST /admin/calendar; PATCH and DELETE /admin/calendar/{id} (of an entry that repeats: all of them)."""
    eid = request.path_params.get("id")
    old = db().execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone() if eid else None
    if eid and old is None:
        return G._err(404, "no such entry", "not_found")
    if request.method == "DELETE":
        db().execute("DELETE FROM events WHERE id=?", (eid,))
        forget()
        return {"deleted": eid}
    if not eid and db().execute("SELECT COUNT(*) FROM events").fetchone()[0] >= MAX_ENTRIES:
        raise ValueError(f"at most {MAX_ENTRIES} entries; delete old ones")
    e = _clean(j, {k: old[k] for k in ("kind", "title", "start", "end", "repeat", "until", "share", "device", "note")} if old else None)
    if eid:
        db().execute("UPDATE events SET kind=?, title=?, start=?, \"end\"=?, repeat=?, until=?, share=?, device=?, note=? WHERE id=?", (*e.values(), eid))
    else:
        eid = "e_" + secrets.token_hex(6)
        db().execute("INSERT INTO events(id, kind, title, start, \"end\", repeat, until, share, device, note, by, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (eid, *e.values(), acc["name"], time.time()))
    forget()
    return {"id": eid, **e}


def prune():
    """What was over more than a year ago."""
    db().execute("DELETE FROM events WHERE repeat='' AND \"end\"<?", (time.time() - 366 * 86400,))


routes = [Route("/v1/calendar", calendar), Route("/admin/calendar", entry, methods=["POST"]), Route("/admin/calendar/{id}", entry, methods=["PATCH", "DELETE"])]
