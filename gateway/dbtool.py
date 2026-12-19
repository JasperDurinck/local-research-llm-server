"""See scripts/db.sh. Also used by backup.sh and restore.sh: a backup is always one SQLite file, whatever database is used."""
import glob, os, re, secrets, shutil, sqlite3, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import quote

import config as C
import db as D

ROOT, DATA = C.ROOT, C.ROOT / "data"
HOME, OWNER = DATA / "postgres", "llm_owner"
SQL = """-- Run this as a superuser of the PostgreSQL server (version 13 or newer), with a password of your own.
CREATE ROLE llm LOGIN PASSWORD 'CHANGE-ME' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE llm OWNER llm ENCODING 'UTF8' TEMPLATE template0;
REVOKE CONNECT ON DATABASE llm FROM PUBLIC;      -- nobody else gets in
-- and one line in pg_hba.conf for the machine of this server, so only it can connect, encrypted:
-- hostssl  llm  llm  <address of this server>/32  scram-sha-256
"""


def say(*a):
    print(*a, flush=True)


def set_env(key, value):
    f = C.ENV
    t = f.read_text() if f.exists() else ""
    line = f"{key}={value}"
    t = re.sub(rf"^{key}=.*$", lambda m: line, t, flags=re.M) if re.search(rf"^{key}=", t, re.M) else t.rstrip("\n") + ("\n" if t else "") + line + "\n"
    if value is None:
        t = re.sub(rf"^{key}=.*\n?", "", t, flags=re.M)
    with os.fdopen(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as h:
        h.write(t)
    f.chmod(0o600)


# ---------- a PostgreSQL of our own ----------
def binaries():
    """The folder with initdb and pg_ctl: PG_BIN in .env, the path, or where Linux distributions put them."""
    tries = [C.env().get("PG_BIN"), *(str(Path(p).parent) for p in [shutil.which("pg_ctl")] if p), *sorted(glob.glob("/usr/lib/postgresql/*/bin"), key=lambda p: -float(p.split("/")[4])), *glob.glob("/usr/pgsql-*/bin")]
    for d in tries:
        if d and all((Path(d) / x).exists() for x in ("initdb", "pg_ctl", "postgres")):
            return Path(d)
    sys.exit("PostgreSQL is not installed here. On Debian or Ubuntu: sudo apt install postgresql (its own server is not used, only the programs), on Red Hat: sudo dnf install postgresql-server.\n"
             "Without root: put the programs in a folder of yours and write PG_BIN=/that/folder/bin in .env. Or use one that runs already: scripts/db.sh use URL")


def socket_dir():
    """Where the only door of the database is. The path of a socket may not be long."""
    d = DATA / "pg"
    return d if len(str(d)) < 80 else Path.home() / ".local-llm-pg"


def pg(*a, quiet=True):
    r = subprocess.run([str(binaries() / "pg_ctl"), "-D", str(HOME), *a], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, "LC_ALL": "C"})
    if r.returncode and not quiet:
        sys.exit(f"{r.stdout.strip()[-600:]}\nSee logs/postgres.log")
    return r.returncode == 0


def start():
    if HOME.exists() and not pg("status"):
        (ROOT / "logs").mkdir(exist_ok=True)
        socket_dir().mkdir(mode=0o700, exist_ok=True)
        pg("-l", str(ROOT / "logs/postgres.log"), "-w", "-t", "60", "start", quiet=False)


def stop():
    if HOME.exists() and pg("status"):
        pg("-m", "fast", "-w", "stop", quiet=False)


