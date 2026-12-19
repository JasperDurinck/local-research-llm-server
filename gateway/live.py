"""Answers that go on when the page is left. A streamed chat request with the headers "X-Keep-Running: 1" and "X-Client-Id" runs
apart from its connection: whoever started it can leave, come back and read it again from the start with GET /v1/live/{client id}.
Without the header a closed connection stops the work, which is what a script wants. Stopping on purpose: POST /v1/cancel or DELETE."""
import asyncio, contextlib, json, re, time

from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

import accounts as A
import app as G
import policy as Pol

KEEP_DAYS = 7                            # a finished answer that nobody fetched
HEAD = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
runs = {}                                # (account, client id) -> Run, while it is being written


def _text_key(e):
    """"content" or "reasoning_content" if the event only adds text, else None."""
    ch = e.get("choices")
    if not ch or len(ch) != 1 or ch[0].get("finish_reason") or e.get("error"):
        return None
    d = {k: v for k, v in (ch[0].get("delta") or {}).items() if v is not None and k != "role"}
    k = next(iter(d), None)
    return k if len(d) == 1 and k in ("content", "reasoning_content") else None


class Run:
    def __init__(self):
        self.events, self.readers, self.buf, self.done = [], set(), b"", False
        self.started, self.response, self.task = asyncio.Event(), None, None
        self.keep = True                               # False: a temporary chat; its answer is never written to the database

    def feed(self, chunk):
        self.buf += chunk.encode() if isinstance(chunk, str) else chunk
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            if not line.startswith(b"data: {"):
                continue
            with contextlib.suppress(ValueError):
                self.add(json.loads(line[6:]))

    def add(self, e):
        for q in self.readers:
            q.put_nowait(e)
        last, k = self.events[-1] if self.events else {}, _text_key(e)      # for later readers: one event per stretch of text
        if k and k == _text_key(last):
            d = last["choices"][0]["delta"]
            self.events[-1] = {**last, **e, "choices": [{**e["choices"][0], "delta": {**d, k: d[k] + e["choices"][0]["delta"][k]}}]}
        elif "prompt_progress" in e and "prompt_progress" in last:
            self.events[-1] = e
        else:
            self.events.append(e)

    async def follow(self):
        q = asyncio.Queue()
        before = list(self.events)
        self.readers.add(q)
        try:
            for e in before:
                yield sse(e)
            while not (self.done and q.empty()) and (e := await q.get()) is not None:
                yield sse(e)
            yield "data: [DONE]\n\n"
        finally:
            self.readers.discard(q)


def sse(e):
    return f"data: {json.dumps(e, ensure_ascii=False)}\n\n"


def keepable(handler):
    async def wrapped(request):
        cid = request.headers.get("x-client-id") or ""
        if (request.headers.get("x-keep-running") != "1" or request.method != "POST" or request.url.path != "/v1/chat/completions"
                or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", cid) or int(request.headers.get("content-length") or 0) > G.Media.max_body()
                or not (acc := G._authorized(request))):
            return await handler(request)
        key, body = (acc["name"], cid), await request.body()
        if key in runs:
            return G._err(409, "this X-Client-Id is already running", "conflict")
        if not G._admin(acc) and sum(k[0] == acc["name"] for k in runs) >= (cap := Pol.of(acc)["max_requests"]):
            return G._err(429, f"{cap} answers of this account are still being written; wait for one or stop it", "rate_limit")
        sent = False

        async def receive():                          # the work never hears that the page was closed
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.Event().wait()
        run = runs[key] = Run()
        with contextlib.suppress(ValueError, AttributeError):
            run.keep = not G.Hist.pop(json.loads(body))
        run.task = asyncio.create_task(_work(key, run, handler, Request(request.scope, receive)))
        await run.started.wait()
        return run.response
    return wrapped


async def _work(key, run, handler, request):
    ended = False
    try:
        r = await handler(request)
        if not isinstance(r, StreamingResponse):      # an error, or not streamed: kept as an event for whoever comes back
            run.response = r
            with contextlib.suppress(ValueError, AttributeError):
                j = json.loads(r.body)
                if j.get("error"):
                    run.add({"error": j["error"]})
        else:
            run.response = StreamingResponse(run.follow(), media_type="text/event-stream", headers=HEAD)
            # the first reader must not miss anything: follow() replays what is there when it starts
            run.started.set()
            async with contextlib.aclosing(r.body_iterator) as it:
                async for chunk in it:
                    run.feed(chunk)
        ended = True
    except Exception as e:
        run.add({"error": {"message": f"the answer failed: {type(e).__name__}", "type": "server", "code": 500}})
        ended = True
    finally:
        if run.response is None:
            run.response = G._err(499, "cancelled", "cancelled")
        runs.pop(key, None)
        if ended and run.keep:                                     # not when it was stopped with DELETE
            A.item_put(key[0], "live", key[1], {"events": run.events, "t": time.time()})
            A.db().execute("DELETE FROM items WHERE kind='live' AND updated < ?", (time.time() - KEEP_DAYS * 86400,))
        run.done = True
        run.started.set()
        for q in run.readers:
            q.put_nowait(None)


async def live(request):
    """GET: the answer from its start, and on until it is finished. DELETE: stop it if it runs, and forget it."""
    acc = G._authorized(request)
    if not acc:
        return G._err(401, "invalid or missing API key", "auth")
    key = (acc["name"], request.path_params["cid"])
    run = runs.get(key)
    if request.method == "DELETE":
        if run:
            await G.cancel_matching(lambda i: i.get("client_id") == key[1] and i.get("account") == key[0])
            run.task.cancel()
            await asyncio.wait({run.task})
        return JSONResponse({"deleted": A.item_delete(key[0], "live", key[1]) or bool(run)})
    if request.query_params.get("chat"):                 # an answer in a shared chat, started by someone else in it
        by = G.Web.follows(acc["name"], request.query_params.get("owner") or acc["name"], request.query_params["chat"], key[1])
        if by:
            key = (by, key[1])
            run = runs.get(key)
    if run:
        return StreamingResponse(run.follow(), media_type="text/event-stream", headers=HEAD)
    with G.D.acting(key[0]):                             # of someone else only if follows() said so, above
        kept = A.item_get(key[0], "live", key[1])
    if not kept:
        return G._err(404, "no such answer: it was fetched already, or the server was restarted while it was written", "not_found")
    return Response("".join(map(sse, kept["events"])) + "data: [DONE]\n\n", media_type="text/event-stream", headers=HEAD)


routes = [Route("/v1/live/{cid}", live, methods=["GET", "DELETE"])]
