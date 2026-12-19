#!/usr/bin/env python3
"""llmctl: control a local-research-llm-server from a terminal. One file, standard library only: copy it anywhere.

  llmctl.py status                                what is loaded, running and waiting
  llmctl.py get /admin/machine                    any call: get, post, put, patch, delete PATH [JSON]
  llmctl.py run calls.txt [--check] [--yes]       run a file with calls ("-" = standard input); --check only lists them
  llmctl.py config list | save NAME | show NAME | check NAME | restore NAME | delete NAME
  llmctl.py help                                  the guide, also to give to an AI assistant: for admins, or what your account can do

Server: LLM_URL (default http://127.0.0.1:8080). Key: LLM_KEY, or the file named in LLM_KEYFILE, or ~/.config/local-llm/key.
"""
import json, os, re, shlex, sys, time, urllib.error, urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def parse(text):
    """Calls in a text: [(method, path, body)]. Raises ValueError with the line number."""
    calls, lines, i = [], text.replace("\r", "").split("\n"), 0
    fenced, inside = any(x.strip().startswith("```") for x in lines), False      # an answer with a code block: the words around it are no calls
    while i < len(lines):
        line, start = lines[i].strip(), i + 1
        i += 1
        inside ^= line.startswith("```")
        if not line or line.startswith(("#", "```")) or fenced and not inside and not re.match(r"(\$ )?(curl |(GET|POST|PUT|PATCH|DELETE|get|post|put|patch|delete) /)", line):
            continue
        line = re.sub(r"^\$ ", "", line)
        if line.startswith("curl "):
            while True:                              # continued lines, and quotes that stay open
                try:
                    if not line.endswith("\\"):
                        words = shlex.split(line); break
                    line = line[:-1]
                except ValueError:
                    line += "\n"
                if i >= len(lines):
                    raise ValueError(f"line {start}: the curl command is not complete")
                line, i = line + lines[i].rstrip(), i + 1
            calls.append(_curl(words, start))
            continue
        m = re.match(r"([A-Za-z]+)\s+(\S+)\s*(.*)$", line, re.S)
        if not m or m[1].upper() not in METHODS:
            raise ValueError(f"line {start}: expected GET, POST, PUT, PATCH or DELETE and a path")
        body = m[3]
        while body:
            try:
                body = json.loads(body); break
            except ValueError as e:
                if i >= len(lines) or (lines[i].strip().split(" ")[0] in METHODS):
                    raise ValueError(f"line {start}: the JSON is not valid: {e}") from None
                body, i = body + "\n" + lines[i], i + 1
        calls.append((m[1].upper(), _path(m[2], start), body if body != "" else None))
    return calls


def _path(p, n):
    u = urlsplit(p)
    path = u.path + ("?" + u.query if u.query else "")
    if not re.match(r"/(admin|v1|stats)\b", path) or "//" in path or ".." in path:
        raise ValueError(f"line {n}: {p} is not a path of this server (/admin/..., /v1/...)")
    return path


def _curl(words, n):
    method, url, body, i = None, None, None, 1
    while i < len(words):
        w = words[i]
        if w in ("-X", "--request"):
            method, i = words[i + 1].upper(), i + 1
        elif w in ("-d", "--data", "--data-raw", "--data-binary", "--json"):
            if words[i + 1].startswith("@"):
                raise ValueError(f"line {n}: write the JSON in the command, not a file name")
            body, i = words[i + 1], i + 1
        elif w in ("-H", "--header", "-m", "--max-time", "-o", "--output", "-w"):
            i += 1                                   # the key and such come from here, not from the pasted text
        elif not w.startswith("-"):
            url = w if re.match(r"https?://|/", w) else "http://" + w
        i += 1
    if not url or (method or "GET") not in METHODS:
        raise ValueError(f"line {n}: no address, or an unknown method")
    try:
        body = json.loads(body) if body else None
    except ValueError as e:
        raise ValueError(f"line {n}: the JSON is not valid: {e}") from None
    return method or ("POST" if body is not None else "GET"), _path(url, n), body


def key():
    if os.environ.get("LLM_KEY"):
        return os.environ["LLM_KEY"]
    f = Path(os.environ.get("LLM_KEYFILE", Path.home() / ".config/local-llm/key"))
    if not f.exists():
        sys.exit(f"no key: set LLM_KEY, or put it in {f}")
    return f.read_text().strip()


