"""All configuration in one place, for the gateway and the shell scripts (stdlib only).

Defaults come from git:  config.env (machine settings) and models.toml (model catalogue).
Changes go to data/:     data/config.json = {"config": {KEY: value}, "models": {name: {field: value}}}
                         written by the web page, `config.py set`, or mode.sh / serve.sh. They win over the defaults.

  config.py env                     settings as shell assignments
  config.py model NAME [FIELD]      one model entry (effective), or one field of it
  config.py port                    a free port for a model server
  config.py set KEY VALUE           change a setting
"""
import json, os, re, shlex, socket, sys, tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "data" / "config.json"
ENV = ROOT / ".env"                # secrets: LLM_MASTER_KEY, LLM_REGISTER_TOKEN, SSO_CLIENT_SECRET, ... (see .env.example)
CPUS = os.cpu_count() or 1


def env():
    """.env as a dict; real environment variables win. The file is made private if it is not."""
    d = {}
    if ENV.exists():
        if ENV.stat().st_mode & 0o077:
            ENV.chmod(0o600)
        for line in ENV.read_text().splitlines():
            k, eq, v = line.strip().partition("=")
            if eq and re.fullmatch(r"[A-Za-z_]\w*", k):
                d[k] = v.strip().strip("\"'")
    return {**d, **{k: v for k, v in os.environ.items() if k in d or k in ("LLM_MASTER_KEY", "LLM_REGISTER_TOKEN")}}


def secret(v):
    """A value as it should be used: "env:NAME" stands for NAME in .env."""
    if isinstance(v, str) and v.startswith("env:"):
        x = env().get(v[4:])
        if not x:
            raise ValueError(f"{v[4:]} is missing in .env")
        return x
    return v


def ram_gb():
    return int(Path("/proc/meminfo").read_text().split()[1]) / 2**20


def _int(lo, hi):
    def check(v):
        if isinstance(v, bool) or not re.fullmatch(r"-?\d+", str(v)) or not lo <= int(v) <= hi:
            raise ValueError(f"must be a whole number from {lo} to {hi}")
        return int(v)
    return check


def _cores(v):
    v = str(v).replace(" ", "")
    if v == "auto":
        return v
    if not re.fullmatch(r"\d+(-\d+)?(,\d+(-\d+)?)*", v) or not cores(v) or max(cores(v)) >= CPUS:
        raise ValueError(f"must list cores 0 to {CPUS - 1}, for example 4-7 or 0,2,4")
    return v


def _hours(v):
    v = str(v).replace(" ", "")
    if v and not re.fullmatch(r"([01]?\d|2[0-3])-([01]?\d|2[0-4])", v):
        raise ValueError("must be empty or two hours such as 22-6")
    return v


def _programs(v):
    v = ", ".join(x.strip() for x in str(v).split(",") if x.strip())
    if v and not re.fullmatch(r"[\w.+-]{1,15}(, [\w.+-]{1,15}){0,19}", v):
        raise ValueError("must be program names of at most 15 characters, separated by commas")
    return v


def _choice01(v):
    if str(v) not in ("0", "1"):
        raise ValueError("must be 0 or 1")
    return str(v)


def _choice(*xs):
    def check(v):
        if v not in xs:
            raise ValueError(f"must be one of {', '.join(xs)}")
        return v
    return check


def cores(spec):
    """Core numbers of "4-7" or "0,2"; "auto" = the cores this process was given, for example by Slurm."""
    if spec == "auto":
        return sorted(os.sched_getaffinity(0))
    out = []
    for part in str(spec).split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


