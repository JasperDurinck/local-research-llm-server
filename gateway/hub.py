"""Model manager: search Hugging Face for GGUF files, download them (resumable, checksum verified), delete them.

Only huggingface.co is contacted, with a pinned revision. Nothing about the user is sent.
"""
import asyncio, hashlib, re, time
from pathlib import Path

import httpx

import config as C

HF = "https://huggingface.co"
MODELS = C.ROOT / "models"
UA = {"User-Agent": "local-research-llm-server/1.0"}
REPO = re.compile(r"^[A-Za-z0-9][\w.-]{0,95}/[A-Za-z0-9][\w.-]{0,95}$")
FILE = re.compile(r"^[\w.+-]+\.gguf$")
downloads = {}                    # model name -> {"state", "done", "total", "error", "started", "task"}


async def _json(path, **params):
    async with httpx.AsyncClient(timeout=20, headers=UA, follow_redirects=True) as c:
        try:
            r = await c.get(HF + path, params=params)
        except httpx.HTTPError as e:
            raise ValueError(f"Hugging Face is not reachable ({type(e).__name__})") from None
    if r.status_code != 200:
        raise ValueError("not found on Hugging Face" if r.status_code in (401, 404) else f"Hugging Face answered HTTP {r.status_code}")
    return r.json()


async def search(q):
    rows = await _json("/api/models", search=q, filter="gguf", sort="downloads", direction=-1, limit=20)
    return [{"repo": r["id"], "downloads": r.get("downloads"), "likes": r.get("likes"), "updated": (r.get("lastModified") or r.get("createdAt") or "")[:10]} for r in rows]


async def files(repo):
    """The single-file GGUF models of a repository, with size and checksum."""
    if not REPO.match(repo or ""):
        raise ValueError("a repository looks like owner/name")
    d = await _json(f"/api/models/{repo}", blobs="true")
    out = []
    for f in d.get("siblings", []):
        n, lfs = f["rfilename"], f.get("lfs") or {}
        if FILE.match(n) and lfs.get("sha256") and not re.search(r"-\d{5}-of-\d{5}|mmproj|imatrix", n):
            out.append({"file": n, "size_gb": round(lfs["size"] / 1e9, 2), "bytes": lfs["size"], "sha256": lfs["sha256"]})
    card = d.get("cardData") or {}
    return {"repo": repo, "revision": d["sha"], "licence": str(card.get("license") or "see the model page"), "files": sorted(out, key=lambda x: x["bytes"])}


def disk_gb():
    return sum(f.stat().st_size for f in MODELS.glob("*") if f.is_file()) / 1e9 if MODELS.exists() else 0.0


def check_space(size_gb, part=0):
    import shutil
    cap = float(C.config().get("MODELS_DISK_GB", 50))
    if disk_gb() + size_gb - part / 1e9 > cap:
        raise ValueError(f"{size_gb:.1f} GB does not fit: {disk_gb():.1f} of {cap:.0f} GB for models is used (setting: Disk for models)")
    MODELS.mkdir(exist_ok=True)
    if shutil.disk_usage(MODELS).free / 1e9 < size_gb - part / 1e9 + 5:
        raise ValueError("not enough free disk space (5 GB must stay free)")


async def add(name, repo, file):
    """Put a Hugging Face file in the catalogue."""
    info = await files(repo)
    f = next((x for x in info["files"] if x["file"] == file), None)
    if f is None:
        raise ValueError(f"{file} is not a single-file GGUF model in {repo}")
    C.add_model(name, {"repo": repo, "file": file, "revision": info["revision"], "sha256": f["sha256"], "size_gb": f["size_gb"],
                       "params": "", "licence": info["licence"], "notes": "added by an admin", "added": True})


def start(name):
    m = C.models().get(name)
    if m is None:
        raise ValueError(f"unknown model {name!r}")
    if (MODELS / m["file"]).exists():
        raise ValueError(f"{name} is already downloaded")
    if downloads.get(name, {}).get("state") == "running":
        raise ValueError(f"{name} is already being downloaded")
    part = MODELS / (m["file"] + ".part")
    check_space(m.get("size_gb", 0), part.stat().st_size if part.exists() else 0)
    d = downloads[name] = {"state": "running", "done": 0, "total": int(m.get("size_gb", 0) * 1e9), "error": None, "started": time.time()}
    d["task"] = asyncio.create_task(_download(m, part, d))


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(8 << 20):
            h.update(b)
    return h.hexdigest()


async def _download(m, part, d):
    url = f"{HF}/{m['repo']}/resolve/{m['revision']}/{m['file']}"
    try:
        for attempt in range(5):
            have = part.stat().st_size if part.exists() else 0
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=60), headers=UA, follow_redirects=True) as c:
                    async with c.stream("GET", url, headers={"Range": f"bytes={have}-"} if have else {}) as r:
                        if r.status_code == 416:
                            break                                  # everything is here already
                        if r.status_code not in (200, 206):
                            raise ValueError(f"download refused: HTTP {r.status_code}")
                        if r.status_code == 200:
                            have = 0
                        d.update(done=have, total=have + int(r.headers.get("content-length", 0)))
                        with open(part, "ab" if have else "wb") as f:
                            async for chunk in r.aiter_bytes(1 << 20):
                                await asyncio.to_thread(f.write, chunk)
                                d["done"] += len(chunk)
                break
            except httpx.HTTPError:
                if attempt == 4:
                    raise ValueError("the connection failed five times; start the download again to resume it") from None
                await asyncio.sleep(2 * (attempt + 1))
        d["state"] = "checking"
        if await asyncio.to_thread(_sha, part) != m["sha256"]:
            part.unlink()
            raise ValueError("the checksum is wrong; the file was removed")
        part.replace(MODELS / m["file"])
        d["state"] = "done"
    except asyncio.CancelledError:
        d["state"] = "stopped"
        raise
    except Exception as e:
        d.update(state="failed", error=str(e) or type(e).__name__)


def stop(name):
    d = downloads.get(name)
    if d and d["state"] in ("running", "checking"):
        d["task"].cancel()
        return True
    return False


def delete(name):
    """Remove the model's file (and a partial download). Returns GB freed."""
    m = C.models()[name]
    freed = 0
    for p in (MODELS / m["file"], MODELS / (m["file"] + ".part")):
        if p.exists():
            freed += p.stat().st_size
            p.unlink()
    downloads.pop(name, None)
    if m.get("added"):
        C.remove_model(name)
    return round(freed / 1e9, 2)


def view(name):
    d = downloads.get(name)
    return {k: v for k, v in d.items() if k != "task"} if d and d["state"] != "done" else None
