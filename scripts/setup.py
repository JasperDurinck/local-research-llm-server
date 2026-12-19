"""See setup.sh. Standard library only: nothing is installed yet when this runs."""
import os, re, shutil, socket, subprocess, sys, tempfile, tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "gateway"), str(ROOT / "scripts")]
import config as C
import doctor

SAY = lambda *a: print(*a, flush=True)


def suggest(m):
    """Answers that fit this machine."""
    cat = C.models()
    room = m["ram_gb"] * .6
    model = next((n for n in ("ling-3.0-tiny", "qwen3.5-4b", "qwen3.5-2b", "qwen3.5-0.8b") if n in cat and cat[n]["size_gb"] + 3 < room and cat[n]["size_gb"] + 8 < m["disk_gb"]), "")
    s, cfg = doctor.settings(), C.config()
    if s is not None and (ROOT / "data/config.json").exists():          # there is an installation already: suggest what it has now
        on = C.models().get(cfg.get("MODEL")) and cfg["MODEL"]
        return {"name": s.get("site_name", ""), "only_models": cfg.get("PAUSE_CPU") == "0" and cfg.get("LEAVE_FREE_GB") == "0", "gpu": cfg.get("DEVICE") == "gpu", "model": on or model, "accounts": {"closed": "invite", "open": "open"}.get(s["registration"], "approve"),
                "chats": {"on": "always", "off": "never"}.get(s["history"]["mode"], "choice"), "rules": bool(s.get("terms", {}).get("enabled")), "show_data": bool(s.get("show_data")), "autostart": True, "database": "own" if C.env().get("LLM_DB_URL") else "file", "port": int(cfg.get("GATEWAY_PORT", 8080))}
    return {"name": "", "only_models": False, "gpu": bool(m["gpu"] and m["cuda"]), "model": model, "accounts": "approve", "chats": "choice", "rules": True, "show_data": True, "autostart": True, "database": "file", "port": free_port()}


def free_port(start=8080):
    mine = doctor.health(C.config())
    for p in [int(C.config().get("GATEWAY_PORT", 8080)), *range(start, start + 50)]:
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if mine and p == int(C.config().get("GATEWAY_PORT", 8080)):
                return p
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start


YES = lambda v: v if isinstance(v, bool) else {"y": True, "yes": True, "true": True, "n": False, "no": False, "false": False}[str(v).strip().lower()]


def one_of(*xs):
    def check(v):
        if v not in xs:
            raise ValueError(f"choose one of: {', '.join(xs)}")
        return v
    return check


def _model(v):
    v = str(v).strip()
    if v in ("", "none"):
        return ""
    if v not in C.models():
        raise ValueError(f"unknown model; known: {', '.join(C.models())}")
    return v


def _name(v):
    if len(v) > 60 or not v.isprintable():
        raise ValueError("at most 60 characters on one line")
    return v.strip()


def _port(v):
    if not 1024 <= int(v) <= 65000:
        raise ValueError("1024 to 65000")
    return int(v)


# key: (question, what it means, check)
ASK = {
    "name": ("Name people see, for example your group", "Empty: local-research-llm-server.", _name),
    "only_models": ("Is this machine only for the models?", "No: they use half of the cores and give way to other programs.", YES),
    "gpu": ("Use the graphics cards?", "Only if the CUDA toolkit is installed. Not tested on real cards yet.", YES),
    "model": ("Model to download and use", "More can be added on the page Models. none = later.", _model),
    "accounts": ("Who can make an account: approve, invite or open", "approve: you let each person in. invite: only with a code from you. open: anyone with the registration token.", one_of("approve", "invite", "open")),
    "chats": ("Are chats kept: choice, always or never", "choice: people can also start a temporary chat that is never stored. never: nothing is stored.", one_of("choice", "always", "never")),
    "rules": ("Let people agree to a few rules first?", "A standard text: research only, use your own judgement. You can change it.", YES),
    "show_data": ("Show people where their data is and how it is protected?", "Facts that the server checks itself, also what is not so good.", YES),
    "autostart": ("Start by itself when the machine starts, and make a backup every night?", "Uses your own crontab; no root.", YES),
    "database": ("Database: file or own", "file: one file, nothing to install. own: a closed-off PostgreSQL in which each person only gets their own data; needs its programs (sudo apt install postgresql).", one_of("file", "own")),
    "port": ("Port of the page", "Only reachable on this machine.", _port)}


def check(a):
    if bad := set(a) - set(ASK):
        raise ValueError(f"unknown answer(s): {', '.join(sorted(bad))}; possible: {', '.join(ASK)}")
    out = {}
    for k, v in a.items():
        try:
            out[k] = ASK[k][2](v)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ValueError(f"{k}: {e if isinstance(e, ValueError) else 'not a possible answer'}") from None
    return out