# key -> (check, label, explanation, when it takes effect)
SETTINGS = {
    "MODEL": (None, "Default model", "used when a request names no model", "now"),
    "CORES": (_cores, "CPU cores", "cores the models may use, for example 4-7; auto = those this server was given, for example by Slurm", "load"),
    "THREADS": (_int(1, 1024), "Cores per copy", "each copy of a model uses this many; with 16 cores and 4 here, up to 4 copies can work side by side", "load"),
    "NICE": (_int(0, 19), "CPU priority", "0 = normal, 19 = give way to every other program", "load"),
    "PAUSE_CPU": (_int(0, 100), "Pause for other programs (%)", "freeze the models while others use more than this share of their cores; 0 = never", "now"),
    "PAUSE_AFTER_S": (_int(1, 3600), "Pause after (s)", "other work must last this long first", "now"),
    "RESUME_AFTER_S": (_int(1, 86400), "Go on after (s)", "so long it must be quiet again", "now"),
    "PAUSE_FOR": (_programs, "Programs that go first", "names, for example gromacs, python3; the models pause as long as one of them runs", "now"),
    "BACKGROUND": (_choice01, "Background mode", "1 = the models only get processor time that nobody else wants", "now"),
    "POLITE_HOURS": (_hours, "Only in these hours", "pausing and background mode apply for example 8-18; empty = always", "now"),
    "LEAVE_FREE_GB": (_int(0, 4096), "Memory to leave free (GB)", "idle models are unloaded when less is free for others, and a busy one when almost nothing is left; 0 = off", "now"),
    "ANSWER_MAX_MIN": (_int(0, 100000), "Longest answer (min)", "one answer may compute this long, then it is stopped; waiting and pauses do not count; 0 = no limit", "now"),
    "DISK_FREE_GB": (_int(0, 100000), "Disk to keep free (GB)", "below this, no new batches, jobs or project files are stored; 0 = off", "now"),
    "COPY_WAIT_S": (_int(1, 86400), "Extra copy after waiting (s)", "start another copy of a model when requests wait longer, if cores and memory are free", "now"),
    "COPY_IDLE_MIN": (_int(1, 100000), "Remove extra copy after (min)", "without work", "now"),
    "MEM_CAP_GB": (_int(1, 4096), "Memory limit (GB)", "for all loaded models together; the newest model is stopped above it", "load"),
    "PARALLEL": (_int(1, 64), "Slots per model", "requests one model handles at the same time", "load"),
    "CTX_PER_SLOT": (_int(512, 1048576), "Context per slot (tokens)", "longest prompt + answer; costs memory", "load"),
    "CACHE_RAM_MB": (_int(0, 1048576), "Prompt cache (MB)", "keeps recent conversations warm after they lose their slot", "load"),
    "IDLE_UNLOAD_MIN": (_int(0, 100000), "Unload after idle (min)", "0 = never", "now"),
    "LOAD_TIMEOUT_S": (_int(10, 7200), "Load timeout (s)", "give up loading a model after this time", "load"),
    "BATCH": (_int(32, 8192), "Prompt reading step (tokens)", "smaller steps read slower", "load"),
    "MAX_QUEUE": (_int(1, 100000), "Queue length", "requests that may wait; more are refused", "now"),
    "MODELS_DISK_GB": (_int(1, 100000), "Disk for models (GB)", "downloads that would exceed it are refused", "now"),
    "DEVICE": (_choice("cpu", "gpu"), "Default device", "gpu needs a GPU build: scripts/build.sh gpu", "load"),
    "GPU_LAYERS": (_int(0, 999), "GPU layers", "model layers on the GPU; 999 = all", "load"),
    "JOB_HOURS": (_hours, "Background job hours", "run jobs only between these hours, for example 22-6; empty = always", "now"),
    "JOB_MAX_CPU": (_int(1, 100), "Pause jobs above CPU (%)", "wait while other programs use more than this share of the machine; 100 = never wait", "now"),
}
def _cards(v):
    v = str(v).replace(" ", "")
    if v in ("", "auto"):
        return "auto"
    if v != "all" and not re.fullmatch(r"\d{1,2}(,\d{1,2}){0,15}", v):
        raise ValueError("must be auto, all, or numbers of cards such as 0 or 0,1")
    return v


CAN = ("image", "transcribe", "speak")      # what a model can do besides text (media.py)


def _can(v):
    if not isinstance(v, list) or not all(x in CAN for x in v):
        raise ValueError(f"must be a list with any of {', '.join(CAN)}")
    return list(dict.fromkeys(v))


# fields of a model an admin may change; None = back to the default
MODEL_FIELDS = {"parallel": _int(1, 64), "ctx_per_slot": _int(512, 1048576), "max_tokens": _int(16, 1048576),
                "device": _choice("cpu", "gpu"), "copies": _int(1, 64), "notes": str, "chat": bool, "can": _can, "cards": _cards}


def _file(name):
    """KEY=value lines of a shell-style file."""
    d = {}
    for line in (ROOT / name).read_text().splitlines():
        line = line.split("#")[0].strip()
        if "=" in line:
            k, v = line.split("=", 1)
            d[k] = v.strip().strip('"')
    return d


def overrides():
    try:
        d = json.loads(FILE.read_text())
    except FileNotFoundError:
        d = {}
    return {"config": d.get("config", {}), "models": d.get("models", {})}


def _save(d):
    FILE.parent.mkdir(exist_ok=True, mode=0o700)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(FILE)


def config():
    """Effective settings, as strings."""
    here = {k: v for k, v in env().items() if k in ("HOST", "GATEWAY_PORT", "BACKEND_PORT") and v}      # of this installation, not in git
    return {**_file("config.env"), **here, **{k: str(v) for k, v in overrides()["config"].items() if k in SETTINGS}}


def check_setting(k, v, cat=None):
    if k not in SETTINGS:
        raise ValueError(f"unknown setting {k}; settings: {', '.join(SETTINGS)}")
    if k == "MODEL":
        if v not in (cat or models()):
            raise ValueError(f"MODEL: unknown model {v!r}")
        return v
    try:
        return SETTINGS[k][0](v)
    except ValueError as e:
        raise ValueError(f"{SETTINGS[k][1]} {e}") from None


