"""The setup and doctor commands: suggestions, answers, a real installation in a temporary folder, and that nothing private is in the texts to copy. .venv/bin/python tests/test_setup.py"""
import json, os, shutil, socket, stat, subprocess, sys, tempfile, time, tomllib, urllib.request
from pathlib import Path

src = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(src / "gateway"), str(src / "scripts"), str(src / "tests")]
fails = []
def ok(c, m, *i):
    print(("PASS " if c else "FAIL ") + m, *(i if not c else ()), flush=True)
    if not c: fails.append(m)


root = Path(tempfile.mkdtemp(prefix="llm-setup-")) / "srv"; root.mkdir(); home = root.parent / "home"; home.mkdir()
for d in ("gateway", "scripts", "client", "web", "plugins", "docs", "templates"): shutil.copytree(src / d, root / d, ignore=shutil.ignore_patterns("__pycache__"))
for f in ("config.env", "models.toml", ".env.example", "requirements.txt", "ADMIN_API.md", "API_HANDOFF.md"): shutil.copy(src / f, root / f)
(root / ".venv").symlink_to(src / ".venv"); (root / "bin").mkdir(); (root / "bin/llama-server").write_text("#!/bin/sh\n"); (root / "bin/llama-server").chmod(0o755); (root / "models").mkdir()
with socket.socket() as s: s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]
env = {**{k: v for k, v in os.environ.items() if not k.startswith("LLM_")}, "HOME": str(home)}


def sh(*a, text=None, **e): r = subprocess.run([str(root / "scripts" / a[0]), *a[1:]], cwd=root, env={**env, **e}, input=text, capture_output=True, text=True, timeout=90); return r.returncode, r.stdout + r.stderr


c, o = sh("setup.sh", "--check"); ok(c == 0 and "Nothing was changed" in o and not (root / "data").exists() and not (root / ".env").exists(), "--check changes nothing", o); c, ex = sh("setup.sh", "--example"); a = tomllib.loads(ex); ok(c == 0 and set(a) == {"name", "only_models", "gpu", "model", "accounts", "chats", "rules", "show_data", "autostart", "database", "port"}, "the example is a file with all answers", ex)
for bad, why in (('x = 1', "unknown"), ('model = "nope"', "unknown model"), ('accounts = "all"', "choose one of"), ('port = 80', "1024"), ('rules = "maybe"', "rules"), ('name = "a\\nb"', "one line"), ('name = [', "error")):
    (root / "a.toml").write_text(bad); c, o = sh("setup.sh", "--answers", "a.toml"); ok(c != 0 and why in o and not (root / "data").exists(), f"refused, nothing changed: {bad!r}", o[-300:])
c, o = sh("setup.sh", "--ask-ai"); who = {os.environ.get("USER") or "-", socket.gethostname(), str(home), str(root)}; ok(c == 0 and "answers.toml" in o and "ram_gb" in o and not any(w in o for w in who if len(w) > 3), "the text for an assistant holds facts, no names or paths", [w for w in who if w in o])
c, o = sh("doctor.sh"); ok(c == 1 and "Server: not running" in o and ("scripts/gateway.sh start" in o or "used by another program" in o) and "Models on disk: none" in o, "doctor: what is missing, and what to do", o)

(root / "a.toml").write_text(f'name = "Lab \\"A\\""\nmodel = "none"\nautostart = false\naccounts = "invite"\nchats = "never"\nport = {PORT}\nonly_models = true\n')
try:
    c, o = sh("setup.sh", "--answers", "a.toml"); ok(c == 0 and "Done. What you do now" in o and f"127.0.0.1:{PORT}" in o, "a real installation", o[-1500:])
    get = lambda p, k=None, b=None: json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}{p}", headers={**({"Authorization": f"Bearer {k}"} if k else {}), "Content-Type": "application/json"}, data=json.dumps(b).encode() if b is not None else None), timeout=10))
    ok(get("/healthz")["gateway"] == "ok", "it runs, on its own port"); key = (home / ".config/local-llm/key").read_text().strip(); s = get("/admin/settings", key); ok(s["site_name"] == 'Lab "A"' and s["registration"] == "closed" and s["history"]["mode"] == "off" and s["terms"]["enabled"] and s["show_data"], "with the answers that were given", {k: s[k] for k in ("site_name", "registration", "history", "terms")})
    m = {x["key"]: x["value"] for x in get("/admin/machine", key)["settings"]}; ok(m["PAUSE_CPU"] == "0" and float(m["MEM_CAP_GB"]) >= 2, "and settings that fit the machine", m); ok(oct((root / ".env").stat().st_mode)[-3:] == "600" and oct((home / ".config/local-llm/key").stat().st_mode)[-3:] == "600" and oct((root / "data").stat().st_mode)[-3:] == "700", "secrets and data only for their owner"); ok(key not in o, "the master key is not printed")
    ok(len(list((root / "data/backups").glob("*.db"))) == 1, "a first backup"); r = get("/v1/register", None, {"name": "ann", "token": key, "password": "a long password"}); ok(r.get("key"), "the first admin can be made")
    c, o = sh("doctor.sh", "--ask-ai"); ok("You help someone" in o and "Server: running" in o and not any(w in o for w in who if len(w) > 3) and key not in o, "doctor for an assistant: no names, paths or keys", o)
    c, o = sh("setup.sh", "--check"); ok('site_name = Lab "A"' in o and "'mode': 'off'" in o and f":{PORT}" in o, "again: it starts from what there is", o); c, o = sh("setup.sh", "--check", text=None); b = json.dumps(get("/admin/settings", key)); (root / "b.toml").write_text('name = "Lab B"\nmodel = "none"\nautostart = false\n'); c, o = sh("setup.sh", "--answers", "b.toml"); s = get("/admin/settings", key); ok(c == 0 and s["site_name"] == "Lab B" and s["history"]["mode"] == "off" and s["registration"] == "closed", "and changes only what is answered differently", s["history"], o[-400:])
finally:
    sh("stop.sh", "all")
    shutil.rmtree(root.parent, ignore_errors=True)
# autostart: only the lines of this folder, with a stand-in for crontab
t = Path(tempfile.mkdtemp()); (t / "x/scripts").mkdir(parents=True); shutil.copy(src / "scripts/service.sh", t / "x/scripts"); tab = t / "tab"; tab.write_text("5 5 * * * mine\n@reboot /other/scripts/gateway.sh start # local-cpu-llm\n"); (t / "bin").mkdir(); (t / "bin/crontab").write_text(f'#!/bin/sh\n[ "$1" = -l ] && cat {tab} || cat > {tab}.n && [ "$1" = -l ] || mv {tab}.n {tab}\n'); (t / "bin/crontab").chmod(0o755); run = lambda *a: subprocess.run([str(t / "x/scripts/service.sh"), *a], env={**os.environ, "PATH": f"{t / 'bin'}:{os.environ['PATH']}"}, capture_output=True, text=True)
run("install"); run("install"); l = tab.read_text().splitlines(); ok(len(l) == 4 and "5 5 * * * mine" in l and any("/other/" in x for x in l), "start by itself: other lines stay, and nothing is there twice", l); run("remove"); l = tab.read_text().splitlines(); ok(len([x for x in l if x]) == 2 and any("/other/" in x for x in l), "taken out again, only its own", l); shutil.rmtree(t)
print(f"{len(fails)} FAILED" if fails else "ALL PASSED"); sys.exit(bool(fails))