def make():
    """Returns the address. The first user, who may do everything, is only used here; the server gets one without special rights."""
    import psycopg
    if HOME.exists():
        sys.exit(f"{HOME} is there already; scripts/db.sh start starts it")
    b, sock = binaries(), socket_dir()
    DATA.mkdir(mode=0o700, exist_ok=True)
    sock.mkdir(mode=0o700, exist_ok=True)
    sock.chmod(0o700)
    boss, mine = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    with tempfile.NamedTemporaryFile("w", dir=DATA) as f:
        f.write(boss + "\n"); f.flush()
        r = subprocess.run([str(b / "initdb"), "-D", str(HOME), "-U", OWNER, "--auth=scram-sha-256", f"--pwfile={f.name}", "--data-checksums", "-E", "UTF8", "--locale=C"], capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
    if r.returncode:
        shutil.rmtree(HOME, ignore_errors=True)
        sys.exit((r.stderr or r.stdout).strip()[-600:])
    with open(HOME / "postgresql.conf", "a") as f:
        f.write(f"\n# local-research-llm-server: no network at all, one door in a folder that only its owner can open, and no texts of people in its log\nlisten_addresses = ''\nunix_socket_directories = '{sock}'\nunix_socket_permissions = 0700\n"
                "password_encryption = 'scram-sha-256'\nlog_statement = 'none'\nlog_min_duration_statement = -1\nlog_min_error_statement = panic\nlog_parameter_max_length_on_error = 0\nlog_error_verbosity = terse\nmax_connections = 20\n")
    key = DATA / "postgres.owner"
    with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as h:
        h.write(boss + "\n")
    start()
    with psycopg.connect(host=str(sock), user=OWNER, password=boss, dbname="postgres", autocommit=True) as c:
        c.execute(f"CREATE ROLE llm LOGIN PASSWORD '{mine}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS")
        c.execute("CREATE DATABASE llm OWNER llm")
        c.execute("REVOKE CONNECT ON DATABASE llm FROM PUBLIC")
    return f"postgresql://llm:{mine}@/llm?host={quote(str(sock), safe='')}"


# ---------- copying ----------
def names(con):
    return sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'") if not r[0].startswith("sqlite_"))


def columns(con, t):
    return [r["name"] for r in con.execute(f"PRAGMA table_info({t})") if r["name"] != "rowid"]


def lite(path):
    c = sqlite3.connect(path, isolation_level=None)
    c.row_factory = sqlite3.Row
    return c


def order(con, t):
    """In the order in which rows were added, as far as the table knows it."""
    if isinstance(con, D.Postgres):
        cols = [r["name"] for r in con.execute(f"PRAGMA table_info({t})")]
        return " ORDER BY " + ("rowid" if "rowid" in cols else "id")
    return "" if "WITHOUT ROWID" in con.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0].upper() else " ORDER BY rowid"


def copy(a, b):
    """All rows from one database to another that has the same tables, empty. Returns {table: rows}. All or nothing."""
    done, there = {}, set(names(b))
    b.execute("BEGIN")
    try:
        for t in names(a):
            if t not in there:
                continue
            cols = [c for c in columns(a, t) if c in set(columns(b, t))]
            q = ", ".join(f'"{c}"' for c in cols)
            own = "id" in cols and isinstance(b, D.Postgres) and b._one(f"SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='{t}' AND column_name='id' AND is_identity='YES'")
            rows = a.execute(f"SELECT {q} FROM {t}{order(a, t)}").fetchall()
            for i in range(0, len(rows), 500):
                b.executemany(f"INSERT INTO {t}({q}) VALUES({', '.join('?' * len(cols))})", [tuple(r) for r in rows[i:i + 500]])
            if own and rows:
                b.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), (SELECT MAX(id) FROM {t}))")
            n = b.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            if n != len(rows):
                raise ValueError(f"{t}: {n} of {len(rows)} rows arrived")
            done[t] = n
        b.execute("COMMIT")
    except BaseException:
        b.execute("ROLLBACK")
        raise
    return done


def tables_in(url=None, path=None):
    """Open a database with all tables of this version in it."""
    import accounts as A
    import app as G
    if path:
        A.DB = Path(path)
    A.db_url, A._db = lambda: url, None
    G.tables()
    return A.db()


def running():
    return subprocess.run([str(ROOT / "scripts/gateway.sh"), "running"]).returncode == 0


def move(url):
    """To PostgreSQL (url) or back to SQLite (None)."""
    now, file = C.env().get("LLM_DB_URL") or None, DATA / "accounts.db"
    if url == now:
        sys.exit("this is the database that is used already")
    if url:
        test(url)
    was = running()
    subprocess.run([str(ROOT / "scripts/gateway.sh"), "stop"], check=True)
    try:
        if now or file.exists():
            subprocess.run([str(ROOT / "scripts/backup.sh")], check=True)
            src = D.Postgres(now) if now else lite(file)
        else:
            src = None
        if url:
            dst = tables_in(url)
            if dst._one("SELECT COUNT(*) FROM accounts") or dst._one("SELECT COUNT(*) FROM items"):
                sys.exit("that database is not empty; nothing was changed")
            dst.execute("DELETE FROM settings")
        else:
            part = DATA / "accounts.db.new"
            for x in ("", "-wal", "-shm"):
                Path(str(part) + x).unlink(missing_ok=True)
            dst = tables_in(path=part)
            dst.execute("DELETE FROM settings")
        n = copy(src, dst) if src else {}
        say(f"moved {sum(n.values())} rows in {sum(1 for v in n.values() if v)} tables; every table was counted")
        dst.close()
        old = None
        if not url and file.exists():
            old = DATA / f"accounts.db.{time.strftime('%Y%m%d%H%M%S')}.old"
            for x in ("-wal", "-shm"):
                Path(str(file) + x).unlink(missing_ok=True)
            file.rename(old)
        if not url:
            part.rename(file)
            file.chmod(0o600)
        set_env("LLM_DB_URL", url)
        if url and file.exists():                    # the old one stays, but not under a name that could be used by mistake
            lite(file).execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
            old = DATA / f"accounts.db.{time.strftime('%Y%m%d%H%M%S')}.old"
            file.rename(old)
        if old:
            say(f"the old database is still there: {old.relative_to(ROOT)}. It holds everything in readable form: delete it when all is well")
        elif now:
            say("the old PostgreSQL database was not touched: empty or delete it when all is well")
    finally:
        if was:
            subprocess.run([str(ROOT / "scripts/gateway.sh"), "start"])