def call(method, path, body=None):
    """(status, answer)"""
    base = os.environ.get("LLM_URL", "http://127.0.0.1:8080").rstrip("/")
    r = urllib.request.Request(base + path, json.dumps(body if body is not None else {}).encode() if method != "GET" else None,
                               {"Authorization": "Bearer " + key(), "Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(r, timeout=900) as f:
            status, t = f.status, f.read().decode()
    except urllib.error.HTTPError as e:
        status, t = e.code, e.read().decode()
    except urllib.error.URLError as e:
        sys.exit(f"{base} is not reachable: {e.reason}")
    try:
        return status, json.loads(t)
    except ValueError:
        return status, t


def show(status, j):
    print(j if isinstance(j, str) else json.dumps(j, indent=1, ensure_ascii=False))
    if status >= 400:
        sys.exit(1)


def run(args):
    text = sys.stdin.read() if args[0] == "-" else Path(args[0]).read_text()
    calls = parse(text)
    changes = sum(c[0] != "GET" for c in calls)
    for i, (m, p, b) in enumerate(calls, 1):
        print(f"{i:3} {'read  ' if m == 'GET' else 'CHANGE'} {m} {p} {json.dumps(b, ensure_ascii=False) if b is not None else ''}")
    if "--check" in args or not calls:
        return
    if changes:
        if "--yes" not in args and (args[0] == "-" or input(f"Run {len(calls)} calls, {changes} of them change something? [y/N] ").lower() != "y"):
            sys.exit("nothing was run" + (" (add --yes when reading from standard input)" if args[0] == "-" else ""))
        if any(p.startswith("/admin") for _, p, _ in calls):
            s, r = call("POST", "/admin/configs", {"auto": True, "note": "before llmctl run"})
            if s >= 400:
                show(s, r)
            print(f"saved the present setup as {r['name']}")
    last = None                                      # $id: the id of the last agent or project that was made
    for i, (m, p, b) in enumerate(calls, 1):
        if "$id" in json.dumps([p, b]):
            if last is None:
                sys.exit(f"call {i}: $id, but nothing was made before")
            p, b = json.loads(json.dumps([p, b]).replace("$id", str(last)))
        s, r = call(m, p, b)
        last = r["id"] if s < 400 and m == "POST" and re.fullmatch(r"/\w+/\w+", p) and isinstance(r, dict) and r.get("id") else last
        print(f"\n--- {i}: {m} {p}: {s}")
        if s >= 400:
            print(f"stopped; {len(calls) - i} calls were not run", file=sys.stderr)
        show(s, r)


def main(a):
    if not a or a[0] in ("-h", "--help"):
        return print(__doc__)
    if a[0].upper() in METHODS and len(a) in (2, 3):
        return show(*call(a[0].upper(), _path(a[1], 1), json.loads(a[2]) if len(a) == 3 else None))
    if a[0] == "run" and len(a) > 1:
        return run(a[1:])
    if a[0] == "help":
        s, t = call("GET", "/admin/help")
        return show(*(call("GET", "/v1/cli/guide") if s == 403 else (s, t)))
    if a[0] == "status":
        s, d = call("GET", "/admin/state")
        if s >= 400:
            show(s, d)
        for m in d["loaded"]:
            print(f"{m['model']:24} {m['state']:9} {m['rss_gb']:.1f} GB  {m['inflight']} requests")
        print(f"{d['turn']['running']} running, {d['turn']['waiting']} waiting; models use {d['rss_backend_gb']} of {d['mem_cap_gb']} GB")
        return
    if a[0] == "config" and a[1:] == ["list"]:
        for c in call("GET", "/admin/configs")[1]["configs"]:
            print(f"{c['name']:32} {time.strftime('%Y-%m-%d %H:%M', time.localtime(c['t']))}  {c['by']}  {c['note']}")
        return
    if a[0] == "config" and len(a) == 3:
        n = "/admin/configs/" + quote(a[2], safe="")
        c = {"save": ("POST", "/admin/configs", {"name": a[2]}), "show": ("GET", n), "delete": ("DELETE", n), "check": ("POST", n + "/restore", {"dry_run": True}),
             "restore": ("POST", n + "/restore", {"dry_run": False})}.get(a[1])
        if c:
            return show(*call(*c))
    sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError) as e:
        sys.exit(f"error: {e}")
