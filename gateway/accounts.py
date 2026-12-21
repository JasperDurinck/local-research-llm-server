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
from urllib.parse import urlsplit

import config as C
import db as D
import guard as Gd

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "accounts.db"
REG_TOKEN_FILE = Path.home() / ".config/local-llm/register_token"
NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,39}$")
DEFAULT_SETTINGS = {"site_name": "", "site_text": "",      # what the page calls itself, e.g. the name of the group; empty = local-research-llm-server
                    "allowed_models": ["lfm2.5-8b-a1b"], "registration": "approve",        # new accounts: "closed", "approve" (an admin must allow each one) or "open"
                    "auto_approve_domains": [], # with "approve": let in at once who signs on (SSO) with a confirmed address of these domains
                    "tiers": {"member": {}}, "default_tier": "member", "agents": {"depth": 1, "calls": 4, "tokens": 20000}, "checks": [],
                    "bookings": {"enabled": False, "auto_hours": 0, "max_hours": 24, "max_ahead_days": 60, "max_open": 5, "release_min": 15, "show_names": False},
                    "max_keep_alive_min": 60,
                    "tool_hosts": [],           # "host:port" that accounts' own HTTP tools may call
                    "max_requests": 4, "max_queued_jobs": 200, "tokens_per_day": 0,      # per non-admin account; 0 = no limit
                    "show_load": True,          # may accounts that are not admins see how busy the machine is? Numbers only, never names
                    # the chat page: instruction at the start of every chat (not for the API), and whether tools start on ("auto") or off ("")
                    "chat_prompt": "You are a helpful and careful assistant. Answer the question that was asked, in the language it was asked in. "
                                   "Keep simple answers short; explain more when that helps. If you are not sure or do not know, say so, and never make up facts, numbers or references.",
                    "chat_tools": "auto",
                    "show_data": False, "data_text": "", "data_short": "",      # page "Your data": show it to everyone? The admin's own text, and one line above a new chat
                    "log_days": 90, "log_content": False,      # request log: keep this long; also store prompts and answers?
                    # files and speech (media.py): four switches, the models for speech ("" = the first that can), and limits
                    "media": {"documents": False, "images": False, "transcribe": False, "speak": False, "transcribe_model": "", "speak_model": "", "voice": "",
                              "reader_model": "", "reader_prompt": "",      # reads pictures and scans for models that cannot see ("" = off); what it is asked ("" = the usual)
                              "max_mb": 20, "max_pages": 200},
                    "agent_can": {"memory": True, "notes": True, "share": True, "keys": True},      # what agents may do at all (agents.py)
                    # page Command line for people who are not admins (cli.py): off at first; which areas; may the text for an assistant hold
                    # what they have (agents, tools, projects)? source: public address of the code, for assistants that can read web pages
                    "cli": {"enabled": False, "context": True, "areas": ["look", "agents", "memory", "tools", "projects", "tasks", "account"], "source": ""},
                    "talks": {"enabled": False, "groups": True, "keep_days": 0},      # messages between people (talks.py): off at first
                    # the first time (welcome.py): rules to agree to, off at first; "" = the standard text. And is the tour offered?
                    "terms": {"enabled": False, "programs": False, "title": "", "text": "", "version": 1}, "tour": True,
                    "history": {"mode": "choice", "days": 0},      # are chats kept, and for how long (history.py)
                    "data_show": ["place", "safety", "kept", "leaves"],      # what the page "Your data" tells people, once it is shown
                    "calendar": {"enabled": False, "notice_h": 24},      # agenda.py: closed, computing power, bookings; tell people so many hours ahead
                    "tool_approval": "first", "tool_max_s": 60,      # ask before the model uses a tool (approve.py); longest time limit of a tool
                    "admin_log_days": 730,      # what admins changed (adminlog.py)
                    "guard": {}, "guard_admins": False,      # filters for every account (guard.py); also for admins?
                    "sso": {"enabled": False, "label": "", "issuer": "", "client_id": "", "client_secret": "", "public_url": "",
                            "allowed_domains": [], "create_accounts": True}}

