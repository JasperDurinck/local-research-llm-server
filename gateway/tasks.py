"""Tasks: fixed instructions and an output format, stored once; each call sends only the input. For programs that need the same kind of
answer many times: extracting fields, scoring, monitoring, checking data. Imported at the end of app.py; G is that module.

  one input        POST /v1/tasks/{name}/run {"input": ...}
  up to 256        POST /v1/tasks/{name}/run {"inputs": [...], "stream"?: true}
  up to 10,000     POST /v1/batches {"task": name, "inputs": [...]}: in the background, survives a restart

The prompt is always: instructions, output format, examples | context of this call | input. The first two parts are read once and then come
from the model's cache (prime). How many inputs run at once follows the hardware (width).
"""
import asyncio, contextlib, hashlib, json, math, re, time, uuid
from collections import OrderedDict

import httpx
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

import accounts as A
import app as G
import checks as Chk
import guard as Gd

NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
FIELDS = {"instructions", "schema", "model", "examples", "max_tokens", "temperature", "seed", "think", "think_tokens", "abstain", "probabilities",
          "reasoning_effort", "keep_alive", "description"}
MAX_INPUTS, MAX_BATCH, MAX_BATCH_BODY, MAX_KEPT, KEEP_DAYS = 256, 10_000, 10 * 2**20, 30, 7
WAITS = (2, 8, 20)                      # seconds before another try
AGAIN = {409, 429, 503}                  # worth another try: model busy, queue full, model server gone
# With "abstain": an extra answer for every field that is not free text. A separate way out ({"abstain": reason}) was never used by LFM2.5, and
# asking "is there enough information?" first always gave no.
UNSURE = "cannot tell"
ABSTAIN = f'\n\n"{UNSURE}" means: the input does not hold the information that is needed for this field. Use it instead of guessing.'


# ---------- definitions ----------
def _file(account, name):
    return G.TASKS / account / f"{name}.json"          # each account has its own task names


def get(account, name):
    if not isinstance(name, str) or not NAME.match(name):
        return None
    try:
        return json.loads(_file(account, name).read_text())
    except (OSError, ValueError):
        return None


def check(t, acc):
    """Validate a task definition; raises ValueError with a readable message."""
    if not isinstance(t, dict):
        raise ValueError("the task must be a JSON object")
    extra = set(t) - FIELDS
    if extra:
        raise ValueError(f"unknown field(s) {sorted(extra)}; allowed: {sorted(FIELDS)}")
    if not isinstance(t.get("instructions"), str) or not t["instructions"].strip():
        raise ValueError('"instructions" (a non-empty string) is required')
    s = t.get("schema")
    if s is not None and not isinstance(s, dict):
        raise ValueError('"schema" must be a JSON Schema object (or omitted for plain-text output)')
    if t.get("model") is not None and t["model"] not in G._allowed(acc):
        raise ValueError(f"model {t['model']!r} is not available; available: {', '.join(G._allowed(acc))}")
    ex = t.get("examples") or []
    if not isinstance(ex, list) or any(not isinstance(e, dict) or set(e) != {"input", "output"} for e in ex):
        raise ValueError('"examples" must be a list of {"input": ..., "output": ...}')
    for k, lo, hi in (("max_tokens", 1, 8192), ("temperature", 0, 2), ("think_tokens", 0, 16384), ("seed", 0, 2**31)):
        if k in t and (isinstance(t[k], bool) or not isinstance(t[k], (int, float)) or not lo <= t[k] <= hi):
            raise ValueError(f'"{k}" must be a number in [{lo}, {hi}]')
    for k in ("think", "abstain", "probabilities"):
        if k in t and not isinstance(t[k], bool):
            raise ValueError(f'"{k}" must be true or false')
    if "keep_alive" in t and not isinstance(t["keep_alive"], (int, float)):
        raise ValueError('"keep_alive" must be minutes (number; -1 = until changed)')
    if "reasoning_effort" in t and t["reasoning_effort"] not in ("low", "medium", "high"):
        raise ValueError('"reasoning_effort" must be low, medium or high')
    if (t.get("abstain") or t.get("probabilities")) and not s:
        raise ValueError('"abstain" and "probabilities" need a "schema"')
    if t.get("abstain") and not may_abstain(s):
        raise ValueError('"abstain" needs at least one field in "schema" that is an enum, a boolean or a number')
    if t.get("probabilities") and not choices(s):
        raise ValueError('"probabilities" needs at least one field in "schema" that is a boolean or an enum of texts')
    return t