def toml(a):
    q = lambda v: "true" if v is True else "false" if v is False else str(v) if isinstance(v, int) else '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'
    return "\n".join(f"# {ASK[k][0]}\n#   {ASK[k][1]}\n{k} = {q(v)}" for k, v in a.items()) + "\n"


def interview(a):
    SAY("Press Enter to take the suggestion between [ ].\n")
    for k, (question, means, chk) in ASK.items():
        if k == "gpu" and not doctor.machine()["gpu"]:
            continue
        while True:
            d = a[k]
            SAY(f"{question}\n  {means}")
            v = input(f"  [{'yes' if d is True else 'no' if d is False else d or 'none'}] ").strip()
            try:
                a[k] = chk(v) if v else d
                break
            except (ValueError, KeyError) as e:
                SAY(f"  ! {e if isinstance(e, ValueError) else 'yes or no'}")
        SAY()
    return a


def plan(a, m):
    """(machine settings, access settings) that follow from the answers."""
    use = sorted(os.sched_getaffinity(0))
    half = use if a["only_models"] or len(use) <= 2 else use[len(use) // 2:]
    threads = max(1, min(len(half), m["cores"] if a["only_models"] else max(1, m["cores"] // 2), 16))
    conf = {"CORES": ",".join(map(str, half)) if half != list(range(half[0], half[-1] + 1)) else f"{half[0]}-{half[-1]}" if len(half) > 1 else str(half[0]), "THREADS": str(threads), "MEM_CAP_GB": str(max(2, int(m["ram_gb"] * (.8 if a["only_models"] else .6)))),
            "PAUSE_CPU": "0" if a["only_models"] else "40", "LEAVE_FREE_GB": "0" if a["only_models"] else "2", "DEVICE": "gpu" if a["gpu"] else "cpu"}
    if a["model"]:
        conf["MODEL"] = a["model"]
    access = {"site_name": a["name"], "registration": {"approve": "approve", "invite": "closed", "open": "open"}[a["accounts"]], "history": {"mode": {"choice": "choice", "always": "on", "never": "off"}[a["chats"]]}, "show_data": a["show_data"], "terms": {"enabled": a["rules"]}}
    if a["model"]:
        access["allowed_models"] = list(dict.fromkeys([a["model"], *((doctor.settings() or {}).get("allowed_models") or [])]))
    return conf, access


def sh(*a, env=None):
    SAY("  $ " + " ".join(a))
    if subprocess.run(list(a), cwd=ROOT, env={**os.environ, **(env or {})}).returncode:
        sys.exit(f"\nThis step failed: {' '.join(a)}\nscripts/doctor.sh says what is wrong. Run setup again when it is solved; it goes on where it was.")


def env_line(key, value):
    """Set one line of .env, which only its owner can read."""
    f = ROOT / ".env"
    t = f.read_text() if f.exists() else (ROOT / ".env.example").read_text()
    t = re.sub(rf"^{key}=.*$", f"{key}={value}", t, flags=re.M) if re.search(rf"^{key}=", t, re.M) else t.rstrip() + f"\n{key}={value}\n"
    with os.fdopen(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as h:
        h.write(t)
    f.chmod(0o600)


def carry_out(a, m):
    import manifest_text as M
    conf, access = plan(a, m)
    SAY("\n1. Packages and the model server (building takes a few minutes the first time)")
    sh("scripts/install.sh")
    if a["gpu"] and not (ROOT / "bin/llama-server-gpu").exists():
        sh("scripts/build.sh", "gpu")
    SAY("\n2. Settings")
    if a["port"] != int(C.config().get("GATEWAY_PORT", 8080)):
        env_line("GATEWAY_PORT", a["port"])
    with tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
        f.write(M.dumps(conf, access))
        f.flush()
        sh("scripts/manifest.sh", "apply", f.name)
    if a["database"] == "own" and not C.env().get("LLM_DB_URL"):
        SAY("\n   The database")
        sh("scripts/db.sh", "create")
    if a["model"]:
        SAY("\n3. The model")
        sh("scripts/fetch.sh", a["model"])
    if a["autostart"]:
        SAY("\n4. Start by itself, and a backup every night")
        if shutil.which("crontab"):
            sh("scripts/service.sh", "install")
        else:
            SAY("  There is no crontab here, so this was skipped. On a cluster, start it with your scheduler: docs/cluster.md")
    SAY("\n5. Start")
    sh("scripts/gateway.sh", "restart")
    for _ in range(20):
        if doctor.health(C.config()):
            break
        __import__("time").sleep(.5)
    sh("scripts/backup.sh")
    SAY("\nCheck:\n" + doctor.text(doctor.checks()))
    key = ".env (LLM_MASTER_KEY)" if C.env().get("LLM_MASTER_KEY") else "~/.config/local-llm/key"
    port = C.config()["GATEWAY_PORT"]
    SAY(f"""
Done. What you do now:
  1. On this machine open http://127.0.0.1:{port}
     From your own computer, first:  ssh -N -L {port}:127.0.0.1:{port} you@this-machine
  2. Choose "First start: create the admin" and enter the master key. It is in {key}:
     cat ~/.config/local-llm/key
  3. The mascot shows you around. Everything else is under Settings, or let an AI assistant do it: More, Command line.
For colleagues over the network: docs/DEPLOY.md, "Open it to your group".""")


def ask_ai(m, a):
    facts = "\n".join(f"- {k}: {', '.join(v) if isinstance(v, list) else v}" for k, v in m.items())
    sizes = "\n".join(f"- {n}: {x['size_gb']} GB, {x.get('params', '')}, {x.get('notes', '')}" for n, x in C.models().items() if x.get("chat", True))
    return f"""You help someone to install local-research-llm-server: language models on their own Linux machine, with a web page for a research group. They may not be a system manager, so use plain words.
You cannot reach the machine. It is already downloaded; they are in its folder.

**What you do**
1. Ask at most five short questions, only where the answers below do not settle it: what it is for, who will use it, whether other programs run on the machine, whether chats may be kept, and whether sensitive data will be used.
2. Then give one code block with the file `answers.toml` in exactly the form below, and say in one sentence per choice why.
3. Tell them: save it as answers.toml in the folder, run `scripts/setup.sh --check --answers answers.toml` to see what would happen, then `scripts/setup.sh --answers answers.toml`.
4. If something fails, ask for the output of `scripts/doctor.sh --ask-ai` and go on from there, one command at a time.

**Keep in mind**
- Never ask for passwords, keys or the contents of .env.
- This is research software without approval for clinical use. If they mention patient data: say that it needs an encrypted disk and the approval of their data protection officer first, and point to docs/DEPLOY.md.
- It only listens on the machine itself. Do not suggest to open it to the network without HTTPS.
- A model needs about its size plus 3 GB of memory.

**This machine**
{facts}

**Models**
{sizes}

**answers.toml, with the suggestion for this machine**
```toml
{toml(a)}```
"""


def main(argv):
    if argv[:1] in (["-h"], ["--help"]):
        return print((ROOT / "scripts/setup.sh").read_text().split("cd ")[0].replace("#!/usr/bin/env bash\n", "").replace("# ", "", 1).replace("\n# ", "\n").replace("\n#", "\n"))
    if sys.version_info < (3, 11):
        sys.exit("Python 3.11 or newer is needed")
    m = doctor.machine()
    a = suggest(m)
    if "--ask-ai" in argv:
        return print(ask_ai(m, a))
    if "--example" in argv:
        return print(toml(a), end="")
    if "--answers" in argv:
        f = Path(argv[argv.index("--answers") + 1])
        a.update(check(tomllib.loads(f.read_text())))
    elif "--yes" not in argv and "--check" not in argv:
        SAY(f"This machine: {m['cores']} cores, {m['ram_gb']} GB of memory, {m['disk_gb']} GB free on the disk" + (f", {len(m['gpu'])} graphics card(s)" if m["gpu"] else "") + ".")
        a = interview(a)
    need = [x for x, ok in (("git", m["git"]), ("a C++ compiler (g++)", m["compiler"]), ("curl", m["curl"])) if not ok]
    if need and not (ROOT / "bin/llama-server").exists():
        sys.exit(f"First install {', '.join(need)}; on Debian or Ubuntu: sudo apt install git g++ curl python3-venv")
    conf, access = plan(a, m)
    SAY("This is what will be set:\n" + "\n".join(f"  {k} = {v}" for k, v in {**conf, **access}.items() if v != ""))
    SAY(f"  page: http://127.0.0.1:{a['port']}" + ("; starts by itself, backup every night" if a["autostart"] else ""))
    if "--check" in argv:
        return SAY("\nNothing was changed.")
    if "--yes" not in argv and "--answers" not in argv and input("\nGo ahead? [yes] ").strip().lower() not in ("", "y", "yes"):
        return SAY("Nothing was changed.")
    carry_out(a, m)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError) as e:
        sys.exit(f"error: {e}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")
