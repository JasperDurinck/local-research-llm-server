"""Backup and restore with the real scripts, in a temporary folder. .venv/bin/python tests/test_restore.py"""
import json, os, shutil, sqlite3, subprocess, time
from harness import *

src, root = Path(__file__).resolve().parent.parent, Path(tempfile.mkdtemp(prefix="llm-restore-"))
for d in ("gateway", "scripts"): shutil.copytree(src / d, root / d, ignore=shutil.ignore_patterns("__pycache__"))
for f in ("config.env", "models.toml"): shutil.copy(src / f, root / f)
(root / ".venv").symlink_to(src / ".venv"); (root / "data").mkdir()


def sh(*a): r = subprocess.run([str(root / "scripts" / a[0]), *a[1:]], capture_output=True, text=True); return r.returncode, r.stdout + r.stderr


A.DB = root / "data/accounts.db"; A._db = None; A.db_url = lambda: None; G.W.init(); G.Ag.init(); G.Web.init(); G.Media.init()
key = A.create("ann"); A.item_put("ann", "webchat", "c1", {"title": "first", "messages": []}); A.set_settings({"max_requests": 9}); (root / "data/config.json").write_text('{"config": {"THREADS": "2"}}'); (root / "tasks/ann").mkdir(parents=True); (root / "tasks/ann/t.json").write_text("{}")
c, o = sh("restore.sh"); ok(c == 0 and "20" not in o.split("restore.sh")[0], "no backups yet", o); c, o = sh("restore.sh", "--test"); ok(c == 1 and "no backup" in o, "nothing to test", o)
c, o = sh("backup.sh"); ok(c == 0, "a backup is made while the database is open", o); first = sorted(p.stem for p in (root / "data/backups").glob("*.db"))[0]
c, o = sh("restore.sh", "--test"); ok(c == 0 and f"{first} is good: 1 accounts, 1 chats" in o, "the newest one is tested", o)

A.create("bob"); A.item_delete("ann", "webchat", "c1"); A.set_settings({"max_requests": 1}); (root / "data/config.json").write_text('{"config": {"THREADS": "3"}}'); (root / "tasks/ann/t.json").write_text("changed"); A._db.close(); A._db = None
time.sleep(1.1); c, o = sh("restore.sh", first); ok(c == 0 and "restored" in o and "as it was before" in o, "put back", o)
ok(A.lookup(key)["name"] == "ann" and A.get("bob") is None and A.item_get("ann", "webchat", "c1")["title"] == "first" and A.settings()["max_requests"] == 9, "accounts, keys, chats and settings as they were"); ok("2" in (root / "data/config.json").read_text() and (root / "tasks/ann/t.json").read_text() == "{}", "machine settings and tasks too")
A._db.close(); A._db = None; now = o.split("as it was before: scripts/restore.sh ")[1].split()[0]; time.sleep(1.1); c, o = sh("restore.sh", now); ok(c == 0 and A.get("bob") is not None and A.settings()["max_requests"] == 1, "and it can be undone", o); A._db.close(); A._db = None

b = root / "data/backups"; before = (root / "data/accounts.db").read_bytes()
(b / "2020-01-01_000000.db").write_bytes(b"not a database at all" * 100); sqlite3.connect(b / "2020-01-02_000000.db").execute("CREATE TABLE x(a)").connection.close()
half = (b / f"{first}.db").read_bytes(); (b / "2020-01-03_000000.db").write_bytes(half[:len(half) // 2])
for n, why in (("2020-01-01_000000", "no database"), ("2020-01-02_000000", "another database"), ("2020-01-03_000000", "half a file"), ("nope", "no such backup"), ("../../accounts", "outside the folder")):
    c, o = sh("restore.sh", n); ok(c != 0 and (root / "data/accounts.db").read_bytes() == before, f"refused, nothing changed: {why}", c, o)
ok(not [p for p in (root / "data").iterdir() if p.name.startswith("tmp.")], "no leftovers"); ok(oct((root / "data/accounts.db").stat().st_mode)[-3:] == "600", "only readable for its owner")
shutil.rmtree(root)
done()
