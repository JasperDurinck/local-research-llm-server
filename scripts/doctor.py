"""See doctor.sh. Standard library only: it must also work when half of the installation is missing."""
import json, os, shutil, sqlite3, subprocess, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gateway"))
import config as C
import db as D
import safety

MARK = {"good": "ok  ", "info": "    ", "warn": "!   ", "bad": "BAD "}


def settings():
    """Access settings straight from the database, without creating one."""
    f = ROOT / "data/accounts.db"
    if C.env().get("LLM_DB_URL"):
        r = subprocess.run([str(ROOT / ".venv/bin/python"), "-c", "import json, accounts as A; print(json.dumps(A.settings()))"], cwd=ROOT / "gateway", capture_output=True, text=True)
        return json.loads(r.stdout) if r.returncode == 0 else None
    if not f.exists():
        return None
    try:
        c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
        have = {k: json.loads(v) for k, v in c.execute("SELECT k, v FROM settings")}
        c.close()
    except sqlite3.Error:
        return None
    base = {"guard": {}, "log_content": False, "log_days": 90, "tool_approval": "first", "registration": "approve", "admin_log_days": 730, "sso": {}, "history": {"mode": "choice", "days": 0}}
    return {**base, **have}


def health(cfg):
    """Does the server of this folder run? Another one may use the same port."""
    try:
        if Path(f"/proc/{int((ROOT / 'run/gateway.pid').read_text())}/cwd").resolve() != (ROOT / "gateway").resolve():
            return False
    except (OSError, ValueError):
        return False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{cfg.get('GATEWAY_PORT', 8080)}/healthz", timeout=3) as r:
            return json.load(r).get("gateway") == "ok"
    except (OSError, ValueError):
        return False


def taken(cfg):
    import socket
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", int(cfg.get("GATEWAY_PORT", 8080)))) == 0


def machine():
    """Facts about the machine, for a suggestion or for an assistant. No names or addresses."""
    cpu = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "unknown")
    try:
        real = len(set(subprocess.run(["lscpu", "-p=CORE,SOCKET"], capture_output=True, text=True).stdout.split("\n")) - {""} - {l for l in subprocess.run(["lscpu", "-p=CORE,SOCKET"], capture_output=True, text=True).stdout.split("\n") if l.startswith("#")})
    except OSError:
        real = 0
    gpu = []
    if shutil.which("nvidia-smi"):
        t = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True, text=True).stdout
        gpu = [l.strip() for l in t.splitlines() if l.strip()]
    mem = {l.split(":")[0]: int(l.split()[1]) / 2**20 for l in open("/proc/meminfo") if l.startswith(("MemTotal", "MemAvailable"))}
    usable = sorted(os.sched_getaffinity(0))
    return {"cpu": cpu, "threads": os.cpu_count(), "usable": len(usable), "cores": min(real or len(usable), len(usable)), "ram_gb": round(mem["MemTotal"]), "free_gb": round(mem["MemAvailable"]), "disk_gb": round(shutil.disk_usage(ROOT).free / 1e9),
            "gpu": gpu, "cuda": bool(shutil.which("nvcc")), "slurm": bool(shutil.which("sbatch")), "python": sys.version.split()[0], "compiler": next((x for x in ("g++", "clang++") if shutil.which(x)), None), "git": bool(shutil.which("git")), "curl": bool(shutil.which("curl"))}


