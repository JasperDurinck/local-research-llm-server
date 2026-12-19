"""The page Storage, for admins: how the database does, what takes the room, backups, restarting. Only numbers: never what people wrote, and a
backup cannot be fetched here, because it holds the chats of everyone. Putting one back is done in a terminal (scripts/restore.sh)."""
import asyncio, os, re, time

from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import config as C
import db as D

ROOT = C.ROOT
# what people see: (name, query that gives the number and the bytes)
PARTS = [
    ("Chats", "SELECT COUNT(*), COALESCE(SUM(LENGTH(data)), 0) FROM items WHERE kind='webchat'"),
    ("Chats of programs", "SELECT COUNT(DISTINCT chat), COALESCE(SUM(LENGTH(content)), 0) FROM messages"),
    ("Files added to chats", "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM attachments"),
    ("Files in projects", "SELECT COUNT(*), COALESCE(SUM(LENGTH(text)), 0) FROM files"),
    ("Earlier versions of those", "SELECT COUNT(*), COALESCE(SUM(LENGTH(text)), 0) FROM file_versions"),
    ("Agents", "SELECT COUNT(*), COALESCE(SUM(LENGTH(instructions)), 0) FROM agents"),
    ("What agents remember, and notes", "SELECT (SELECT COUNT(*) FROM agent_memory) + (SELECT COUNT(*) FROM agent_notes), (SELECT COALESCE(SUM(LENGTH(text)), 0) FROM agent_memory) + (SELECT COALESCE(SUM(LENGTH(text)), 0) FROM agent_notes)"),
    ("Messages between people", "SELECT COUNT(*), COALESCE(SUM(LENGTH(text)), 0) FROM talk_messages"),
    ("Background jobs and batches", "SELECT (SELECT COUNT(*) FROM jobs) + (SELECT COUNT(*) FROM batches), (SELECT COALESCE(SUM(LENGTH(request) + COALESCE(LENGTH(result), 0)), 0) FROM jobs) + (SELECT COALESCE(SUM(LENGTH(input) + COALESCE(LENGTH(result), 0)), 0) FROM batch_items)"),
    ("Request log", "SELECT COUNT(*), COALESCE(SUM(200 + COALESCE(LENGTH(request), 0) + COALESCE(LENGTH(response), 0)), 0) FROM requests"),
]
_counted = {"t": 0, "v": None}
busy = None                              # what is being done now; one thing at a time


def own_postgres():
    return (ROOT / "data/postgres").exists() and bool(A.db_url())


def _size():
    if A.db_url():
        return A.db()._one("SELECT pg_database_size(current_database())")
    return sum(os.path.getsize(p) for x in ("", "-wal") if os.path.exists(p := f"{A.DB}{x}"))


def backups():
    return [{"name": f.stem, "t": f.stat().st_mtime, "mb": round(f.stat().st_size / 1e6, 1)} for f in sorted((A.DB.parent / "backups").glob("*.db"), reverse=True)]


def left_over():
    """Databases from before a move: complete and readable, so better not forgotten."""
    return [{"name": f.name, "t": f.stat().st_mtime, "mb": round(f.stat().st_size / 1e6, 1)} for f in sorted(A.DB.parent.glob("accounts.db.*.old"))]


def count():
    if _counted["v"] is None or time.time() - _counted["t"] > 60:
        d = A.db()
        parts = [{"what": n, "n": (r := tuple(d.execute(q).fetchone()))[0], "mb": round(r[1] / 1e6, 2)} for n, q in PARTS]
        use = {}
        for q in ("SELECT account, COUNT(*), COALESCE(SUM(LENGTH(data)), 0) FROM items WHERE kind='webchat' GROUP BY account", "SELECT account, 0, COALESCE(SUM(size), 0) FROM attachments GROUP BY account"):
            for a, n, b in (tuple(r) for r in d.execute(q).fetchall()):
                u = use.setdefault(a, [0, 0])
                u[0] += n
                u[1] += b
        _counted.update(t=time.time(), v=(parts, sorted(({"account": a, "chats": n, "mb": round(b / 1e6, 2)} for a, (n, b) in use.items()), key=lambda x: -x["mb"])))
    return _counted["v"]