def test(url):
    c = D.Postgres(url)
    v = c.con.info.server_version
    say(f"ok: PostgreSQL {v // 10000}, a user without special rights" + (", encrypted connection" if c.con.pgconn.ssl_in_use else ", on this machine"))
    c.close()


def status():
    url = C.env().get("LLM_DB_URL")
    say(D.kind(url))
    if HOME.exists():
        say(f"its own PostgreSQL in data/postgres: {'runs' if pg('status') else 'stopped'}, no network")
    if url:
        try:
            test(url)
            c = D.Postgres(url)
            bare = [t for t in names(c) if t not in D.SEE and t not in D.OPEN]
            off = c.con.execute("SELECT relname FROM pg_class r JOIN pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname=$1 AND relkind='r' AND NOT (relrowsecurity AND relforcerowsecurity)", (D.Postgres.SCHEMA,)).fetchall()
            off = [t for (t,) in off if t in D.SEE]
            say("ok: each person only gets their own and shared rows" if not off and not bare else f"NOT GUARDED: {', '.join(off + bare)}; restart the server")
        except (D.Down, ValueError) as e:
            sys.exit(str(e))


def backup(path):
    """Everything into one new SQLite file. It only gets its name when it is complete, so half a backup never looks like one."""
    url, whole = C.env().get("LLM_DB_URL"), Path(path)
    path = whole.with_name(whole.name + ".part")
    path.unlink(missing_ok=True)
    try:
        _backup(url, path)
        path.rename(whole)
    finally:
        for x in ("", "-wal", "-shm", "-journal"):
            Path(str(path) + x).unlink(missing_ok=True)


def _backup(url, path):
    if not url:
        a, b = sqlite3.connect(DATA / "accounts.db"), sqlite3.connect(path)
        a.backup(b)
    else:
        a = D.Postgres(url)
        a.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")      # one moment, also while people work
        b = tables_in(path=path)
        b.execute("DELETE FROM settings")
        copy(a, b)
        b.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        b.execute("PRAGMA journal_mode=DELETE").fetchall()
    assert b.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    b.close()


def restore(path):
    """Put a backup into the PostgreSQL that is used: empties it first, all or nothing."""
    url = C.env()["LLM_DB_URL"]
    new = Path(tempfile.mkdtemp(dir=DATA))
    try:
        shutil.copy(path, new / "b.db")
        src = tables_in(path=new / "b.db")             # brings an older backup up to this version
        dst = tables_in(url)
        dst.execute("BEGIN")
        for t in names(dst):
            dst.execute(f"DELETE FROM {t}")
        real, dst.execute = dst.execute, lambda q, a=(): None if q in ("BEGIN",) else real(q, a)      # one transaction around both
        copy(src, dst)
    finally:
        shutil.rmtree(new, ignore_errors=True)


if __name__ == "__main__":
    a = sys.argv[1:] or ["status"]
    try:
        if a == ["status"]: status()
        elif a == ["create"]: move(make())
        elif a == ["sql"]: print(SQL, end="")
        elif a == ["back"]: move(None)
        elif a == ["start"]: start()
        elif a == ["stop"]: stop()
        elif a[0] == "test" and len(a) == 2: test(a[1])
        elif a[0] == "use" and len(a) == 2: move(a[1])
        elif a[0] == "_backup" and len(a) == 2: backup(a[1])
        elif a[0] == "_restore" and len(a) == 2: restore(a[1])
        else: sys.exit((ROOT / "scripts/db.sh").read_text().split("set -euo")[0].replace("#!/usr/bin/env bash\n", "").replace("\n# ", "\n").lstrip("# "))
    except (D.Down, ValueError) as e:
        sys.exit(f"error: {e}")
    except ModuleNotFoundError as e:
        sys.exit(f"{e.name} is missing: scripts/install.sh installs it")
