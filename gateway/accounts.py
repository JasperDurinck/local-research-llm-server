"""Accounts, per-account chats and admin settings, in one SQLite file (data/accounts.db).

Keys are stored only as sha256 hashes; a new key is shown once (register / rotate). The master key in
~/.config/local-llm/key is the built-in admin account "admin". Other accounts register with the registration
token in ~/.config/local-llm/register_token (same directory and permissions as the master key).
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "accounts.db"
REG_TOKEN_FILE = Path.home() / ".config/local-llm/register_token"
NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,39}$")
DEFAULT_SETTINGS = {"allowed_models": ["lfm2.5-8b-a1b"], "registration_open": True, "max_keep_alive_min": 60,
                    "tool_hosts": [],           # "host:port" that accounts' own HTTP tools may call
                    "max_requests": 4, "max_queued_jobs": 200}      # per non-admin account

_db = None


def db():
    global _db
    if _db is None:
        DB.parent.mkdir(exist_ok=True)
        _db = sqlite3.connect(DB, isolation_level=None, check_same_thread=False)   # autocommit; one event loop thread
        _db.row_factory = sqlite3.Row
        _db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS accounts(name TEXT PRIMARY KEY, role TEXT NOT NULL, key_hash TEXT UNIQUE NOT NULL,
                note TEXT, created REAL NOT NULL, disabled INTEGER NOT NULL DEFAULT 0, last_used REAL);
            CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY, account TEXT NOT NULL, title TEXT, model TEXT,
                system TEXT, settings TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, updated REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS chats_account ON chats(account, updated);
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT NOT NULL, role TEXT NOT NULL,
                content TEXT NOT NULL, reasoning TEXT, meta TEXT, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat, id);
            CREATE TABLE IF NOT EXISTS items(account TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL,
                updated REAL NOT NULL, PRIMARY KEY(account, kind, name));
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, account TEXT NOT NULL, tag TEXT, status TEXT NOT NULL,
                request TEXT NOT NULL, result TEXT, error TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                created REAL NOT NULL, started REAL, finished REAL);
            CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created);
            CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
        """)
        os.chmod(DB.parent, 0o700)                  # also covers the -wal / -shm files
    return _db


def _hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def registration_token():
    """The token agents need to register; created on first use (mode 600)."""
    if not REG_TOKEN_FILE.exists():
        REG_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(REG_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(24) + "\n")
    return REG_TOKEN_FILE.read_text().strip()


# ---------- settings ----------
def settings():
    out = dict(DEFAULT_SETTINGS)
    for r in db().execute("SELECT k, v FROM settings"):
        out[r["k"]] = json.loads(r["v"])
    return out