def checks():
    out, cfg, m = [], C.config(), machine()
    add = lambda what, state, value, do=None: out.append({"what": what, "state": state, "value": value, "do": do})
    old = sys.version_info < (3, 11)
    add("Python", "bad" if old else "good", m["python"], "Python 3.11 or newer is needed" if old else None)
    venv = (ROOT / ".venv/bin/python").exists()
    add("Python packages", "good" if venv else "bad", "installed" if venv else "not installed", None if venv else "scripts/install.sh")
    b = [k for k, f in (("processor", "llama-server"), ("graphics card", "llama-server-gpu")) if (ROOT / "bin" / f).exists()]
    miss = not m["compiler"] and not b
    add("Model server", "good" if b else "bad", "built for: " + ", ".join(b) if b else "not built", None if b else "install git and a C++ compiler (g++), then scripts/install.sh" if miss else "scripts/build.sh cpu")
    if m["gpu"] and "graphics card" not in b:
        add("Graphics cards", "warn", f"{len(m['gpu'])} found, not used", "scripts/build.sh gpu" if m["cuda"] else "install the CUDA toolkit, then scripts/build.sh gpu")
    cat = C.models()
    disk = [n for n, x in cat.items() if (ROOT / "models" / x["file"]).exists()]
    add("Models on disk", "good" if disk else "bad", ", ".join(disk) or "none", None if disk else "scripts/fetch.sh ling-3.0-tiny, or the page Models")
    d = cfg.get("MODEL")
    if disk:
        add("Default model", "good" if d in disk else "bad", d, None if d in disk else f"scripts/config.sh set MODEL {disk[0]}")
    try:
        bad = [c for c in C.cores(cfg["CORES"]) if c not in os.sched_getaffinity(0)]
    except ValueError:
        bad = ["?"]
    add("Processor cores for the models", "bad" if bad else "good", cfg["CORES"], "scripts/config.sh set CORES auto" if bad else None)
    cap = float(cfg.get("MEM_CAP_GB", 20))
    add("Memory limit for models", "warn" if cap > m["ram_gb"] * .9 else "good", f"{cap:g} of {m['ram_gb']} GB", f"scripts/config.sh set MEM_CAP_GB {int(m['ram_gb'] * .7)}" if cap > m["ram_gb"] * .9 else None)
    add("Free disk space", "good" if m["disk_gb"] > 10 else "warn", f"{m['disk_gb']} GB", None if m["disk_gb"] > 10 else "remove models that you do not use (page Models)")
    up = health(cfg)
    add("Server", "good" if up else "bad", "running" if up else "not running", None if up else f"port {cfg.get('GATEWAY_PORT', 8080)} is used by another program: set GATEWAY_PORT in .env" if taken(cfg) else "scripts/gateway.sh start; if it stops again, read logs/gateway.log")
    e = ROOT / ".env"
    if e.exists() and e.stat().st_mode & 0o077:
        add("Secrets (.env)", "bad", "others can read them", "chmod 600 .env")
    data = ROOT / "data"
    if data.exists():
        s = settings()
        https = str((s or {}).get("sso", {}).get("public_url", "")).startswith("https://")
        out.extend(x for x in safety.facts(ROOT, data, cfg.get("HOST", "127.0.0.1"), https, D.kind(C.env().get("LLM_DB_URL")), C.env().get("FILES_DIR"), s) if x["id"] not in ("models", "approval", "keys"))
    return out


def text(l):
    return "\n".join(f"{MARK[x['state']]}{x['what']}: {x['value']}" + (f"\n      -> {x['do']}" if x.get("do") else "") for x in l)


if __name__ == "__main__":
    l = checks()
    if "--ask-ai" in sys.argv:
        print("You help someone who manages local-research-llm-server, a server for language models on their own Linux machine. You cannot reach it. Explain briefly and in plain words what is wrong below and what to do,\n"
              "one step at a time: give one command, wait for the result, then go on. Do not ask for passwords, keys or the contents of .env. Commands run in the folder of the server; they need no root unless you say why.\n"
              "Documentation: README.md, docs/DEPLOY.md and ADMIN_API.md in that folder.\n\nResult of scripts/doctor.sh:\n")
    print(text(l).replace(str(ROOT) + "/", "").replace(str(Path.home()), "~"))
    n = sum(x["state"] == "bad" for x in l), sum(x["state"] == "warn" for x in l)
    print(f"\n{n[0]} to repair, {n[1]} to think about" if any(n) else "\nEverything is fine.")
    sys.exit(bool(n[0]))
