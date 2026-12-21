"""The whole setup in one file: settings, models, access, limits, sign-on, accounts and shared tools. No secrets and no
chats: secrets stay in .env and are written here as "env:NAME".

  manifest.sh export > manifest.toml       write the current setup
  manifest.sh check manifest.toml          show what would change, change nothing
  manifest.sh apply manifest.toml [--download]   apply it (safe to repeat; nothing is ever deleted)
"""
import asyncio, json, re, sys, tomllib

import accounts as A
import config as C
import tools as T

SECTIONS = {"version", "config", "access", "sso", "models", "accounts", "tools", "profiles"}
ENTRY = ("repo", "file", "revision", "sha256", "size_gb", "params", "licence", "ctx", "notes", "reasoning", "chat", "parallel", "ctx_per_slot",
         "max_tokens", "device", "can", "mmproj", "mmproj_sha256", "mmproj_gb", "cards", "read_prompt")


def export():
    s, cat = A.settings(), C.models()
    over = C.overrides()
    sso = dict(s.pop("sso"))
    warn = []
    if sso.get("client_secret") and not sso["client_secret"].startswith("env:"):
        sso["client_secret"] = "env:SSO_CLIENT_SECRET"
        warn.append("put SSO_CLIENT_SECRET in .env on the new machine")
    tools = []
    for n, d in A.items("admin", "tool").items():
        h = {}
        for k, v in (d.get("headers") or {}).items():
            h[k] = v if v.startswith("env:") else "env:" + re.sub(r"\W", "_", f"TOOL_{n}_{k}").upper()
            if h[k] != v:
                warn.append(f"put {h[k][4:]} in .env on the new machine")
        tools.append({"name": n, **d, **({"headers": h} if h else {})})
    d = {"version": 1, "config": over["config"], "access": s, "sso": sso,
         "models": [{"name": n, **{k: m[k] for k in ENTRY if k in m}} for n, m in cat.items()
                    if (C.ROOT / "models" / m["file"]).exists() or n in over["models"]],
         "accounts": [{k: v for k, v in (("name", a["name"]), ("role", a["role"]), ("email", a["email"]), ("note", a["note"]), ("tier", a["tier"]), ("limits", a["limits"])) if v and not a["pending"]}
                      for a in A.list_accounts() if not a["pending"]],
         "tools": tools, "profiles": [{"name": n, **p} for n, p in A.items("admin", "profile").items()]}
    return d, warn


def _val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{json.dumps(k)} = {_val(x)}" for k, x in v.items() if x is not None) + "}"
    return json.dumps(str(v), ensure_ascii=False).replace("\x7f", "\\u007f")


def dumps(d):
    out = ["# local-research-llm-server setup. Apply with: scripts/manifest.sh apply <this file>",
           "# Secrets are not in here: put them in .env (see .env.example) and refer to them as \"env:NAME\".", f"version = {d['version']}"]
    for k in ("config", "access", "sso"):
        out += ["", f"[{k}]"] + [f"{a} = {_val(b)}" for a, b in d.get(k, {}).items()]
    for k in ("models", "accounts", "tools", "profiles"):
        for x in d.get(k, []):
            out += ["", f"[[{k}]]"] + [f"{json.dumps(a) if not re.fullmatch(r'[A-Za-z0-9_-]+', a) else a} = {_val(b)}" for a, b in x.items() if b is not None]
    return "\n".join(out) + "\n"


