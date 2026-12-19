"""The built-in "fake" model: client/fake_llm.py behind the same HTTP interface as a model server, in this process.
Accounts, limits, queue and log work as for a real model; answers are instant and always the same."""
import asyncio, io, json, math, struct, sys, wave
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
import fake_llm as F


class _Stream(httpx.AsyncByteStream):
    def __init__(self, body, o):
        self.body, self.o = body, o

    async def __aiter__(self):
        for wait, c in F.chunks(self.body, self.o):
            await asyncio.sleep(wait)
            yield b"data: " + json.dumps(c).encode() + b"\n\n"
        if self.o.get("break_after") is None:
            yield b"data: [DONE]\n\n"


def beep(text):
    """What the fake "says": a soft tone, longer for more words."""
    o, rate = io.BytesIO(), 16000
    with wave.open(o, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        n = int(rate * min(5, 0.2 + 0.1 * len(text.split())))
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i * 2 * math.pi * 330 / rate))) for i in range(n)))
    return o.getvalue()


class Transport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request):
        path = request.url.path
        if path.endswith("/audio/transcriptions"):
            n = len(await request.aread())
            return httpx.Response(200, json={"text": f"Fake transcript of a recording of {n // 1000} kB."})
        if path.endswith("/audio/speech"):
            return httpx.Response(200, content=beep(str(json.loads(await request.aread()).get("input", ""))), headers={"content-type": "audio/wav"})
        try:
            body = json.loads(await request.aread() or b"{}")
            if path == "/apply-template":
                return httpx.Response(200, json={"prompt": "\n".join(f"{m['role']}: {F._text(m)}" for m in body["messages"])})
            if path == "/tokenize":
                return httpx.Response(200, json={"tokens": list(range(len(str(body.get("content", "")).split())))})
            if not path.endswith("/chat/completions"):
                return httpx.Response(404, json=F.error(404, "the fake model only has chat completions"))
            opts = body.get("fake")
            if opts is not None and not isinstance(opts, (str, dict)):
                raise ValueError('"fake" must be an object or a string')
            o = F.plan(body, opts)
            await asyncio.sleep(min(float(o.get("delay_ms", 0)), 600_000) / 1000)
            if o.get("error"):
                return httpx.Response(int(o["error"]), json=F.error(int(o["error"])))
            return httpx.Response(200, stream=_Stream(body, o)) if body.get("stream") else httpx.Response(200, json=F.completion(body, o))
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            return httpx.Response(400, json=F.error(400, f"fake: {e}"))