@Adm.handler
async def storage(request, acc, j):
    """GET /admin/database"""
    t = time.perf_counter()
    A.db().execute("SELECT COUNT(*) FROM settings").fetchone()
    ms = (time.perf_counter() - t) * 1000
    parts, people = count()
    s = A.settings()
    return {"kind": "PostgreSQL" if A.db_url() else "SQLite", "about": D.kind(A.db_url()), "own": own_postgres(), "mb": round(_size() / 1e6, 1), "ms": round(ms, 2), "parts": parts, "people": people, "backups": backups(), "old": left_over(),
            "files_folder": bool(G.Media.files_dir()), "keep": {"chats": s["history"]["days"], "messages": s["talks"]["keep_days"], "log": s["log_days"], "admin_log": s["admin_log_days"], "mode": s["history"]["mode"]}, "busy": busy, "running": len(G.inflight)}


async def _script(*a):
    rc, out = await G._run_path(ROOT / "scripts" / a[0], *a[1:])
    if rc:
        raise ValueError(f"that did not work: {out.strip()[-300:]}")
    return out.strip()


def _whole():
    """Is the database in order? In words."""
    d = A.db()
    if not A.db_url():
        r = d.execute("PRAGMA quick_check").fetchone()[0]
        if r != "ok":
            raise ValueError(f"the database is damaged: {r[:200]}. Put back a backup: scripts/restore.sh")
        return "The database is whole."
    off = [r[0] for r in d.execute("SELECT relname FROM pg_class r JOIN pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname=current_schema() AND relkind='r' AND NOT (relrowsecurity AND relforcerowsecurity)").fetchall() if r[0] in D.SEE]
    if off:
        raise ValueError(f"the rules per person are missing on {', '.join(off)}; restart the server")
    return "The database answers, and the rules per person are in place."


@Adm.handler
async def do(request, acc, j):
    """POST /admin/database/{what}: backup, check, restart-database, restart-server, delete-old {"name"}."""
    global busy
    what = request.path_params["what"]
    if busy:
        return G._err(409, f"wait a moment: {busy}", "busy")
    if what == "delete-old":
        f = next((x["name"] for x in left_over() if x["name"] == j.get("name")), None)
        if f is None:
            raise ValueError("no such old database")
        (A.DB.parent / f).unlink()
        return {"done": f"{f} is deleted."}
    if what == "restart-server":
        async def later():
            await asyncio.sleep(0.5)                      # first the answer to this request
            await asyncio.create_subprocess_exec(str(ROOT / "scripts/gateway.sh"), "restart", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        do.task = asyncio.create_task(later())
        return {"done": "The server restarts. This takes a few seconds."}
    words = {"backup": "a backup is being made", "check": "everything is being checked", "restart-database": "the database restarts"}
    if what not in words:
        return G._err(404, "no such action", "not_found")
    busy = words[what]
    try:
        if what == "backup":
            await _script("backup.sh")
            return {"done": "Backup made: " + (backups() or [{"name": "?"}])[0]["name"]}
        if what == "check":
            out = [_whole()]
            out.append("The newest backup is good: " + (await _script("restore.sh", "--test")).split("is good: ", 1)[-1] + "." if backups() else "There is no backup yet.")
            return {"done": " ".join(out)}
        if not own_postgres():
            raise ValueError("this database is not managed here" if A.db_url() else "SQLite is a file: there is nothing to restart")
        await _script("db.sh", "stop")
        await _script("db.sh", "start")
        A.db().execute("SELECT COUNT(*) FROM settings").fetchone()      # connects again
        return {"done": "The database was restarted, and answers."}
    finally:
        busy = None


routes = [Route("/admin/database", storage), Route("/admin/database/{what}", do, methods=["POST"])]