def set_config(changes):
    """Validate and store; value None = back to the default. Raises ValueError and then stores nothing."""
    d = overrides()
    for k, v in changes.items():
        if v is None and k in SETTINGS:
            d["config"].pop(k, None)
        else:
            d["config"][k] = check_setting(k, v)
    _save(d)
    return config()


_toml = (None, {})


def models():
    """Effective catalogue: name -> entry. Models added by an admin come after those in models.toml."""
    global _toml
    f = ROOT / "models.toml"
    at = f.stat().st_mtime_ns
    if _toml[0] != at:                            # asked many times per second when people are waiting
        _toml = (at, tomllib.loads(f.read_text()))
    cat = {k: dict(v) for k, v in _toml[1].items()}
    for name, o in overrides()["models"].items():
        if name in cat or "file" in o:
            cat[name] = {**cat.get(name, {}), **o}
    return cat


def mmproj_path(name):
    """The companion file of a model that reads pictures or sound, or that speaks. Many repositories give it the same name, so here it is named after the model."""
    return ROOT / "models" / f"mmproj-{name}.gguf"


def check_model(changes):
    out = {}
    for k, v in changes.items():
        if k not in MODEL_FIELDS:
            raise ValueError(f"{k} cannot be changed; fields: {', '.join(MODEL_FIELDS)}")
        chk = MODEL_FIELDS[k]
        if v is not None and isinstance(chk, type):
            if not isinstance(v, chk):
                raise ValueError(f"{k} has the wrong type")
        elif v is not None:
            try:
                v = chk(v)
            except ValueError as e:
                raise ValueError(f"{k} {e}") from None
        out[k] = v
    return out


def set_model(name, changes):
    """Change fields of a model (None = default)."""
    d = overrides()
    if name not in models():
        raise ValueError(f"unknown model {name!r}")
    m = d["models"].setdefault(name, {})
    base = tomllib.loads((ROOT / "models.toml").read_text()).get(name, {})
    for k, v in check_model(changes).items():
        if v is None or k in base and base[k] == v:
            m.pop(k, None)
        else:
            m[k] = v
    if not m:
        del d["models"][name]
    _save(d)
    return models()[name]


def check_entry(name, e, cat):
    """A new catalogue entry: the file name and the source must not be able to point anywhere else."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,63}", name) or name == "fake":
        raise ValueError("model names: 2-64 characters a-z 0-9 . _ -, not 'fake'")
    if name in cat:
        raise ValueError(f"a model named {name} exists already")
    for k, rx in (("repo", r"[\w.-]+/[\w.-]+"), ("file", r"\w[\w.+-]*\.gguf"), ("revision", r"[0-9a-f]{40}"), ("sha256", r"[0-9a-f]{64}")):
        if not re.fullmatch(rx, str(e.get(k, ""))):
            raise ValueError(f"model {name}: {k} is missing or malformed")
    if e.get("mmproj") and not (re.fullmatch(r"\w[\w.+-]*\.gguf", str(e["mmproj"])) and re.fullmatch(r"[0-9a-f]{64}", str(e.get("mmproj_sha256", "")))):
        raise ValueError(f"model {name}: mmproj or mmproj_sha256 is malformed")
    if any(m["file"] == e["file"] for m in cat.values()):
        raise ValueError(f"a model with the file {e['file']} exists already")
    check_model({k: v for k, v in e.items() if k in MODEL_FIELDS})


def add_model(name, entry):
    d = overrides()
    check_entry(name, entry, models())
    d["models"][name] = entry
    _save(d)


def remove_model(name):
    """Forget an added model, or the changes to a catalogue model."""
    d = overrides()
    if d["models"].pop(name, None) is not None:
        _save(d)


def free_port(start):
    for p in range(start, start + 200):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit("no free port")


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if a[:1] == ["env"]:
            print("\n".join(f"{k}={shlex.quote(','.join(map(str, cores(v))) if k == 'CORES' else v)}" for k, v in config().items() if re.fullmatch(r"[A-Z_]+", k)))
        elif a[:1] == ["model"] and len(a) in (2, 3):
            m = models()
            if a[1] not in m:
                sys.exit(f"unknown model {a[1]}; known: {', '.join(m)}")
            print(m[a[1]].get(a[2], "") if len(a) == 3 else json.dumps(m[a[1]], indent=1))
        elif a[:1] == ["master-key"]:        # for the scripts: .env, else the key file
            print(env().get("LLM_MASTER_KEY") or (Path.home() / ".config/local-llm/key").read_text().strip())
        elif a[:1] == ["port"]:
            print(free_port(int(config().get("BACKEND_PORT", 8081))))
        elif a[:1] == ["set"] and len(a) == 3:
            set_config({a[1]: a[2]}); print(f"{a[1]}={config()[a[1]]}")
        else:
            sys.exit(__doc__)
    except ValueError as e:
        sys.exit(str(e))
