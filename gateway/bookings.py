"""Bookings: keep slots of a model free for someone during a time. Off unless the admin switches it on.

While a booking runs, its slots are kept for its owner, the model is loaded a few minutes before and stays loaded, and other models that would need
the same cores wait. A booking nobody uses is released. Bookings divide this server only; on a cluster its scheduler still decides about the cores.
"""
import asyncio, secrets, time

from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import policy

LEAD_S = 180                      # load the model this long before the start


def db():
    return A.db()


def init():
    db().execute("""CREATE TABLE IF NOT EXISTS bookings(id TEXT PRIMARY KEY, account TEXT NOT NULL, model TEXT NOT NULL, slots INTEGER NOT NULL, start REAL NOT NULL,
        "end" REAL NOT NULL, reason TEXT, status TEXT NOT NULL, note TEXT, decided_by TEXT, created REAL NOT NULL, used REAL)""")


def rules():
    return A.settings()["bookings"]


def slots_of(model):
    return G._slots(model) * G._max_copies(model)


def _between(start, end, but=None):
    return [dict(r) for r in db().execute("SELECT * FROM bookings WHERE status='approved' AND start < ? AND \"end\" > ? AND id <> ? ORDER BY start", (end, start, but or ""))]


def fits(model, slots, start, end, but=None):
    """None if it fits beside the approved bookings, else the reason."""
    if slots > slots_of(model):
        return f"{model} has {slots_of(model)} slots"
    others = _between(start, end, but)
    for t in sorted({start, *(o["start"] for o in others if o["start"] > start)}):
        now = [o for o in others if o["start"] <= t < o["end"]]
        same = sum(o["slots"] for o in now if o["model"] == model)
        if same + slots > slots_of(model):
            return f"only {slots_of(model) - same} of {slots_of(model)} slots are free then"
        if len({o["model"] for o in now} | {model}) > len(G._core_groups()):
            return "another model is booked then, and this machine works on " + ("one model" if len(G._core_groups()) == 1 else f"{len(G._core_groups())} models") + " at a time"


def may(acc):
    return "auto" if G._admin(acc) else policy.of(acc)["bookings"]


_cache = (0.0, [])


def active(now=None):
    """Approved bookings running now; read at most once a second, because the queue asks for every request."""
    global _cache
    now = now or time.time()
    if not 0 <= now - _cache[0] < 1:
        _cache = (now, _between(now, now + 0.001) if rules()["enabled"] else [])
    return [b for b in _cache[1] if b["end"] > now]


def forget():
    global _cache
    _cache = (0.0, [])


def allow(w, running):
    """For the scheduler: how many slots of w's model are kept from this request; None = it must wait for a booking to end."""
    act = active()
    if not act or any(b["account"] == w["account"] for b in act if b["model"] == w["model"]):
        return 0
    if w["model"] != G.FAKE and w["model"] not in {b["model"] for b in act} and G._device(w["model"]) == "cpu" and len({b["model"] for b in act}) >= len(G._core_groups()):
        return None
    held = 0
    for b in act:
        if b["model"] == w["model"]:
            held += max(0, b["slots"] - sum(r["account"] == b["account"] and r["model"] == b["model"] for r in running))
    return held


def used(account, model):
    for b in active():
        if b["account"] == account and b["model"] == model:
            db().execute("UPDATE bookings SET used=? WHERE id=?", (time.time(), b["id"]))


def _show(b, acc):
    mine = b["account"] == acc["name"]
    if mine or G._admin(acc):
        return {**b, "mine": mine}
    r = rules()
    return {"start": b["start"], "end": b["end"], "model": b["model"], "slots": b["slots"], "mine": False, "status": "approved",
            **({"account": b["account"], "reason": b["reason"]} if r["show_names"] else {})}


def _get(bid):
    r = db().execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    return dict(r) if r else None


