"""How this installation is protected, as facts: for the page Your data, for the admin, and for scripts/doctor.sh. Standard library only, so it also
works when the server is not running. Nothing here is a promise: what cannot be seen from here is said so.

  facts(...) -> [{"id", "what", "state": "good" | "warn" | "bad" | "info", "value", "why"?, "do"?}]   "do" is only for admins
"""
import os, re, stat, time
from pathlib import Path


def encrypted(path):
    """Is the disk under this path encrypted? True, False, or None if that cannot be seen (a network disk, or a virtual one encrypted from outside)."""
    try:
        dev = os.stat(path).st_dev
        block = Path(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}")
        if not block.exists():
            return None
        todo, seen = [block.resolve()], set()
        while todo:
            b = todo.pop()
            if b in seen:
                continue
            seen.add(b)
            u = b / "dm/uuid"
            if u.exists() and u.read_text().startswith("CRYPT-"):
                return True
            todo += [x.resolve() for x in (b / "slaves").glob("*")] if (b / "slaves").exists() else []
        return False
    except OSError:
        return None


def network_disk(path):
    """The kind of network file system the path is on, or None."""
    best, kind = "", None
    try:
        for line in open("/proc/mounts"):
            _, at, fs = line.split()[:3]
            at = at.encode().decode("unicode_escape")
            if (str(path) == at or str(path).startswith(at.rstrip("/") + "/")) and len(at) >= len(best):
                best, kind = at, fs
    except (OSError, ValueError):
        return None
    return kind if kind and re.match(r"nfs|cifs|smb|ceph|lustre|gpfs|beegfs|fuse\.sshfs|glusterfs|afs", kind) else None


def private(path):
    """Can only the owner open it? A folder that is closed higher up also protects it."""
    p = Path(path).resolve()
    for x in (p, *p.parents):
        try:
            m = x.stat()
        except OSError:
            return None
        if x.is_dir() and not m.st_mode & (stat.S_IXGRP | stat.S_IXOTH) or x == p and x.is_file() and not m.st_mode & 0o077:
            return True
    return False


def facts(root, data, host, https, database, files_dir=None, settings=None):
    s, out = settings or {}, []
    add = lambda id, what, state, value, why=None, do=None: out.append({"id": id, "what": what, "state": state, "value": value, **({"why": why} if why else {}), **({"do": do} if do else {})})
    add("models", "Where the models run", "good", "On this server. Questions and answers are not sent to an AI service.")
    e, net = encrypted(data), network_disk(data)
    if net:
        add("disk", "Disk encryption", "info", f"Cannot be seen from here: the data is on a network disk ({net}).", do="Ask who manages that disk, and write the answer under Settings, Data notice.")
    elif e:
        add("disk", "Disk encryption", "good", "The disk is encrypted.", "Whoever takes the disk cannot read it. While the server runs, its managers can.")
    else:
        add("disk", "Disk encryption", "warn", "No encryption found on this machine." if e is False else "Cannot be seen from here.", "Whoever gets the disk, or a copy of it, can read what is stored.",
            "Put the folder data/ on an encrypted disk (LUKS). If the disk is encrypted from outside, write that under Settings, Data notice.")
    p = private(data)
    add("folder", "Who can open the files", "good" if p else "bad", "Only the account this program runs under, and the managers of the machine." if p else "Other users of this machine may be able to open them.", do=None if p else f"chmod 700 {data}")
    local = host in ("127.0.0.1", "localhost", "::1")
    add("network", "Network", "good" if local or https else "bad", ("Only reachable on the machine itself" + (", and through a web server with HTTPS." if https else "; from elsewhere through a secure tunnel.")) if local else "Encrypted with HTTPS." if https else "Open on the network without HTTPS.",
        None if local or https else "Passwords and questions can be read along the way.", None if local or https else "Set HOST=127.0.0.1 and put nginx or Caddy with HTTPS in front (docs/DEPLOY.md).")
    add("database", "Database", "info", database)
    add("keys", "Passwords and API keys", "good", "Stored only as a fingerprint, which cannot be turned back.")
    if files_dir:
        fe = encrypted(files_dir)
        add("files", "Pictures and scanned pages", "good" if fe else "info", "In a folder of their own" + (", on an encrypted disk." if fe else "."))
    b = sorted((Path(data) / "backups").glob("*.db"))
    if not b:
        add("backups", "Backups", "warn", "There are none.", do="scripts/service.sh install makes one every night.")
    else:
        days = (time.time() - b[-1].stat().st_mtime) / 86400
        add("backups", "Backups", "good" if days < 2 else "warn", f"The last one is {'less than a day' if days < 1 else f'{days:.0f} days'} old; the newest 14 are kept, not encrypted by this program.", do="Copy them to another, encrypted place: a copy on the same disk does not help if the disk is lost.")
    if s:
        g = s.get("guard") or {}
        on = sorted({*g.get("input", {}), *g.get("output", {})}) + (["words"] if g.get("words_input") or g.get("words_output") else [])
        add("log", "Text of questions and answers in the log", "good" if not s["log_content"] else "info", "Not stored." if not s["log_content"] else f"Stored for {s['log_days']} days. Each account can read only its own.")
        add("filters", "Filters for personal data", "info", "On: " + ", ".join(on) + "." if on else "None.")
        add("ask", "Tools that send something elsewhere", "good" if s["tool_approval"] == "first" else "info", {"first": "The chat asks you first.", "changes": "The chat asks only before a tool changes something.", "off": "The chat does not ask."}[s["tool_approval"]])
        add("register", "Who can make an account", "info" if s["registration"] != "open" else "warn", {"closed": "Only people with an invite.", "approve": "An admin approves each one.", "open": "Anyone with the registration token, at once."}[s["registration"]])
        add("admins", "What admins change", "good", f"Is written down, and kept for {s['admin_log_days']} days.")
    add("approval", "Approval", "info", "This is research software without any approval for clinical use. The admin can say below what has been approved here.")
    return out