def version(t):
    """A short fingerprint of everything in the definition that can change an answer. Store it with your results."""
    d = {k: v for k, v in t.items() if k not in ("description", "keep_alive")}
    return hashlib.sha256(json.dumps(d, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def choices(schema):
    """The fields on the first level with a fixed set of answers: {field: {answer: as written in JSON}}."""
    out = {}
    for k, p in (schema.get("properties") or {}).items() if isinstance(schema, dict) else ():
        if isinstance(p, dict) and p.get("type") == "boolean":
            out[k] = {"true": "true", "false": "false"}
        elif isinstance(p, dict) and isinstance(p.get("enum"), list) and len(p["enum"]) > 1 and all(isinstance(x, (str, bool)) for x in p["enum"]):
            out[k] = {x if isinstance(x, str) else json.dumps(x): json.dumps(x, ensure_ascii=False) for x in p["enum"]}
    return out


def may_abstain(schema):
    """Fields on the first level where the model may say that it cannot tell: all but free text, lists and objects."""
    return [k for k, p in (schema.get("properties") or {}).items() if isinstance(p, dict) and ("enum" in p or p.get("type") in ("boolean", "number", "integer"))]


def asked(t):
    """The schema the model gets: the task's own, plus the extra answer if it may abstain."""
    s = t.get("schema")
    if not s or not t.get("abstain"):
        return s
    props = dict(s["properties"])
    for k in may_abstain(s):
        p = props[k]
        if p.get("type") == "boolean":
            p = {"enum": [True, False, UNSURE], **{a: b for a, b in p.items() if a == "description"}}
        elif "enum" in p:
            p = {**{a: b for a, b in p.items() if a != "type" or b == "string"}, "enum": [*(x for x in p["enum"] if x != UNSURE), UNSURE]}
        else:
            p = {"anyOf": [p, {"const": UNSURE}]}
        props[k] = p
    return {**s, "properties": props}


# ---------- the prompt ----------
def _text(x):
    return x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)


def _head(context):
    return "" if context in (None, "") else "Context:\n" + _text(context).strip() + "\n\nInput:\n"


def body(t, inp, model, context=None):
    """Chat request for one input. Everything before the input is the same for all of them."""
    schema, sys_ = asked(t), t["instructions"].strip()
    if schema:
        sys_ += ("\n\nReply with a single JSON object that matches this JSON Schema, and nothing else:\n" + json.dumps(schema, ensure_ascii=False))
    if t.get("abstain"):
        sys_ += ABSTAIN
    msgs = [{"role": "system", "content": sys_}]
    for e in t.get("examples") or []:
        msgs += [{"role": "user", "content": _text(e["input"])}, {"role": "assistant", "content": _text(e["output"])}]
    msgs.append({"role": "user", "content": _head(context) + _text(inp)})
    think = bool(t.get("think"))
    b = {"messages": msgs, "max_tokens": int(t.get("max_tokens", 256)), "temperature": float(t.get("temperature", 0.0)),
         "seed": int(t.get("seed", 0)), "cache_prompt": True}
    if G._models()[model].get("reasoning") == "effort":       # models that always reason and take an effort level
        eff = t.get("reasoning_effort", "low")
        b.update(reasoning_effort=eff, chat_template_kwargs={"reasoning_effort": eff})
    else:
        b["chat_template_kwargs"] = {"enable_thinking": think}
        if think:                                              # the thinking gets its own limit, so it cannot use up the room for the answer
            b["reasoning_budget_tokens"] = int(t.get("think_tokens", 400))
            b["max_tokens"] += b["reasoning_budget_tokens"] + 32
        G._think_off(model, b)
    if schema:
        b["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "strict": True, "schema": schema}}
    if t.get("probabilities"):
        b.update(logprobs=True, top_logprobs=20)
    return b


# ---------- reading the shared part once ----------
# Some models (LFM2.5, Qwen3.5) cannot go back to an arbitrary point of what they have read, only to saved points, and the model server saves
# them near the end of a prompt. A new input then costs up to 512 tokens of the shared part again. So the shared part is read on its own
# first: that leaves a saved point exactly where the input starts (measured: 35 instead of 510 tokens per input).
_primed = OrderedDict()                  # (copy, its process, hash of the text) -> tokens
MARK = ("\u2020@1\u2020", "\u2020@2\u2020")


async def prime(inst, url, b, context):
    """Make sure the shared parts are in the cache. Returns (keys, tokens shared, timings of the work done)."""
    head, done = _head(context), {"prompt_n": 0, "prompt_ms": 0.0}
    if G._base(inst) == G.FAKE or len(b["messages"][0]["content"]) + len(head) < 300:
        return [], 0, done
    auth = {"Authorization": f"Bearer {G.BKEY}"}
    fixed = [m["content"] for m in b["messages"][:-1]]
    key = lambda x: (inst, G._pid(inst), hashlib.sha256(json.dumps([fixed, x, b.get("chat_template_kwargs")]).encode()).hexdigest())
    parts = [key("")] + ([key(head)] if head else [])
    if parts[-1] in _primed:
        _primed.move_to_end(parts[-1])
        return parts, _primed[parts[-1]], done
    try:
        ask = {**b, "messages": b["messages"][:-1] + [{"role": "user", "content": MARK[0] + head + MARK[1]}]}
        r = (await G.client.post(url + "/apply-template", json=ask, headers=auth)).json()["prompt"]
        first, rest = r.split(MARK[0], 1)
        texts_ = [first] + ([first + rest.split(MARK[1], 1)[0]] if head else [])
        n = 0
        for k, text in zip(parts, texts_):
            if k in _primed:
                n = _primed[k]
                continue
            r = (await G.client.post(url + "/completion", json={"prompt": text, "n_predict": 0, "cache_prompt": True}, headers=auth)).json()["timings"]
            done["prompt_n"] += r["prompt_n"]
            done["prompt_ms"] += r["prompt_ms"]
            n = _primed[k] = r["prompt_n"] + (r.get("cache_n") or 0)
        while len(_primed) > 1000:
            _primed.popitem(last=False)
        return parts, n, done
    except (httpx.HTTPError, KeyError, ValueError, TypeError, IndexError):      # only a speed-up: go on without
        return [], 0, done


def width(model):
    """How many inputs run at once. On a CPU one per copy: two at a time are not faster together, and a chat finds a free place."""
    if model == G.FAKE:
        return 8
    ins = G._instances(model)
    return len(ins) if G._device(model) == "cpu" else max(1, sum(i["slots"] for i in ins))


# ---------- probabilities ----------
def probabilities(schema, content, tokens):
    """For each field with a fixed set of answers: the model's own probability of each answer, at the place where it was chosen, scaled to
    sum to 1. None if the first token does not tell the answers apart. tokens: "logprobs.content" of the answer."""
    out, at, spans = {}, 0, []
    for x in tokens or []:
        spans.append((at, at + len(x["token"]), x))
        at += len(x["token"])
    text = "".join(x["token"] for x in tokens or [])
    for field, opts in choices(schema).items():
        m = re.search(re.escape(json.dumps(field, ensure_ascii=False)) + r"\s*:\s*", text)
        out[field] = None
        if not m:
            continue
        start, quoted = m.end(), text[m.end():m.end() + 1] == '"' and all(w[0] == '"' for w in opts.values())
        want = {o: (w[1:] if quoted else w) for o, w in opts.items()}      # with its closing quote: "low" and "lower" differ
        start += quoted
        a, _, x = next((s for s in spans if s[0] <= start < s[1]), (0, 0, None))
        if x is None:
            continue
        lead, mass, clear = text[a:start], dict.fromkeys(opts, 0.0), True
        for c in x.get("top_logprobs") or []:
            if not c["token"].startswith(lead):
                continue
            piece = c["token"][len(lead):]
            hit = [o for o, w in want.items() if piece and (w.startswith(piece) or piece.startswith(w))]
            if len(hit) > 1 and math.exp(c["logprob"]) > 1e-3:
                clear = False
            elif len(hit) == 1:
                mass[hit[0]] += math.exp(c["logprob"])
        total = sum(mass.values())
        if clear and total > 0:
            out[field] = {o: round(v / total, 4) for o, v in mass.items()}
    return out


# ---------- one input ----------
async def run_one(name, t, inp, acc, context=None, prio=1, client_id=None):
    path, g, cs = f"/v1/tasks/{name}/run", G._guard(acc), A.settings()["checks"]
    no = lambda why: {"ok": False, "status": 400, "error": f"blocked by a filter (question): {why}"}
    ver = version(t)
    if cs or g:
        try:
            if cs:
                q = _head(context) + _text(inp)
                if await Chk.run(cs, q, q, "input") != q:
                    raise Gd.Blocked("a check wants to change the input, which a task cannot do")
            if g:
                clean = lambda x, g=g: Gd.clean_messages(g, [{"role": "user", "content": x}])[0]["content"]
                inp, context = json.loads(clean(json.dumps([inp, context], ensure_ascii=False)))
                t = {**t, "instructions": clean(t["instructions"], {**g, "max_input_chars": 0})}
        except Gd.Blocked as ex:
            G._blocked(acc, path, str(ex), "question")
            return no(ex)
    want, e = G._pick(acc, t.get("model"))
    if e:
        return {"ok": False, "error": json.loads(e.body)["error"]["message"], "status": e.status_code}
    rid = G._begin(path, keep=G._keep_cap(acc, t.get("keep_alive")), account=acc["name"], text=None if acc.get("nostore") else _head(context) + _text(inp), priority=prio)
    info = G.inflight[rid]
    info["sticky"] = hash((acc["name"], ver))            # goes back to the copy that has the shared part in its cache
    if client_id:
        info["client_id"] = client_id[:64]
    model, err = await G._acquire(rid, want)
    if err:
        return {"ok": False, "error": json.loads(err.body)["error"]["message"], "status": err.status_code}
    t0, url, inst = time.time(), G._rurl(rid), info.get("inst") or model

    async def work():
        b = body(t, inp, model, context)
        keys, shared, first = await prime(inst, url, b, context)
        return keys, shared, first, await G.client.post(url + "/v1/chat/completions", json=b, headers={"Authorization": f"Bearer {G.BKEY}"})
    info["work"] = job = asyncio.ensure_future(work())    # cancel_matching() can stop it
    try:
        await asyncio.wait({job})
        keys, shared, first, r = job.result()
    except asyncio.CancelledError:
        mine, why = info.get("cancelled"), G._stopped(info)
        job.cancel()
        G._finish(rid, why[0], error=why[1] if mine else "client disconnected")
        if mine:
            return {"ok": False, "error": why[1], "status": why[0]}
        raise
    except (httpx.HTTPError, TypeError) as e:
        G._finish(rid, 503, error=repr(e))
        return {"ok": False, "error": f"backend unavailable: {e!r}", "status": 503}
    except BaseException as e:
        G._finish(rid, 500, error=repr(e)[:200])
        raise
    if r.status_code != 200:
        G._finish(rid, r.status_code, error=r.text[:200])
        return {"ok": False, "error": r.text[:500], "status": r.status_code}
    j = r.json()
    tm = dict(j.get("timings") or {})
    if shared and (tm.get("cache_n") or 0) < shared - 16:      # it ran where the shared part was not: read that again next time
        for k in keys:
            _primed.pop(k, None)
    if first["prompt_n"]:
        tm.update(prompt_n=(tm.get("prompt_n") or 0) + first["prompt_n"], prompt_ms=(tm.get("prompt_ms") or 0) + first["prompt_ms"],
                  cache_n=max(0, (tm.get("cache_n") or 0) - first["prompt_n"]))
        tm["prompt_per_second"] = tm["prompt_n"] / tm["prompt_ms"] * 1000 if tm["prompt_ms"] else None
    ch = j["choices"][0]
    raw, thought = ch["message"].get("content") or "", ch["message"].get("reasoning_content") or ""
    G._said(rid, raw)
    G._finish(rid, 200, tm, j.get("usage"))
    if g or cs:
        try:
            flt = Gd.Filter(g["output"], g["words_output"]) if g else (lambda x: x)
            raw = flt(raw)
            raw, thought = await Chk.run(cs, raw, raw, "output") if cs else raw, "" if cs else flt(thought)
        except Gd.Blocked as ex:
            return {"ok": False, "status": 400, "error": f"blocked by a filter (answer): {ex}"}
    res = {"ok": True, "output": raw.strip(), "model": model, "version": ver, "finish_reason": ch.get("finish_reason"),
           "tokens": {"cached": tm.get("cache_n"), "new": tm.get("prompt_n"), "output": tm.get("predicted_n")},
           "seconds": {"prefill": round((tm.get("prompt_ms") or 0) / 1000, 2), "decode": round((tm.get("predicted_ms") or 0) / 1000, 2),
                       "total": round(time.time() - t0, 2)}}
    if thought:
        res["reasoning"] = thought
    if t.get("schema"):
        try:
            res["output"] = json.loads(raw)
        except ValueError:
            res.update(ok=False, output=None, raw=raw,
                       error="output is not valid JSON" + (" (cut off at max_tokens)" if ch.get("finish_reason") == "length" else ""))
            return res
        if t.get("abstain"):
            o = res["output"]
            res["abstained"] = [k for k in may_abstain(t["schema"]) if o.get(k) == UNSURE]
            o.update(dict.fromkeys(res["abstained"]))          # null in the output
        if t.get("probabilities"):
            res["probabilities"] = probabilities(asked(t), raw, (ch.get("logprobs") or {}).get("content"))
    return res


# ---------- many inputs ----------
async def run_many(name, t, items, acc, context, prio, n, client_id=None, gate=None):
    """items: [(index, input)]. Yields results as they finish, each with its "index". n at once. gate(): awaited before each one."""
    todo, out = iter(items), asyncio.Queue()

    async def worker():
        try:
            for i, x in todo:
                for wait in (*WAITS, None):
                    if gate:
                        await gate()
                    r = await run_one(name, t, x, acc, context, prio, client_id)
                    if r["ok"] or r.get("status") not in AGAIN or wait is None:
                        break
                    await asyncio.sleep(wait)
                out.put_nowait({"index": i, **r})
        except Exception as e:
            out.put_nowait(e)

    ws = [asyncio.create_task(worker()) for _ in range(min(n, len(items)))]
    try:
        for _ in items:
            r = await out.get()
            if isinstance(r, Exception):
                raise r
            yield r
    finally:
        for w in ws:
            w.cancel()
        await asyncio.gather(*ws, return_exceptions=True)


def _parallel(j, acc, t):
    """The number of inputs at once: what the hardware can do, or fewer if asked."""
    p = j.get("parallel")
    if p is not None and (isinstance(p, bool) or not isinstance(p, int) or p < 1):
        raise ValueError('"parallel" must be a whole number from 1')
    want, _ = G._pick(acc, t.get("model"))
    w = width(want or G._primary() or G._config().get("MODEL"))
    return min(p, w) if p else w


def summary(rs, t0):
    k = lambda f: sum((r.get("tokens") or {}).get(f) or 0 for r in rs)
    return {"n": len(rs), "ok": sum(r["ok"] for r in rs), "failed": sum(not r["ok"] for r in rs), "abstained": sum(bool(r.get("abstained")) for r in rs),
            "tokens": {"cached": k("cached"), "new": k("new"), "output": k("output")}, "seconds": round(time.time() - t0, 2)}


async def run(request):
    """POST /v1/tasks/{name}/run. {"input": X} gives one result, {"inputs": [X, ...]} {"results": [...], "summary"} in the same order; with
    "stream": true one JSON line per result as soon as it is there, then {"summary"}. "context": read once for all inputs of the call.
    The name _inline runs a definition that is not stored: pass it as "task"."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    name, acc = request.path_params["name"], request.state.acc
    j = await G._json(request)
    if not isinstance(j, dict) or ("input" in j) == ("inputs" in j):
        return G._err(400, 'body must be {"input": ...} or {"inputs": [...]}', "bad_request")
    if extra := set(j) - {"input", "inputs", "context", "task", "stream", "parallel", "priority"}:
        return G._err(400, f"unknown field(s) {sorted(extra)}", "bad_request")
    prio, cid = G._priority(request, j), request.headers.get("x-client-id")
    if name == "_inline":
        try:
            t = check(j.get("task"), acc)
        except ValueError as e:
            return G._err(400, f'"task": {e}', "bad_request")
    else:
        t = get(acc["name"], name)
        if t is None:
            return G._err(404, f"no task {name!r}; define it with PUT /v1/tasks/{name}", "not_found")
    if "input" in j:
        res = await run_one(name, t, j["input"], acc, j.get("context"), prio, cid)
        return JSONResponse(res, status_code=200 if res["ok"] or "status" not in res else res["status"])
    if not isinstance(j["inputs"], list) or not 1 <= len(j["inputs"]) <= MAX_INPUTS:
        return G._err(400, f'"inputs" must be a list of 1 to {MAX_INPUTS} inputs; for more, use POST /v1/batches', "bad_request")
    try:
        n = _parallel(j, acc, t)
    except ValueError as e:
        return G._err(400, str(e), "bad_request")
    t0, gen = time.time(), run_many(name, t, list(enumerate(j["inputs"])), acc, j.get("context"), prio, n, cid)
    if j.get("stream"):
        async def lines():
            rs = []
            async with contextlib.aclosing(gen) as it:
                async for r in it:
                    rs.append(r)
                    yield json.dumps(r, ensure_ascii=False) + "\n"
            yield json.dumps({"summary": summary(rs, t0)}) + "\n"
        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    async with contextlib.aclosing(gen) as it:
        rs = sorted([r async for r in it], key=lambda r: r["index"])
    return JSONResponse({"results": rs, "summary": summary(rs, t0)})


async def index(request):
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    out, me = [], request.state.acc["name"]
    for f in sorted((G.TASKS / me).glob("*.json")) if (G.TASKS / me).exists() else []:
        t = get(me, f.stem) or {}
        out.append({"name": f.stem, "model": t.get("model"), "description": t.get("description"), "version": version(t),
                    "schema": bool(t.get("schema")), "examples": len(t.get("examples") or [])})
    return JSONResponse({"tasks": out})


async def item(request):
    """GET: the definition. PUT: create or replace (body = definition). DELETE: remove."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    name, acc = request.path_params["name"], request.state.acc
    me = acc["name"]
    if not NAME.match(name) or name == "_inline":
        return G._err(400, "task names: 1-64 characters of A-Z a-z 0-9 _ . - (not _inline)", "bad_request")
    f = _file(me, name)
    if request.method == "GET":
        t = get(me, name)
        return JSONResponse({"name": name, "version": version(t), **t}) if t else G._err(404, f"no task {name!r}", "not_found")
    if request.method == "DELETE":
        if not f.exists():
            return G._err(404, f"no task {name!r}", "not_found")
        f.unlink()
        return JSONResponse({"deleted": name})
    try:
        t = check(await G._json(request), acc)
        if len(json.dumps(t, ensure_ascii=False)) > 2**20:
            raise ValueError("a task can be at most 1 MB")
        if not f.exists() and f.parent.exists() and sum(1 for _ in f.parent.glob("*.json")) >= 500:
            raise ValueError("at most 500 tasks per account; delete some first")
    except ValueError as e:
        return G._err(400, str(e), "bad_request")
    if (e := G.disk_full()):
        return e
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(t, indent=1, ensure_ascii=False))
    tmp.replace(f)
    return JSONResponse({"name": name, "version": version(t), **t})


# ---------- batches: many inputs in the background ----------
OPEN = ("queued", "running")
wake = None                              # asyncio.Event: set when there may be something to start
active = {}                              # batch id -> asyncio task


def init():
    global wake
    wake = asyncio.Event()
    active.clear()
    A.db().executescript("""
        CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY, account TEXT NOT NULL, name TEXT NOT NULL, tag TEXT, status TEXT NOT NULL, note TEXT,
            task TEXT NOT NULL, context TEXT, parallel INTEGER, n INTEGER NOT NULL, created REAL NOT NULL, started REAL, finished REAL);
        CREATE INDEX IF NOT EXISTS batches_account ON batches(account, created);
        CREATE TABLE IF NOT EXISTS batch_items(batch TEXT NOT NULL, i INTEGER NOT NULL, input TEXT NOT NULL, result TEXT, seq INTEGER,
            ok INTEGER, abstained INTEGER, seconds REAL, PRIMARY KEY(batch, i)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS batch_items_seq ON batch_items(batch, seq);""")
    if "store" not in {r["name"] for r in A.db().execute("PRAGMA table_info(batches)")}:
        A.db().execute("ALTER TABLE batches ADD COLUMN store INTEGER NOT NULL DEFAULT 1")


def _row(account, bid):
    r = A.db().execute("SELECT * FROM batches WHERE id=? AND account=?", (bid, account)).fetchone()
    return dict(r) if r else None


def _view(b):
    c = A.db().execute("SELECT COUNT(result) done, COALESCE(SUM(ok),0) ok, COALESCE(SUM(abstained),0) abstained, AVG(seconds) s FROM batch_items WHERE batch=?", (b["id"],)).fetchone()
    left = b["n"] - c["done"]
    return {"id": b["id"], "task": b["name"], "version": version(json.loads(b["task"])), "tag": b["tag"], "status": b["status"], "note": b["note"], "n": b["n"],
            "done": c["done"], "ok": c["ok"], "failed": c["done"] - c["ok"], "abstained": c["abstained"],
            "seconds_each": round(c["s"], 2) if c["s"] else None, "about_s_left": round(left * c["s"] / (b["parallel"] or 1)) if c["s"] and left and b["status"] in OPEN else None,
            "created": b["created"], "started": b["started"], "finished": b["finished"]}


def _set(bid, **f):
    A.db().execute(f"UPDATE batches SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), bid))


def open_count(account):
    return A.db().execute("SELECT COUNT(*) FROM batches WHERE account=? AND status IN ('queued','running')", (account,)).fetchone()[0]


def remove(bid):
    A.db().execute("DELETE FROM batch_items WHERE batch=?", (bid,))
    A.db().execute("DELETE FROM batches WHERE id=?", (bid,))


def prune():
    for r in A.db().execute("SELECT id FROM batches WHERE finished IS NOT NULL AND (finished < ? OR store=0 AND finished < ?)", (time.time() - KEEP_DAYS * 86400, time.time() - G.Hist.SHORT_S)).fetchall():
        remove(r["id"])


def forget_account(name):
    for r in A.db().execute("SELECT id FROM batches WHERE account=?", (name,)).fetchall():
        stop(r["id"])
        remove(r["id"])


def stop(bid, status=None, note=None):
    """End the work on a batch. Inputs without a result stay open, so it can be resumed."""
    if status:
        _set(bid, status=status, note=note, finished=time.time())
    if (t := active.pop(bid, None)):
        t.cancel()


def pause_for(model, why):
    """The admin unloaded the model by hand: do not load it again for the next input."""
    with G.D.system():
        _pause_for(model, why)


def _pause_for(model, why):
    for bid in list(active):
        b = A.db().execute("SELECT * FROM batches WHERE id=?", (bid,)).fetchone()
        if b and (model is None or json.loads(b["task"]).get("model") in (None, model)):
            stop(bid, "paused", why)


async def _work(b):
    bid, acc = b["id"], A.account(b["account"])
    if acc is None:
        return stop(bid, "failed", "the account is disabled or deleted")
    if not b["store"]:
        acc = {**acc, "nostore": True}
    d, t = A.db(), json.loads(b["task"])
    rows = [(r["i"], json.loads(r["input"])) for r in d.execute("SELECT i, input FROM batch_items WHERE batch=? AND result IS NULL ORDER BY i", (bid,))]
    seq = d.execute("SELECT COALESCE(MAX(seq), 0) FROM batch_items WHERE batch=?", (bid,)).fetchone()[0]
    _set(bid, status="running", note=None, started=b["started"] or time.time())

    async def gate():
        """Wait for the hours and the load the admin allows for background work, and for tokens left today."""
        while True:
            now = A.account(b["account"])
            why = "the account is disabled" if now is None else "the tokens of today are used up" if G._over_limit(now) else None if G.P.may_run() else "waiting for the hours or the load the admin set for background work"
            if why is None:
                return _set(bid, note=None)
            _set(bid, note=why)
            await asyncio.sleep(5)
    async with contextlib.aclosing(run_many(b["name"], t, rows, acc, json.loads(b["context"]) if b["context"] else None, 2,
                                            b["parallel"] or 1, "batch:" + bid, gate)) as it:
        async for r in it:
            if r.get("status") == 499:                          # stopped with /v1/cancel
                return stop(bid, "paused", "stopped with cancel")
            seq += 1
            d.execute("UPDATE batch_items SET result=?, seq=?, ok=?, abstained=?, seconds=? WHERE batch=? AND i=?",
                      (json.dumps(r, ensure_ascii=False), seq, int(r["ok"]), int(bool(r.get("abstained"))), (r.get("seconds") or {}).get("total"), bid, r["index"]))
            if not b["store"] and r["ok"]:                       # "store": false: the input goes as soon as its answer is there
                d.execute("UPDATE batch_items SET input='null' WHERE batch=? AND i=?", (bid, r["index"]))
    _set(bid, status="done", note=None, finished=time.time())


async def loop():
    """Starts batches: one per account at a time, oldest first. Interrupted ones go on where they were."""
    async def one(b):
        G.D.who.set(b["account"])                    # this work is for this account, also in the database
        try:
            await _work(b)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"batch {b['id']}: {e!r}", flush=True)
            _set(b["id"], status="failed", note=repr(e)[:300], finished=time.time())
        finally:
            if active.get(b["id"]) is asyncio.current_task():
                active.pop(b["id"])
            wake.set()
    try:
        while True:
            wake.clear()
            try:
                busy = {r["account"] for r in (A.db().execute("SELECT account FROM batches WHERE id=?", (i,)).fetchone() for i in list(active)) if r}
                for b in A.db().execute("SELECT * FROM batches WHERE status IN ('queued','running') ORDER BY created, rowid").fetchall():
                    if b["id"] not in active and b["account"] not in busy:
                        busy.add(b["account"])
                        active[b["id"]] = asyncio.create_task(one(dict(b)))
                prune()
            except Exception as e:
                print(f"batch loop: {e!r}", flush=True)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(wake.wait(), 60)
    finally:
        for t in list(active.values()):
            t.cancel()


async def batches(request):
    """GET: my batches, newest first. POST {"task": name or definition, "inputs": [...], "context"?, "tag"?, "parallel"?}."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    acc = request.state.acc
    me, d = acc["name"], A.db()
    if request.method == "GET":
        return JSONResponse({"batches": [_view(dict(b)) for b in d.execute("SELECT * FROM batches WHERE account=? ORDER BY created DESC, rowid DESC", (me,)).fetchall()]})
    if int(request.headers.get("content-length") or 0) > MAX_BATCH_BODY or len(await request.body()) > MAX_BATCH_BODY:
        return G._err(413, f"a batch may be at most {MAX_BATCH_BODY // 2**20} MB; split it", "too_large")
    j = await G._json(request)
    try:
        if not isinstance(j, dict) or set(j) - {"task", "inputs", "context", "tag", "parallel", "store"} or not isinstance(j.get("store", True), bool):
            raise ValueError('body must be {"task": name or definition, "inputs": [...], "context"?, "tag"?, "parallel"?, "store"?: true}')
        if isinstance(j.get("task"), str):
            name, t = j["task"], get(me, j["task"])
            if t is None:
                return G._err(404, f"no task {name!r}; define it with PUT /v1/tasks/{name}", "not_found")
        else:
            name, t = "_inline", check(j.get("task"), acc)
        if not isinstance(j.get("inputs"), list) or not 1 <= len(j["inputs"]) <= MAX_BATCH:
            raise ValueError(f'"inputs" must be a list of 1 to {MAX_BATCH} inputs')
        _, e = G._pick(acc, t.get("model"))
        if e:
            return e
        par = _parallel(j, acc, t)
        if d.execute("SELECT COUNT(*) FROM batches WHERE account=?", (me,)).fetchone()[0] >= MAX_KEPT:
            raise ValueError(f"at most {MAX_KEPT} batches are kept per account; delete one that you have read")
    except ValueError as e:
        return G._err(400, str(e), "bad_request")
    if (e := G._over_limit(acc) or G.disk_full()):
        return e
    if A.jobs_open(me) + open_count(me) >= (cap := G.Pol.of(acc)["max_queued_jobs"]):
        return G._err(429, "too many unfinished jobs for this account" if cap else "this account may not use background jobs", "rate_limit")
    bid = "b_" + uuid.uuid4().hex[:16]
    d.execute("BEGIN")
    try:
        d.execute("INSERT INTO batches(id, account, name, tag, status, task, context, parallel, n, created, store) VALUES(?,?,?,?,'queued',?,?,?,?,?,?)",
                  (bid, me, name, str(j["tag"])[:100] if j.get("tag") else None, json.dumps(t, ensure_ascii=False),
                   json.dumps(j["context"], ensure_ascii=False) if j.get("context") not in (None, "") else None, par, len(j["inputs"]), time.time(), int(not G.Hist.pop(j))))
        d.executemany("INSERT INTO batch_items(batch, i, input) VALUES(?,?,?)", [(bid, i, json.dumps(x, ensure_ascii=False)) for i, x in enumerate(j["inputs"])])
        d.execute("COMMIT")
    except BaseException:
        d.execute("ROLLBACK")
        raise
    wake.set()
    return JSONResponse(_view(_row(me, bid)), status_code=202)


async def batch(request):
    """GET: progress (?wait=seconds, up to 60: return as soon as it has ended). DELETE: stop it, or remove one that has ended."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    me, bid = request.state.acc["name"], request.path_params["bid"]
    b, gone = _row(me, bid), G._err(404, f"no batch {bid!r}", "not_found")
    if b is None:
        return gone
    if request.method == "DELETE":
        if b["status"] in OPEN:
            stop(bid, "cancelled")
            return JSONResponse(_view(_row(me, bid)))
        stop(bid)
        remove(bid)
        return JSONResponse({"id": bid, "status": "deleted"})
    try:
        end = time.time() + min(60.0, max(0.0, float(request.query_params.get("wait", 0))))
    except ValueError:
        return G._err(400, "wait must be a number of seconds", "bad_request")
    while b and b["status"] in OPEN and time.time() < end and not await request.is_disconnected():
        await asyncio.sleep(0.5)
        b = _row(me, bid)
    return JSONResponse(_view(b)) if b else gone


async def results(request):
    """GET ?after=0&limit=1000: results in the order they were finished; go on with after = "next". Also while the batch is running."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    b = _row(request.state.acc["name"], request.path_params["bid"])
    if b is None:
        return G._err(404, "no such batch", "not_found")
    try:
        after, limit = int(request.query_params.get("after", 0)), min(1000, max(1, int(request.query_params.get("limit", 1000))))
    except ValueError:
        return G._err(400, "after and limit must be whole numbers", "bad_request")
    rows = A.db().execute("SELECT seq, result FROM batch_items WHERE batch=? AND seq > ? ORDER BY seq LIMIT ?", (b["id"], after, limit)).fetchall()
    return JSONResponse({"results": [json.loads(r["result"]) for r in rows], "next": rows[-1]["seq"] if rows else after, "status": b["status"], "n": b["n"]})


async def resume(request):
    """POST: go on with a batch that was stopped, and try the inputs that failed once more. Results that are there stay."""
    if not G._authorized(request):
        return G._err(401, "invalid or missing API key", "auth")
    acc, bid = request.state.acc, request.path_params["bid"]
    b = _row(acc["name"], bid)
    if b is None:
        return G._err(404, "no such batch", "not_found")
    if b["status"] in OPEN:
        return G._err(409, "this batch is still running", "bad_request")
    if (e := G._over_limit(acc)):
        return e
    if A.jobs_open(acc["name"]) + open_count(acc["name"]) >= G.Pol.of(acc)["max_queued_jobs"]:
        return G._err(429, "too many unfinished jobs for this account", "rate_limit")
    A.db().execute("UPDATE batch_items SET result=NULL, seq=NULL, ok=NULL, abstained=NULL, seconds=NULL WHERE batch=? AND ok=0", (bid,))
    _set(bid, status="queued", note=None, finished=None)
    wake.set()
    return JSONResponse(_view(_row(acc["name"], bid)), status_code=202)


routes = [Route("/v1/tasks", index), Route("/v1/tasks/{name}", item, methods=["GET", "PUT", "DELETE"]),
          Route("/v1/tasks/{name}/run", G.abortable(run), methods=["POST"]),
          Route("/v1/batches", batches, methods=["GET", "POST"]), Route("/v1/batches/{bid}", batch, methods=["GET", "DELETE"]),
          Route("/v1/batches/{bid}/results", results), Route("/v1/batches/{bid}/resume", resume, methods=["POST"])]