@Adm.handler(admin=False)
async def bookings(request, acc, j):
    """GET: what is taken from now on, and my own. POST {"model", "slots"?: 1, "start", "end" (epoch seconds), "reason"}: ask for one."""
    r, now = rules(), time.time()
    if request.method == "GET":
        if not r["enabled"]:
            return {"enabled": False}
        rows = [dict(x) for x in db().execute("SELECT * FROM bookings WHERE \"end\" > ? AND (status='approved' OR account=? OR ?=1) ORDER BY start",
                                              (now - 7 * 86400, acc["name"], G._admin(acc)))]
        return {"enabled": True, "may": may(acc), "rules": r, "bookings": [_show(b, acc) for b in rows if b["end"] > now or b["account"] == acc["name"] or G._admin(acc)],
                "models": {m: slots_of(m) for m in G._allowed(acc) if m != G.FAKE}}
    if not r["enabled"] or may(acc) == "no":
        return G._err(403, "this account cannot book", "forbidden")
    b = _clean(j, acc, r, now)
    if db().execute("SELECT COUNT(*) FROM bookings WHERE account=? AND status IN ('requested','approved') AND \"end\" > ?", (acc["name"], now)).fetchone()[0] >= r["max_open"] and not G._admin(acc):
        raise ValueError(f"at most {r['max_open']} open bookings per account")
    if why := fits(b["model"], b["slots"], b["start"], b["end"]):
        raise ValueError(why)
    auto = may(acc) == "auto" or 0 < b["end"] - b["start"] <= r["auto_hours"] * 3600
    bid = "b_" + secrets.token_hex(6)
    db().execute("INSERT INTO bookings(id, account, model, slots, start, \"end\", reason, status, decided_by, created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (bid, acc["name"], b["model"], b["slots"], b["start"], b["end"], b["reason"], "approved" if auto else "requested", "rule" if auto else None, now))
    forget()
    return _get(bid)


def _clean(j, acc, r, now):
    if set(j) - {"model", "slots", "start", "end", "reason"}:
        raise ValueError("a booking takes model, slots, start, end and reason")
    m, n, s, e = j.get("model"), j.get("slots", 1), j.get("start"), j.get("end")
    if m not in G._allowed(acc) or m == G.FAKE:
        raise ValueError(f"model must be one of {', '.join(x for x in G._allowed(acc) if x != G.FAKE)}")
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError("slots must be a whole number from 1")
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in (s, e)) or not s < e:
        raise ValueError("start and end are times in seconds since 1970, start before end")
    if s < now - 300 or e < now + 60:
        raise ValueError("the booking lies in the past")
    if e - s > r["max_hours"] * 3600 and not G._admin(acc):
        raise ValueError(f"at most {r['max_hours']} hours")
    if s > now + r["max_ahead_days"] * 86400:
        raise ValueError(f"at most {r['max_ahead_days']} days ahead")
    return {"model": m, "slots": n, "start": float(s), "end": float(e), "reason": str(j.get("reason") or "").strip()[:300]}


@Adm.handler(admin=False)
async def booking(request, acc, j):
    """DELETE: cancel my booking (admins: any). PATCH (admins) {"status": "approved" | "declined", "note"?}."""
    b = _get(request.path_params["id"])
    if b is None or b["account"] != acc["name"] and not G._admin(acc):
        return G._err(404, "no such booking", "not_found")
    if request.method == "DELETE":
        if b["status"] not in ("requested", "approved"):
            raise ValueError(f"it is already {b['status']}")
        new = "cancelled"
    else:
        if not G._admin(acc):
            return G._err(403, "admin only", "forbidden")
        new = j.get("status")
        if new not in ("approved", "declined"):
            raise ValueError("status must be approved or declined")
        if b["status"] not in ("requested", "approved", "declined") or b["end"] < time.time():
            raise ValueError("this booking is over")
        if new == "approved" and (why := fits(b["model"], b["slots"], b["start"], b["end"], b["id"])):
            raise ValueError(why)
    db().execute("UPDATE bookings SET status=?, note=?, decided_by=? WHERE id=?", (new, str(j.get("note") or b["note"] or "")[:300], acc["name"], b["id"]))
    forget()
    G.sched._grant()
    return _get(b["id"])


async def tick(now):
    """Load the model in time, keep it, release what nobody uses, and wake the queue when something ended."""
    r = rules()
    if not r["enabled"]:
        return
    before = {b["id"] for b in _cache[1]}
    for b in active(now):
        if not b["used"] and now - max(b["start"], b["created"]) > r["release_min"] * 60:
            db().execute("UPDATE bookings SET status='released', note='not used' WHERE id=?", (b["id"],))
            forget()
    for b in _between(now, now + LEAD_S):
        if G.keep_until.get(b["model"], 0) < b["end"]:
            G.keep_until[b["model"]] = b["end"]
        if not G._pid(b["model"]) and not G.life_lock.locked() and not G.R.pauser.paused and b["model"] not in _loading:
            _loading.add(b["model"])
            asyncio.create_task(_load(b["model"]))
    if before != {b["id"] for b in active(now)}:
        G.sched._grant()


_loading = set()


async def _load(model):
    try:
        await G.ensure_loaded(model)
    except Exception as e:
        G.life["last_error"] = f"booking: {model} could not be loaded: {e}"
        await asyncio.sleep(30)
    finally:
        _loading.discard(model)


def message(acc, model):
    """Why a request waits, if a booking is the reason."""
    for b in active():
        if b["account"] != acc["name"]:
            return {"until": b["end"], "model": b["model"]}


routes = [Route("/v1/bookings", bookings, methods=["GET", "POST"]), Route("/v1/bookings/{id}", booking, methods=["PATCH", "DELETE"])]