_db = None


def db_url():
    return C.env().get("LLM_DB_URL") or None


def db():
    global _db
    if _db is None:
        DB.parent.mkdir(exist_ok=True)
        if db_url():
            _db = D.Postgres(db_url())
        else:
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
            CREATE TABLE IF NOT EXISTS keys(hash TEXT PRIMARY KEY, id TEXT UNIQUE NOT NULL, account TEXT NOT NULL, label TEXT,
                created REAL NOT NULL, last_used REAL);
            CREATE TABLE IF NOT EXISTS invites(hash TEXT PRIMARY KEY, id TEXT UNIQUE NOT NULL, tier TEXT NOT NULL, note TEXT, uses_left INTEGER NOT NULL,
                by TEXT, created REAL NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, account TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL NOT NULL, day TEXT NOT NULL, account TEXT,
                model TEXT, path TEXT, stream INTEGER, status INTEGER, prompt_tokens INTEGER, cached_tokens INTEGER, output_tokens INTEGER,
                compute_s REAL, queue_s REAL, ttft_s REAL, total_s REAL, prefill_tps REAL, decode_tps REAL, error TEXT,
                request TEXT, response TEXT);
            CREATE INDEX IF NOT EXISTS requests_account ON requests(account, t);
            CREATE INDEX IF NOT EXISTS requests_t ON requests(t);
            CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
        """)
        os.chmod(DB.parent, 0o700)                  # also covers the -wal / -shm files
        have = {r["name"] for r in _db.execute("PRAGMA table_info(accounts)")}
        for col in ("pw_hash TEXT", "email TEXT", "sso_sub TEXT", "limits TEXT", "tier TEXT", "pending INTEGER NOT NULL DEFAULT 0", "self_limit INTEGER"):
            if col.split()[0] not in have:
                _db.execute(f"ALTER TABLE accounts ADD COLUMN {col}")
        if "store" not in {r["name"] for r in _db.execute("PRAGMA table_info(jobs)")}:
            _db.execute("ALTER TABLE jobs ADD COLUMN store INTEGER NOT NULL DEFAULT 1")
        if "agent" not in {r["name"] for r in _db.execute("PRAGMA table_info(keys)")}:
            _db.execute("ALTER TABLE keys ADD COLUMN agent TEXT")
        _db.execute("CREATE UNIQUE INDEX IF NOT EXISTS accounts_sso ON accounts(sso_sub)")
        if "pw_hash" not in have:                   # keys used to be one per account, in accounts.key_hash
            for r in _db.execute("SELECT name, key_hash, created FROM accounts").fetchall():
                _db.execute("INSERT OR IGNORE INTO keys(hash, id, account, label, created) VALUES(?,?,?,?,?)",
                            (r["key_hash"], secrets.token_hex(4), r["name"], "first key", r["created"]))
    return _db


def _hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def registration_token():
    """The token agents need to register; created on first use (mode 600)."""
    if C.env().get("LLM_REGISTER_TOKEN"):
        return C.env()["LLM_REGISTER_TOKEN"]
    if not REG_TOKEN_FILE.exists():
        REG_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(REG_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(24) + "\n")
    return REG_TOKEN_FILE.read_text().strip()


# ---------- settings ----------
_seen = (0, None)                                # the settings as read last, for a moment: with PostgreSQL every question is a trip


def settings():
    global _seen
    if isinstance(_db, D.Postgres) and time.monotonic() - _seen[0] < 2:
        return json.loads(_seen[1])
    s = _settings()
    if isinstance(_db, D.Postgres):
        _seen = (time.monotonic(), json.dumps(s))
    return s


def _settings():
    out = dict(DEFAULT_SETTINGS)
    for r in db().execute("SELECT k, v FROM settings"):
        out[r["k"]] = json.loads(r["v"])
    if "registration_open" in out:                  # its form in earlier versions
        out.setdefault("registration", "approve")
        if not out.pop("registration_open"):
            out["registration"] = "closed"
    return out


def set_settings(changes):
    global _seen
    _seen = (0, None)
    for k, v in changes.items():
        db().execute("INSERT INTO settings(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))
    return settings()


def check_sso(new, old):
    """Validate the admin's SSO settings; an omitted or masked secret keeps the stored one."""
    fields = {"enabled": bool, "label": str, "issuer": str, "client_id": str, "client_secret": str, "public_url": str,
              "allowed_domains": list, "create_accounts": bool}
    if not isinstance(new, dict) or set(new) - set(fields) or not all(isinstance(v, fields[k]) for k, v in new.items()):
        raise ValueError(f"sso takes {', '.join(fields)}")
    s = {**old, **{k: v for k, v in new.items() if not (k == "client_secret" and v in ("", "***"))}}
    s["issuer"], s["public_url"] = s.get("issuer", "").rstrip("/"), s.get("public_url", "").rstrip("/")
    s["allowed_domains"] = [str(d).lower().lstrip("@").strip() for d in s.get("allowed_domains", []) if str(d).strip()]
    if s.get("enabled"):
        for k in ("issuer", "public_url"):
            u = urlsplit(s[k])
            if not (u.scheme == "https" or u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1")) or not u.hostname:
                raise ValueError(f"{k} must be an https address")
        if not s.get("client_id"):
            raise ValueError("client_id is required")
    return s


def public_settings():
    s = settings()
    sec = s["sso"].get("client_secret", "")
    return {**s, "sso": {**s["sso"], "client_secret": sec if sec.startswith("env:") else "***" if sec else ""}}


def check_settings(j, models):
    """Validate access settings; raises ValueError. models: the known names."""
    if isinstance(j, dict) and "registration_open" in j:       # manifests of earlier versions
        j = dict(j)
        if not j.pop("registration_open"):
            j["registration"] = "closed"
    if not isinstance(j, dict) or set(j) - set(DEFAULT_SETTINGS):
        raise ValueError(f"settings: {', '.join(DEFAULT_SETTINGS)}")
    j = dict(j)
    if "allowed_models" in j and not (isinstance(j["allowed_models"], list) and all(m in models for m in j["allowed_models"])):
        raise ValueError(f"allowed_models must be a list of: {', '.join(models)}")
    if "tool_hosts" in j:
        if not isinstance(j["tool_hosts"], list) or not all(isinstance(h, str) and re.fullmatch(r"[A-Za-z0-9.-]+:\d{1,5}", h) for h in j["tool_hosts"]):
            raise ValueError('tool_hosts must be a list of "host:port", for example 127.0.0.1:9000')
        j["tool_hosts"] = [h.lower() for h in j["tool_hosts"]]
    for k, lo, hi in (("max_requests", 1, 10000), ("max_queued_jobs", 1, 100000), ("tokens_per_day", 0, 10**12), ("log_days", 1, 3650), ("admin_log_days", 30, 36500), ("tool_max_s", 5, 3600), ("max_keep_alive_min", 0, 100000)):
        if k in j and (isinstance(j[k], bool) or not isinstance(j[k], int) or not lo <= j[k] <= hi):
            raise ValueError(f"{k} must be a whole number from {lo} to {hi}")
    for k, n in (("data_text", 10000), ("chat_prompt", 4000)):
        if k in j:
            t = j[k]
            if not isinstance(t, str) or len(t) > n or any(not ch.isprintable() and ch not in "\n\t" for ch in t.replace("\r\n", "\n")):
                raise ValueError(f"{k} must be text of at most {n} characters")
            j[k] = t.replace("\r\n", "\n").strip()
    if "chat_tools" in j and j["chat_tools"] not in ("", "auto"):
        raise ValueError('chat_tools must be "auto" or ""')
    for k, n in (("site_name", 60), ("site_text", 200), ("data_short", 160)):
        if k in j:
            if not isinstance(j[k], str) or len(j[k].strip()) > n or not j[k].isprintable():
                raise ValueError(f"{k} must be one line of at most {n} characters")
            j[k] = j[k].strip()
    if "guard" in j:
        Gd.check(j["guard"])
    if "tool_approval" in j and j["tool_approval"] not in ("first", "changes", "off"):
        raise ValueError("tool_approval must be first, changes or off")
    if "agent_can" in j:
        now = settings()["agent_can"]
        if not isinstance(j["agent_can"], dict) or set(j["agent_can"]) - set(now) or not all(isinstance(v, bool) for v in j["agent_can"].values()):
            raise ValueError(f"agent_can takes {', '.join(now)}: true or false")
        j["agent_can"] = {**now, **j["agent_can"]}
    if "history" in j:
        import history
        j["history"] = history.check_settings(j["history"])
    if "data_show" in j and not (isinstance(j["data_show"], list) and all(x in DEFAULT_SETTINGS["data_show"] for x in j["data_show"])):
        raise ValueError(f"data_show is a list of: {', '.join(DEFAULT_SETTINGS['data_show'])}")
    if "calendar" in j:
        import agenda
        j["calendar"] = agenda.check_settings(j["calendar"])
        agenda.forget()
    if "terms" in j:
        import welcome
        j["terms"] = welcome.check_settings(j["terms"])
    if "talks" in j:
        import talks
        j["talks"] = talks.check_settings(j["talks"])
    if "cli" in j:
        import cli
        j["cli"] = cli.check_settings(j["cli"])
    if "media" in j:
        import media
        j["media"] = media.check_settings(j["media"])
    if "registration" in j and j["registration"] not in ("closed", "approve", "open"):
        raise ValueError("registration must be closed, approve or open")
    if "auto_approve_domains" in j:
        if not isinstance(j["auto_approve_domains"], list) or not all(isinstance(d, str) and re.fullmatch(r"@?[A-Za-z0-9.-]+\.[A-Za-z]{2,}", d.strip()) for d in j["auto_approve_domains"]):
            raise ValueError("auto_approve_domains must be a list of domains such as example.org")
        j["auto_approve_domains"] = [d.strip().lower().lstrip("@") for d in j["auto_approve_domains"]]
    if "bookings" in j:
        j["bookings"] = {**settings()["bookings"], **check_booking_rules(j["bookings"])}
    if {"tiers", "default_tier", "agents", "checks"} & set(j):
        import policy, checks                     # they need this module
        tiers = policy.check_tiers(j.get("tiers", settings()["tiers"]), models)
        if j.get("default_tier", settings()["default_tier"]) not in tiers:
            raise ValueError("default_tier must be one of the tiers")
        policy.check_rules({"agents": j.get("agents", {})}, None)
        if "agents" in j:
            j["agents"] = {**settings()["agents"], **j["agents"]}
        checks.check_config(j.get("checks", []))
        lost = {r["tier"] for r in db().execute("SELECT DISTINCT tier FROM accounts WHERE tier IS NOT NULL")} - set(tiers)
        if lost:
            raise ValueError(f"accounts still use the tier(s) {', '.join(sorted(lost))}")
    for k in ("log_content", "guard_admins", "show_load", "show_data", "tour"):
        if k in j and not isinstance(j[k], bool):
            raise ValueError(f"{k} must be true or false")
    if "sso" in j:
        j["sso"] = check_sso(j["sso"], settings()["sso"])
    return j


BOOKING_RULES = {"enabled": bool, "auto_hours": (0, 720), "max_hours": (1, 720), "max_ahead_days": (1, 730), "max_open": (1, 1000), "release_min": (1, 1440), "show_names": bool}


def check_booking_rules(b):
    if not isinstance(b, dict) or set(b) - set(BOOKING_RULES):
        raise ValueError(f"bookings takes {', '.join(BOOKING_RULES)}")
    for k, v in b.items():
        r = BOOKING_RULES[k]
        if r is bool and not isinstance(v, bool) or r is not bool and (isinstance(v, bool) or not isinstance(v, int) or not r[0] <= v <= r[1]):
            raise ValueError(f"bookings: {k} must be " + ("true or false" if r is bool else f"a whole number from {r[0]} to {r[1]}"))
    return b


def check_limits(lim):
    lim = lim or {}
    import policy
    return policy.check_rules(lim, None)


# ---------- accounts ----------
def _acc(name):
    r = db().execute("SELECT name, role, disabled, pending, limits, tier, self_limit FROM accounts WHERE name=?", (name,)).fetchone()
    return None if r is None or r["disabled"] or r["pending"] else {"name": r["name"], "role": r["role"], "limits": json.loads(r["limits"] or "{}"),
                                                                    "tier": r["tier"], "self_limit": r["self_limit"]}


def is_pending(name):
    r = db().execute("SELECT pending FROM accounts WHERE name=?", (name,)).fetchone()
    return bool(r and r["pending"])


# invites: a code that lets someone in at once, in a given tier
def invite_create(tier, uses, days, note, by):
    code = "inv_" + secrets.token_urlsafe(18)
    db().execute("INSERT INTO invites(hash, id, tier, note, uses_left, by, created, expires) VALUES(?,?,?,?,?,?,?,?)",
                 (_hash(code), secrets.token_hex(4), tier, note, uses, by, time.time(), time.time() + days * 86400))
    return code


def invite_list():
    db().execute("DELETE FROM invites WHERE expires < ? OR uses_left < 1", (time.time(),))
    return [dict(r) for r in db().execute("SELECT id, tier, note, uses_left, by, created, expires FROM invites ORDER BY created DESC")]


def invite_delete(iid):
    return db().execute("DELETE FROM invites WHERE id=?", (iid,)).rowcount > 0


def invite_tier(code):
    """The tier of a valid invite, or None."""
    r = db().execute("SELECT tier FROM invites WHERE hash=? AND uses_left > 0 AND expires > ?", (_hash(code), time.time())).fetchone()
    return r["tier"] if r else None


def invite_use(code):
    db().execute("UPDATE invites SET uses_left=uses_left-1 WHERE hash=?", (_hash(code),))


def account(name):
    """{"name", "role", "limits"} of an active account, or None. "admin" is the holder of the master key."""
    return {"name": "admin", "role": "admin", "limits": {}} if name == "admin" else _acc(name)


def lookup(key):
    """The account of an API key, or None. Disabled accounts are refused."""
    r = db().execute("SELECT account, agent FROM keys WHERE hash=?", (_hash(key),)).fetchone() if key else None
    acc = (account if r["agent"] else _acc)(r["account"]) if r else None      # account(): also the built-in admin, who has no row
    return {**acc, "role": "user", "only_agent": r["agent"]} if acc and r["agent"] else acc      # a key of one agent: never an admin, see app._authorized


def touch(name, key=None):
    db().execute("UPDATE accounts SET last_used=? WHERE name=?", (time.time(), name))
    if key:
        db().execute("UPDATE keys SET last_used=? WHERE hash=?", (time.time(), _hash(key)))


def key_create(name, label="key", agent=None):
    """agent: the key can only talk to this agent (agents.py)."""
    key = ("llma_" if agent else "llm_") + secrets.token_urlsafe(32)
    db().execute("INSERT INTO keys(hash, id, account, label, created, agent) VALUES(?,?,?,?,?,?)", (_hash(key), secrets.token_hex(4), name, label, time.time(), agent))
    return key


def agent_keys(aid):
    return [dict(r) for r in db().execute("SELECT id, account, label, created, last_used FROM keys WHERE agent=? ORDER BY created", (aid,))]


def key_list(name):
    return [dict(r) for r in db().execute("SELECT id, label, created, last_used FROM keys WHERE account=? AND agent IS NULL ORDER BY created", (name,))]


def key_delete(name, kid):
    return db().execute("DELETE FROM keys WHERE account=? AND id=?", (name, kid)).rowcount > 0


# passwords: scrypt with a random salt
def _scrypt(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def _pw_check(pw):
    if not isinstance(pw, str) or not 10 <= len(pw) <= 200:
        raise ValueError("a password needs 10 to 200 characters")
    return pw


def password_set(name, pw):
    salt = secrets.token_bytes(16)
    db().execute("UPDATE accounts SET pw_hash=? WHERE name=?", (salt.hex() + ":" + _scrypt(_pw_check(pw), salt), name))


def has_password(name):
    r = db().execute("SELECT pw_hash FROM accounts WHERE name=?", (name,)).fetchone()
    return bool(r and r["pw_hash"])


def password_row(name):
    return db().execute("SELECT pw_hash, disabled FROM accounts WHERE name=?", (name,)).fetchone()


def password_match(r, pw):
    """Takes equally long for unknown names, so names cannot be guessed from the timing."""
    salt, _, want = ((r["pw_hash"] if r else None) or "00" * 16 + ":").partition(":")
    good = secrets.compare_digest(_scrypt(pw[:200], bytes.fromhex(salt)), want or "-")
    return good and not r["disabled"]


# browser sessions
def session_create(name, days):
    tok, now = secrets.token_urlsafe(32), time.time()
    db().execute("DELETE FROM sessions WHERE expires < ?", (now,))
    db().execute("INSERT INTO sessions(hash, account, created, expires) VALUES(?,?,?,?)", (_hash(tok), name, now, now + days * 86400))
    return tok


def session_lookup(tok):
    r = db().execute("SELECT account FROM sessions WHERE hash=? AND expires > ?", (_hash(tok), time.time())).fetchone()
    return account(r["account"]) if r else None


def session_delete(tok):
    db().execute("DELETE FROM sessions WHERE hash=?", (_hash(tok),))


def sessions_delete(name):
    db().execute("DELETE FROM sessions WHERE account=?", (name,))


def by_sso(sub):
    r = db().execute("SELECT name FROM accounts WHERE sso_sub=?", (sub,)).fetchone()
    return r["name"] if r else None


def has_admin():
    return db().execute("SELECT 1 FROM accounts WHERE role='admin' AND disabled=0").fetchone() is not None


def create(name, role="user", note=None, password=None, email=None, sso_sub=None, with_key=True, tier=None, pending=False):
    """Returns the first API key (shown once). Raises ValueError for a bad or taken name."""
    if not NAME.match(name or "") or name == "admin":
        raise ValueError("account names: 2-40 characters, a-z 0-9 _ . - (starting with a letter or digit), not 'admin'")
    if role not in ("user", "admin"):
        raise ValueError('role must be "user" or "admin"')
    if password:
        _pw_check(password)
    try:
        db().execute("INSERT INTO accounts(name, role, key_hash, note, email, sso_sub, created, tier, pending) VALUES(?,?,?,?,?,?,?,?,?)",
                     (name, role, secrets.token_hex(32), str(note)[:200] if note else None, str(email)[:200] if email else None, sso_sub, time.time(), tier, int(pending)))
    except sqlite3.IntegrityError:
        raise ValueError(f"account {name!r} already exists") from None
    if password:
        password_set(name, password)
    return key_create(name, "first key") if with_key else None


def rotate(name):
    """One new key instead of all existing ones; also ends the browser sessions."""
    if get(name) is None:
        return None
    db().execute("DELETE FROM keys WHERE account=?", (name,))
    sessions_delete(name)
    return key_create(name, "new key")


def update(name, **fields):
    bad = set(fields) - {"role", "disabled", "note", "limits", "password", "tier", "pending", "self_limit"}
    if bad:
        raise ValueError(f"cannot change {sorted(bad)}")
    if "role" in fields and fields["role"] not in ("user", "admin"):
        raise ValueError('role must be "user" or "admin"')
    if "limits" in fields:
        fields["limits"] = json.dumps(check_limits(fields["limits"]))
    if fields.get("tier") is not None and "tier" in fields and fields["tier"] not in settings()["tiers"]:
        raise ValueError(f"tier must be one of {', '.join(settings()['tiers'])}")
    if "self_limit" in fields and fields["self_limit"] is not None and (isinstance(fields["self_limit"], bool) or not isinstance(fields["self_limit"], int) or not 0 <= fields["self_limit"] <= 10**12):
        raise ValueError("the limit must be a whole number; 0 = none")
    if "password" in fields:
        password_set(name, fields.pop("password"))
        sessions_delete(name)
    for k, v in fields.items():
        db().execute(f"UPDATE accounts SET {k}=? WHERE name=?", (int(bool(v)) if k in ("disabled", "pending") else v, name))
    return get(name)


def get(name):
    r = db().execute("SELECT name, role, note, email, created, disabled, pending, tier, self_limit, last_used, limits FROM accounts WHERE name=?", (name,)).fetchone()
    return {**dict(r), "limits": json.loads(r["limits"] or "{}")} if r else None


def list_accounts():
    rows = db().execute("""SELECT a.name, a.role, a.note, a.email, a.created, a.disabled, a.pending, a.tier, a.last_used, a.limits, a.sso_sub IS NOT NULL AS sso,
                                  (SELECT COUNT(*) FROM chats c WHERE c.account=a.name) AS chats
                           FROM accounts a ORDER BY a.created""")
    return [{**dict(r), "limits": json.loads(r["limits"] or "{}")} for r in rows]


def delete(name):
    """Removes the account and its chats. Its task files are removed by the caller."""
    d = db()
    d.execute("DELETE FROM messages WHERE chat IN (SELECT id FROM chats WHERE account=?)", (name,))
    for t in ("chats", "items", "jobs", "keys", "sessions"):
        d.execute(f"DELETE FROM {t} WHERE account=?", (name,))
    # the usage numbers stay, but not under a name that someone else can take
    d.execute("UPDATE requests SET request=NULL, response=NULL, account=? WHERE account=?", (f"{name} (deleted {time.strftime('%F %H:%M:%S')})", name))
    return d.execute("DELETE FROM accounts WHERE name=?", (name,)).rowcount > 0


# ---------- chats ----------
CHAT_SETTINGS = {"think", "max_tokens", "temperature", "keep_alive", "use_tools", "guard", "auto_compact"}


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


def item_get(account, kind, name):
    r = db().execute("SELECT data FROM items WHERE account=? AND kind=? AND name=?", (account, kind, name)).fetchone()
    return json.loads(r["data"]) if r else None


def item_put(account, kind, name, data):
    db().execute("INSERT INTO items(account, kind, name, data, updated) VALUES(?,?,?,?,?) ON CONFLICT(account, kind, name) "
                 "DO UPDATE SET data=excluded.data, updated=excluded.updated", (account, kind, name, json.dumps(data), time.time()))


def item_count(account, kind):
    return db().execute("SELECT COUNT(*) FROM items WHERE account=? AND kind=?", (account, kind)).fetchone()[0]


def item_delete(account, kind, name):
    return db().execute("DELETE FROM items WHERE account=? AND kind=? AND name=?", (account, kind, name)).rowcount > 0


# ---------- background jobs ----------
def _job_row(r):
    d = dict(r)
    for k in ("request", "result"):
        if k in d:
            d[k] = json.loads(d[k]) if d[k] else None
    return d


def job_create(account, request, tag=None, store=True):
    jid = "j_" + secrets.token_hex(8)
    db().execute("INSERT INTO jobs(id, account, tag, status, request, created, store) VALUES(?,?,?,'queued',?,?,?)",
                 (jid, account, tag, json.dumps(request), time.time(), int(store)))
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
    db().execute("UPDATE jobs SET request='{}' WHERE id=? AND store=0", (jid,))      # "store": false: the question goes when the answer is there


def job_get(account, jid):
    r = db().execute("SELECT * FROM jobs WHERE id=? AND account=?", (jid, account)).fetchone()
    return _job_row(r) if r else None


def job_list(account, status=None, limit=200):
    rows = db().execute("SELECT id, tag, status, error, created, started, finished FROM jobs WHERE account=? AND (CAST(? AS TEXT) IS NULL OR status=?) "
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
    db().execute("DELETE FROM jobs WHERE finished IS NOT NULL AND (finished < ? OR store=0 AND finished < ?)", (time.time() - days * 86400, time.time() - 86400))


# ---------- request log and usage ----------
LOG = ("t", "day", "account", "model", "path", "stream", "status", "prompt_tokens", "cached_tokens", "output_tokens", "compute_s", "queue_s",
       "ttft_s", "total_s", "prefill_tps", "decode_tps", "error", "request", "response")


def today():
    return time.strftime("%Y-%m-%d")


def log_request(rec):
    db().execute(f"INSERT INTO requests({', '.join(LOG)}) VALUES({', '.join('?' * len(LOG))})", [rec.get(k) for k in LOG])


def log_prune():
    db().execute("DELETE FROM requests WHERE t < ?", (time.time() - settings()["log_days"] * 86400,))


def log_list(account=None, limit=100, before=None, errors=False, model=None, find=None):
    """Newest first, without prompt or answer text. find: part of the account, model, call or error."""
    q, a = "SELECT id, " + ", ".join(k for k in LOG if k not in ("request", "response")) + ", request IS NOT NULL AS has_text FROM requests WHERE 1=1", []
    for cond, v in (("account=?", account), ("id<?", before), ("model=?", model)):
        if v is not None:
            q += " AND " + cond; a.append(v)
    if errors:
        q += " AND status<>200"
    for w in (find or "").split()[:6]:
        q += " AND instr(lower(coalesce(account,'') || ' ' || coalesce(model,'') || ' ' || coalesce(path,'') || ' ' || coalesce(error,'')), ?)"
        a.append(w.lower())
    return [dict(r) for r in db().execute(q + " ORDER BY id DESC LIMIT ?", (*a, min(int(limit), 1000)))]


def log_get(account, rid):
    """One entry with its text: only for the account that made the request."""
    r = db().execute("SELECT * FROM requests WHERE id=? AND account=?", (rid, account)).fetchone()
    return dict(r) if r else None


def usage(by, days=30, account=None):
    """Totals per day, account, model or path."""
    if by not in ("day", "account", "model", "path"):
        raise ValueError("by must be day, account, model or path")
    q = f"""SELECT {by} AS key, COUNT(*) AS requests, SUM(CASE WHEN status<>200 THEN 1 ELSE 0 END) AS errors, SUM(prompt_tokens) AS prompt_tokens,
            SUM(cached_tokens) AS cached_tokens, SUM(output_tokens) AS output_tokens, SUM(compute_s) AS compute_s FROM requests WHERE t > ?"""
    a = [time.time() - days * 86400]
    if account is not None:
        q += " AND account=?"; a.append(account)
    return [{**dict(r), **{k: r[k] or 0 for k in ("errors", "prompt_tokens", "cached_tokens", "output_tokens", "compute_s")}}
            for r in db().execute(q + f" GROUP BY {by} ORDER BY " + ("key" if by == "day" else "requests DESC"), a)]


def tokens_today(account):
    """Tokens the model really processed today: new prompt tokens plus output."""
    return db().execute("SELECT COALESCE(SUM(COALESCE(prompt_tokens,0)+COALESCE(output_tokens,0)),0) FROM requests WHERE account=? AND day=? AND t > ?",
                        (account, today(), time.time() - 90000)).fetchone()[0]


def import_old_log(path):
    """Once: requests logged to a file before the database had them."""
    if not path.exists() or db().execute("SELECT 1 FROM requests LIMIT 1").fetchone():
        return
    for line in path.read_text().splitlines():
        try:
            r = json.loads(line)
            log_request({**r, "t": r["t_start"], "day": time.strftime("%Y-%m-%d", time.localtime(r["t_start"])), "output_tokens": r.get("completion_tokens"),
                         "stream": int(bool(r.get("stream")))})
        except (ValueError, KeyError):
            continue
