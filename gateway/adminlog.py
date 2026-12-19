"""What admins changed, when and who. Written by the server itself, never with passwords, keys or secrets, and there is no call to
change or delete it; old entries go after admin_log_days. Changes made in a terminal on the server (scripts/) are not in it."""
import json, re, time

from starlette.routing import Route

import accounts as A

SECRET = re.compile(r"pass|secret|key|token$|headers|toml|code|authorization", re.I)
WORDS = [(r"PUT /admin/settings", "changed settings"), (r"PUT /admin/machine", "changed machine settings"), (r"POST /admin/accounts", "made an account"), (r"PATCH /admin/accounts/([^/]+)", "changed account {}"),
         (r"DELETE /admin/accounts/([^/]+)", "deleted account {}"), (r"POST /admin/accounts/([^/]+)/rotate", "made a new key for {}"), (r"POST /admin/invites", "made an invite"), (r"DELETE /admin/invites/(.+)", "withdrew invite {}"),
         (r"POST /admin/models", "added a model"), (r"PATCH /admin/models/([^/]+)", "changed model {}"), (r"DELETE /admin/models/([^/]+)", "deleted the file of model {}"), (r"POST /admin/models/([^/]+)/download", "downloaded model {}"),
         (r"DELETE /admin/models/([^/]+)/download", "stopped the download of model {}"), (r"POST /admin/manifest", "applied a setup file"), (r"POST /admin/database/backup", "made a backup"), (r"POST /admin/database/check", "checked the database"),
         (r"POST /admin/database/restart-database", "restarted the database"), (r"POST /admin/database/restart-server", "restarted the server"), (r"POST /admin/database/delete-old", "deleted an old database"), (r"POST /admin/configs", "saved the setup"), (r"DELETE /admin/configs/(.+)", "deleted saved setup {}"),
         (r"POST /admin/configs/(.+)/restore", "restored setup {}"), (r"POST /admin/calendar", "added to the calendar"), (r"PATCH /admin/calendar/(.+)", "changed the calendar"), (r"DELETE /admin/calendar/(.+)", "deleted from the calendar"), (r"PATCH /v1/bookings/(.+)", "decided on booking {}")]
SKIP = re.compile(r"/admin/scripts|/admin/load|/admin/cancel")


def init():
    A.db().execute("CREATE TABLE IF NOT EXISTS admin_log(id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL NOT NULL, account TEXT NOT NULL, what TEXT NOT NULL, details TEXT NOT NULL)")


def clean(x, k=""):
    if SECRET.search(k) and x not in (None, "", False, True) and not isinstance(x, (int, float)):
        return "***"
    if isinstance(x, dict):
        return {a: clean(b, a) for a, b in x.items()}
    if isinstance(x, list):
        return [clean(b) for b in x]
    return x[:200] + "…" if isinstance(x, str) and len(x) > 200 else x


def add(account, what, details=""):
    A.db().execute("INSERT INTO admin_log(t, account, what, details) VALUES(?,?,?,?)",
                   (time.time(), account, what[:200], (details if isinstance(details, str) else json.dumps(clean(details), ensure_ascii=False))[:2000]))


def diff(old, new):
    """Only what is different, as "name: old -> new"; of nested settings only the fields that changed."""
    out = []
    for k in new:
        a, b = old.get(k), new[k]
        if a == b:
            continue
        if SECRET.search(k) and not isinstance(b, (int, float)):
            out.append(f"{k}: changed")
        elif isinstance(a, dict) and isinstance(b, dict) and a:
            out += [f"{k}.{x}" for x in diff({x: a.get(x) for x in {*a, *b}}, {x: b.get(x) for x in {*a, *b}})]
        else:
            out.append(f"{k}: {json.dumps(clean(a), ensure_ascii=False)} -> {json.dumps(clean(b), ensure_ascii=False)}")
    return sorted(out)


def before(request):
    """Settings as they are before a change, to write down the difference."""
    import config as C
    return {"/admin/settings": A.settings, "/admin/machine": C.config}.get(request.url.path, lambda: None)() if request.method == "PUT" else None


def done(request, acc, j, old, status):
    if request.method == "GET" or status >= 400 or SKIP.match(request.url.path) or isinstance(j, dict) and (j.get("dry_run", "restore" in request.url.path or "manifest" in request.url.path) is True or j.get("auto") is True):
        return
    line = f"{request.method} {request.url.path}"
    what = next((w.format(*m.groups()) for rx, w in WORDS if (m := re.fullmatch(rx, line))), line)
    if old is not None:
        ch = diff(old, before(request))
        if not ch:
            return
        return add(acc["name"], what, "\n".join(ch))
    add(acc["name"], what, {k: v for k, v in (j or {}).items()} or "")


def prune():
    A.db().execute("DELETE FROM admin_log WHERE t<?", (time.time() - A.settings()["admin_log_days"] * 86400,))


async def _log(request, acc, j):
    """GET /admin/log ?limit=200&before=id&q=text: newest first."""
    q = request.query_params
    num = lambda k, d: int(q[k]) if q.get(k, "").isdigit() else d
    rows = A.db().execute("SELECT * FROM admin_log WHERE id<? AND (what LIKE ? OR details LIKE ? OR account LIKE ?) ORDER BY id DESC LIMIT ?",
                          (num("before", 2**62), *["%" + q.get("q", "") + "%"] * 3, min(num("limit", 200), 1000)))
    return {"log": [dict(r) for r in rows], "days": A.settings()["admin_log_days"]}


def routes():
    import admin
    return [Route("/admin/log", admin.handler(_log))]