def apply(d, dry=False, exact=False):
    """exact: also put settings that the manifest does not mention back to their defaults (for restoring a saved setup).
    Check everything first, then apply. Returns the list of changes. Raises ValueError and then changes nothing."""
    if not isinstance(d, dict) or d.get("version") != 1 or set(d) - SECTIONS:
        raise ValueError(f"not a version 1 manifest with the sections {', '.join(sorted(SECTIONS - {'version'}))}")
    changes, todo = [], []
    cat, over = C.models(), C.overrides()
    for m in d.get("models", []):
        m = dict(m); n = m.pop("name", "")
        if set(m) - set(ENTRY):
            raise ValueError(f"models: {n}: unknown field(s) {sorted(set(m) - set(ENTRY))}")
        if n not in cat:
            C.check_entry(n, m, cat)
            cat[n] = m
            changes.append(f"add model {n}"); todo.append(lambda n=n, m=m: C.add_model(n, {**m, "added": True}))
        else:
            new = {k: m[k] for k in C.MODEL_FIELDS if k in m and m[k] != cat[n].get(k)}
            if exact:
                new.update({k: None for k in C.MODEL_FIELDS if k not in m and k in over["models"].get(n, {})})
            if new:
                C.check_model(new)
                changes.append(f"model {n}: {new}"); todo.append(lambda n=n, new=new: C.set_model(n, new))
    cfg, cur = {}, C.config()
    for k, v in d.get("config", {}).items():
        v = C.check_setting(k, v, cat)
        if str(v) != cur.get(k):
            cfg[k] = v
            changes.append(f"setting {k}: {cur.get(k)} -> {v}")
    if exact:
        for k in set(over["config"]) - set(d.get("config", {})):
            cfg[k] = None
            changes.append(f"setting {k}: back to the default")
        named = {m.get("name") for m in d.get("models", [])}
        for n, o in over["models"].items():
            if n not in named and (new := {k: None for k in C.MODEL_FIELDS if k in o}):
                changes.append(f"model {n}: back to the defaults"); todo.append(lambda n=n, new=new: C.set_model(n, new))
    todo.append(lambda: C.set_config(cfg))
    st, old = {**d.get("access", {})}, A.settings()
    if "sso" in st:
        raise ValueError("access: sso has its own section")
    if "sso" in d:
        st["sso"] = dict(d["sso"])
        now = old["sso"].get("client_secret", "")
        if now and not now.startswith("env:") and _unset(st["sso"].get("client_secret")):
            st["sso"]["client_secret"] = now          # an export has "env:..." in its place; keep the stored one
    st = A.check_settings(st, cat)
    for k, v in st.items():
        if v != old.get(k):
            changes.append(f"access: {k}" + ("" if k == "sso" else f": {old.get(k)} -> {v}"))
    todo.append(lambda: A.set_settings(st))
    have = {a["name"]: a for a in A.list_accounts()}
    for a in d.get("accounts", []):
        n, f = a.get("name", ""), {k: v for k, v in a.items() if k in ("role", "limits", "note", "tier")}
        if set(a) - {"name", "role", "email", "note", "limits", "tier"}:
            raise ValueError(f"accounts: {n}: unknown field(s); passwords and keys never go in a manifest")
        if a.get("role", "user") not in ("user", "admin") or not A.NAME.match(n) or n == "admin":
            raise ValueError(f"accounts: bad name or role: {n!r}")
        A.check_limits(a.get("limits"))
        if a.get("tier") and a["tier"] not in st.get("tiers", old["tiers"]):
            raise ValueError(f"accounts: {n}: unknown tier {a['tier']!r}")
        if n not in have:
            changes.append(f"add account {n} ({a.get('role', 'user')}); give it a password or key on the Accounts page")
            todo.append(lambda a=a, n=n, f=f: (A.create(n, a.get("role", "user"), a.get("note"), email=a.get("email"), with_key=False), A.update(n, **f)))
        elif any(have[n].get(k) != v for k, v in f.items()):
            changes.append(f"change account {n}"); todo.append(lambda n=n, f=f: A.update(n, **f))
    for kind, check in (("tool", lambda n, x: T.check_http_tool(n, x, None, st.get("tool_max_s", old["tool_max_s"]))), ("profile", lambda n, x: x)):
        stored = A.items("admin", kind)
        for x in d.get(kind + "s", []):
            x = dict(x); n = x.pop("name", "")
            x = check(n, x)
            for h, v in (x.get("headers") or {}).items() if kind == "tool" else ():
                if _unset(v) and (stored.get(n) or {}).get("headers", {}).get(h):
                    x["headers"][h] = stored[n]["headers"][h]
            if stored.get(n) != x:
                changes.append(f"{kind} {n}"); todo.append(lambda kind=kind, n=n, x=x: A.item_put("admin", kind, n, x))
    missing = sorted(set(re.findall(r'"env:(\w+)"', json.dumps(d))) - {k for k in C.env() if C.env()[k]})
    if not dry:
        for f in todo:
            f()
    return changes + [f"MISSING in .env: {k}" for k in missing]


def _unset(v):
    return isinstance(v, str) and v.startswith("env:") and not C.env().get(v[4:])


def to_download(d):
    """Models of the manifest, and those accounts may use, that are not on disk yet."""
    allowed = {m.get("name") for m in d.get("models", [])} | set(A.settings()["allowed_models"]) | {C.config()["MODEL"]} | set(C.overrides()["models"])
    return [n for n, m in C.models().items() if n in allowed and not (C.ROOT / "models" / m["file"]).exists()]


async def _download(d):
    import hub
    for n in to_download(d):
        hub.start(n)
        while hub.downloads[n]["state"] in ("running", "checking"):
            s = hub.downloads[n]
            print(f"\r{n}: {s['state']} {s['done'] / 1e9:.2f} of {s['total'] / 1e9:.2f} GB", end="", flush=True)
            await asyncio.sleep(1)
        print(f"\r{n}: {hub.downloads[n]['state']} {hub.downloads[n]['error'] or ''}" + " " * 30)


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if a[:1] == ["export"]:
            d, warn = export()
            print(dumps(d), end="")
            for w in warn:
                print("note: " + w, file=sys.stderr)
        elif a[:1] in (["check"], ["apply"]) and len(a) >= 2:
            d = tomllib.loads(open(a[1]).read())
            ch = apply(d, dry=a[0] == "check")
            print("\n".join(("would change: " if a[0] == "check" else "done: ") * (not c.startswith("MISSING")) + c for c in ch) or "nothing to change")
            if a[0] == "apply" and "--download" in a:
                asyncio.run(_download(d))
            elif to_download(d):
                print("not downloaded yet: " + ", ".join(to_download(d)) + " (add --download, or use the Models page)")
        else:
            sys.exit(__doc__)
    except (ValueError, OSError) as e:
        sys.exit(f"error: {e}")