def set_settings(changes):
    for k, v in changes.items():
        db().execute("INSERT INTO settings(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))
    return settings()


# ---------- accounts ----------
def lookup(key):
    """Account dict for an API key, or None. Disabled accounts are refused."""
    if not key:
        return None
    r = db().execute("SELECT name, role, disabled FROM accounts WHERE key_hash=?", (_hash(key),)).fetchone()
    if r is None or r["disabled"]:
        return None
    return {"name": r["name"], "role": r["role"]}


def account(name):
    """Like lookup(), by name: for work that runs after the request (jobs)."""
    if name == "admin":
        return {"name": "admin", "role": "admin"}
    d = get(name)
    return {"name": name, "role": d["role"]} if d and not d["disabled"] else None


def touch(name):
    db().execute("UPDATE accounts SET last_used=? WHERE name=?", (time.time(), name))


def create(name, role="user", note=None):
    """Returns the new key (shown once). Raises ValueError for a bad or taken name."""
    if not NAME.match(name or "") or name == "admin":
        raise ValueError("account names: 2-40 characters, a-z 0-9 _ . - (starting with a letter or digit), not 'admin'")
    if role not in ("user", "admin"):
        raise ValueError('role must be "user" or "admin"')
    key = "llm_" + secrets.token_urlsafe(32)
    try:
        db().execute("INSERT INTO accounts(name, role, key_hash, note, created) VALUES(?, ?, ?, ?, ?)",
                     (name, role, _hash(key), note, time.time()))
    except sqlite3.IntegrityError:
        raise ValueError(f"account {name!r} already exists") from None
    return key


def rotate(name):
    key = "llm_" + secrets.token_urlsafe(32)
    n = db().execute("UPDATE accounts SET key_hash=? WHERE name=?", (_hash(key), name)).rowcount
    return key if n else None


def update(name, **fields):
    allowed = {k: v for k, v in fields.items() if k in ("role", "disabled", "note")}
    if "role" in allowed and allowed["role"] not in ("user", "admin"):
        raise ValueError('role must be "user" or "admin"')
    for k, v in allowed.items():
        db().execute(f"UPDATE accounts SET {k}=? WHERE name=?", (int(v) if k == "disabled" else v, name))
    return get(name)


def get(name):
    r = db().execute("SELECT name, role, note, created, disabled, last_used FROM accounts WHERE name=?", (name,)).fetchone()
    return dict(r) if r else None


def list_accounts():
    rows = db().execute("""SELECT a.name, a.role, a.note, a.created, a.disabled, a.last_used,
                                  (SELECT COUNT(*) FROM chats c WHERE c.account=a.name) AS chats
                           FROM accounts a ORDER BY a.created""")
    return [dict(r) for r in rows]


def delete(name):
    """Removes the account and its chats. Its task files are removed by the caller."""
    d = db()
    d.execute("DELETE FROM messages WHERE chat IN (SELECT id FROM chats WHERE account=?)", (name,))
    for t in ("chats", "items", "jobs"):
        d.execute(f"DELETE FROM {t} WHERE account=?", (name,))
    return d.execute("DELETE FROM accounts WHERE name=?", (name,)).rowcount > 0


# ---------- chats ----------
CHAT_SETTINGS = {"think", "max_tokens", "temperature", "keep_alive", "use_tools"}


def chat_create(account, title=None, model=None, system=None, settings_=None):
    cid = "c_" + secrets.token_hex(8)
    now = time.time()
    db().execute("INSERT INTO chats(id, account, title, model, system, settings, created, updated) VALUES(?,?,?,?,?,?,?,?)",
                 (cid, account, title, model, system, json.dumps(settings_ or {}), now, now))
    return chat_get(account, cid)


def _chat_row(r):
    d = dict(r)
    d["settings"] = json.loads(d["settings"] or "{}")
    return d


def chat_get(account, cid, with_messages=False):
    r = db().execute("SELECT * FROM chats WHERE id=? AND account=?", (cid, account)).fetchone()
    if r is None:
        return None
    d = _chat_row(r)
    if with_messages:
        d["messages"] = messages(cid)
    return d


def chat_list(account):
    rows = db().execute("""SELECT c.id, c.title, c.model, c.created, c.updated,
                                  (SELECT COUNT(*) FROM messages m WHERE m.chat=c.id) AS n_messages
                           FROM chats c WHERE c.account=? ORDER BY c.updated DESC""", (account,))
    return [dict(r) for r in rows]


def chat_update(account, cid, **fields):
    if chat_get(account, cid) is None:
        return None
    for k in ("title", "model", "system"):
        if k in fields:
            db().execute(f"UPDATE chats SET {k}=? WHERE id=?", (fields[k], cid))
    if "settings" in fields:
        db().execute("UPDATE chats SET settings=? WHERE id=?", (json.dumps(fields["settings"]), cid))
    db().execute("UPDATE chats SET updated=? WHERE id=?", (time.time(), cid))
    return chat_get(account, cid)


def chat_delete(account, cid):
    if chat_get(account, cid) is None:
        return False
    db().execute("DELETE FROM messages WHERE chat=?", (cid,))
    db().execute("DELETE FROM chats WHERE id=?", (cid,))
    return True


def messages(cid):
    rows = db().execute("SELECT id, role, content, reasoning, meta, created FROM messages WHERE chat=? ORDER BY id", (cid,))
    out = []
    for r in rows:
        d = dict(r)
        d["meta"] = json.loads(d["meta"]) if d["meta"] else None
        out.append(d)
    return out


def add_message(cid, role, content, reasoning=None, meta=None):
    now = time.time()
    mid = db().execute("INSERT INTO messages(chat, role, content, reasoning, meta, created) VALUES(?,?,?,?,?,?)",
                       (cid, role, content, reasoning, json.dumps(meta) if meta else None, now)).lastrowid
    db().execute("UPDATE chats SET updated=? WHERE id=?", (now, cid))
    return mid


def update_message(mid, content, reasoning, meta):
    db().execute("UPDATE messages SET content=?, reasoning=?, meta=? WHERE id=?",
                 (content, reasoning, json.dumps(meta) if meta else None, mid))


def delete_message(mid):
    db().execute("DELETE FROM messages WHERE id=?", (mid,))


# ---------- items: an account's own tools and profiles (JSON by name) ----------
def items(account, kind):
    rows = db().execute("SELECT name, data FROM items WHERE account=? AND kind=? ORDER BY name", (account, kind))
    return {r["name"]: json.loads(r["data"]) for r in rows}


def item_put(account, kind, name, data):
    db().execute("INSERT INTO items(account, kind, name, data, updated) VALUES(?,?,?,?,?) ON CONFLICT(account, kind, name) "
                 "DO UPDATE SET data=excluded.data, updated=excluded.updated", (account, kind, name, json.dumps(data), time.time()))


def item_delete(account, kind, name):
    return db().execute("DELETE FROM items WHERE account=? AND kind=? AND name=?", (account, kind, name)).rowcount > 0


# ---------- background jobs ----------
def _job_row(r):
    d = dict(r)
    for k in ("request", "result"):
        if k in d:
            d[k] = json.loads(d[k]) if d[k] else None
    return d


def job_create(account, request, tag=None):
    jid = "j_" + secrets.token_hex(8)
    db().execute("INSERT INTO jobs(id, account, tag, status, request, created) VALUES(?,?,?,'queued',?,?)",
                 (jid, account, tag, json.dumps(request), time.time()))
    return jid


def job_next():
    r = db().execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created, rowid LIMIT 1").fetchone()
    return _job_row(r) if r else None


def job_start(jid):
    return db().execute("UPDATE jobs SET status='running', started=?, attempts=attempts+1 WHERE id=? AND status='queued'",
                        (time.time(), jid)).rowcount > 0


def job_finish(jid, status, result=None, error=None):
    db().execute("UPDATE jobs SET status=?, result=?, error=?, finished=? WHERE id=?",
                 (status, json.dumps(result) if result else None, error, time.time(), jid))


def job_get(account, jid):
    r = db().execute("SELECT * FROM jobs WHERE id=? AND account=?", (jid, account)).fetchone()
    return _job_row(r) if r else None


def job_list(account, status=None, limit=200):
    rows = db().execute("SELECT id, tag, status, error, created, started, finished FROM jobs WHERE account=? AND (? IS NULL OR status=?) "
                        "ORDER BY created DESC, rowid DESC LIMIT ?", (account, status, status, limit))
    return [dict(r) for r in rows]


def jobs_open(account):
    return db().execute("SELECT COUNT(*) FROM jobs WHERE account=? AND status IN ('queued', 'running')", (account,)).fetchone()[0]


def job_delete(jid):
    db().execute("DELETE FROM jobs WHERE id=?", (jid,))


def jobs_recover():
    """After a restart: run interrupted jobs again, but give up on one that was interrupted three times."""
    db().execute("UPDATE jobs SET status='failed', error='interrupted three times', finished=? WHERE status='running' AND attempts>=3", (time.time(),))
    db().execute("UPDATE jobs SET status='queued', started=NULL WHERE status='running'")


def jobs_prune(days=7):
    db().execute("DELETE FROM jobs WHERE finished IS NOT NULL AND finished < ?", (time.time() - days * 86400,))
