"""The real gateway app in-process, with temporary storage and a fake llama-server. Never touches the live server."""
import asyncio, contextlib, json, os, sys, tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="llmtest-"))
(TMP / "key").write_text("master-key\n")
os.environ["LLM_KEYFILE"] = str(TMP / "key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gateway"))
import httpx
import config as C
C.FILE, C.ENV = TMP / "data" / "config.json", TMP / ".env"
import accounts as A
A.DB, A.REG_TOKEN_FILE = TMP / "data" / "t.db", TMP / "register_token"
if os.environ.get("LLM_TEST_PG"):       # the same tests on PostgreSQL (scripts/test.sh --pg): a database of its own for each file
    import psycopg
    _n = f"t{os.getpid()}"
    with psycopg.connect(os.environ["LLM_TEST_PG"], autocommit=True) as _c:
        _c.execute(f"CREATE DATABASE {_n} OWNER llm")
    _u = f"postgresql://llm@/{_n}?host=" + os.environ["LLM_TEST_PG"].split("host=")[1].split()[0]
    A.db_url = lambda: _u
import app as G
import tools as T
G.TASKS, G.RUNM = TMP / "tasks", TMP / "run"
G.H.MODELS = TMP / "models"
G.RUNM.mkdir()

MODEL = "lfm2.5-8b-a1b"
seen = []                       # every body the fake model received
script = []                     # replies to give, in order: str, {"call": name, "args": {...}}, or "SLOW"
open_streams = [0]


def chunk(delta, finish=None, **kw):
    return b"data: " + json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **kw}).encode() + b"\n\n"


class Stream(httpx.AsyncByteStream):
    def __init__(self, r): self.r, self.closed = r, False
    async def aclose(self): self.closed = True         # like a real connection: the reader then gets an error
    async def __aiter__(self):
        open_streams[0] += 1
        tm = {"prompt_n": 5, "cache_n": 3, "predicted_n": 2, "prompt_ms": 10.0, "predicted_ms": 10.0}
        try:
            if self.r == "SLOW":
                for _ in range(400):
                    yield chunk({"content": "x"}); await asyncio.sleep(0.05)
                    if self.closed: raise httpx.ReadError("closed")
            if isinstance(self.r, dict):
                a = json.dumps(self.r["args"])
                yield chunk({"tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {"name": self.r["call"], "arguments": a[:3]}}]})
                yield chunk({"tool_calls": [{"index": 0, "function": {"arguments": a[3:]}}]})
                yield chunk({}, "tool_calls", timings=tm)
            else:
                yield chunk({"content": self.r[:2]}); yield chunk({"content": self.r[2:]}); yield chunk({}, "stop", timings=tm)
            yield b"data: [DONE]\n\n"
        finally:
            open_streams[0] -= 1


project_calls = []


async def backend(request):
    if request.url.port == 9999:                       # a project's own API
        project_calls.append((request.method, str(request.url), request.headers.get("x-key"), request.content.decode()))
        if "moved" in request.url.path:
            return httpx.Response(302, headers={"location": "http://127.0.0.1:9434/secret"})
        return httpx.Response(200, json={"stock": 7})
    if request.url.path == "/apply-template":
        return httpx.Response(200, json={"prompt": " ".join(m["content"] for m in json.loads(request.content)["messages"])})
    if request.url.path == "/tokenize":
        return httpx.Response(200, json={"tokens": json.loads(request.content)["content"].split()})
    if not request.url.path.endswith("/chat/completions"):
        return httpx.Response(200, json={"path": request.url.path})
    b = json.loads(request.content); seen.append(b)
    r = script.pop(0) if script else "hello"
    if b.get("stream"):
        return httpx.Response(200, stream=Stream(r))
    return httpx.Response(200, json={"choices": [{"index": 0, "message": {"role": "assistant", "content": r}, "finish_reason": "stop"}],
                                     "timings": {"prompt_n": 5, "cache_n": 3, "predicted_n": 2, "prompt_ms": 10, "predicted_ms": 10}})


loads = []
async def _ensure(model=None, rid=None):
    loads.append(model); return model or MODEL
G.ensure_loaded = _ensure
G._loaded = lambda: {MODEL: 1}
G.backends[MODEL] = {"up": True, "processing": 0, "deferred": 0, "slots_total": 2}
G._models = lambda: {k: v for k, v in G._all_models().items() if k in (MODEL, "qwen3.5-4b")} | {G.FAKE: {"file": "", "reasoning": "toggle"}}
G._url = lambda name: "http://fake" if name == G.FAKE else "http://backend:1"
_Client = httpx.AsyncClient


class ToolClient(_Client):                             # the client tools.py opens for project APIs
    def __init__(self, **kw): super().__init__(**{**kw, "transport": httpx.MockTransport(backend)})


T.httpx = type("H", (), {"AsyncClient": ToolClient, "HTTPError": httpx.HTTPError})


@contextlib.asynccontextmanager
async def server():
    G.tables(); A.registration_token(); A.set_settings({"registration": "open"})
    G.life_lock = asyncio.Lock()
    G.client = _Client(transport=httpx.MockTransport(backend), mounts={"all://fake": G.fake.Transport()})
    G.P.wake = asyncio.Event()
    w, tl = asyncio.create_task(G.P.worker()), asyncio.create_task(G.Tk.loop())
    async with _Client(transport=httpx.ASGITransport(app=G.app), base_url="http://t", timeout=20) as c:
        async def call(method, path, body=None, key="master-key", **h):
            r = await c.request(method, path, json=body, headers={**({"Authorization": f"Bearer {key}"} if key else {}), **h})
            try: return r.status_code, r.json()
            except ValueError: return r.status_code, r.text
        call.raw = c
        yield call
    w.cancel(); tl.cancel()


def stored():
    """Everything that is stored, as bytes."""
    if A.db_url():
        return "\n".join(str(tuple(r)) for (t,) in A.db().execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() for r in A.db().execute(f"SELECT * FROM {t}").fetchall()).encode()
    return A.DB.read_bytes() + (A.DB.parent / (A.DB.name + "-wal")).read_bytes()


fails = []
def ok(cond, msg, *info):
    print(("PASS " if cond else "FAIL ") + msg, *(info if not cond else ()), flush=True)
    if not cond: fails.append(msg)
def done():
    print(f"{len(fails)} FAILED" if fails else "ALL PASSED"); sys.exit(bool(fails))
