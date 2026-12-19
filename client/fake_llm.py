"""A fake LLM with the OpenAI chat API, for testing code that calls an LLM. One file, standard library only: copy it.

In a test (no server, no model, no key needed):

    from fake_llm import FakeLLM
    with FakeLLM(replies=["positive", {"error": 429}, "negative"]) as llm:
        client = OpenAI(base_url=llm.url + "/v1", api_key="x")
        ...                                   # each request takes the next reply; then the default answer
        assert llm.requests[0]["messages"][-1]["content"] == "..."

As a server:  python fake_llm.py --port 9090
On the shared server: send "model": "fake"; the same options go in the "fake" field of the request body.

Options of a reply (a plain string means {"reply": string}):
  reply          the answer                          reasoning      thinking text before it
  tool_calls     [{"name", "arguments": {}}]         finish_reason  e.g. "length"
  error          HTTP status, e.g. 429 or 500        delay_ms       wait before answering (timeouts)
  token_delay_ms wait between streamed words         break_after    cut the stream after n words (broken connection)
Without options: JSON that fits the request's schema if it has one, a call with made-up arguments if tool_choice asks
for a tool, else "Fake answer to: <last message>". The same request always gets the same answer.
"""
import argparse, json, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def example(schema, root=None, depth=0):
    """A minimal value that fits a JSON schema (the common subset)."""
    root = root or schema
    if not isinstance(schema, dict) or depth > 12:
        return None
    if "$ref" in schema:
        s = root
        for k in schema["$ref"].lstrip("#/").split("/"):
            s = s.get(k, {})
        return example(s, root, depth + 1)
    for k in ("const", "default"):
        if k in schema:
            return schema[k]
    if schema.get("enum"):
        return schema["enum"][0]
    for k in ("anyOf", "oneOf", "allOf"):
        if schema.get(k):
            return example(schema[k][0], root, depth + 1)
    t = schema.get("type", "object" if "properties" in schema else "string")
    t = t[0] if isinstance(t, list) else t
    if t == "object":
        p = schema.get("properties", {})
        return {k: example(p[k], root, depth + 1) for k in p if k in schema.get("required", p)}
    if t == "array":
        return [example(schema.get("items", {}), root, depth + 1) for _ in range(schema.get("minItems", 1))]
    if t in ("number", "integer"):
        return schema.get("minimum", 1)
    return {"boolean": True, "null": None}.get(t, "text".ljust(schema.get("minLength", 0), "x")[:schema.get("maxLength", 10**6)])


def _text(m):
    c = m.get("content")
    return c if isinstance(c, str) else " ".join(p.get("text", "") if p.get("type", "text") == "text" else f"[{p['type'].split('_')[0]}, {len(json.dumps(p)) // 1000} kB]"
                                                 for p in c or [] if isinstance(p, dict))


def plan(body, opts=None):
    """Decide the answer: a dict with reply, reasoning, tool_calls, finish_reason and the other options."""
    o = {"reply": opts} if isinstance(opts, str) else dict(opts or {})
    msgs = [m for m in body.get("messages") or [] if isinstance(m, dict)]
    after_tool = bool(msgs) and msgs[-1].get("role") == "tool"
    if after_tool:
        o.pop("tool_calls", None)
    tools = {t["function"]["name"]: t["function"] for t in body.get("tools") or []}
    choice = body.get("tool_choice")
    if tools and not after_tool and "tool_calls" not in o and "reply" not in o and (choice == "required" or isinstance(choice, dict)):
        name = choice["function"]["name"] if isinstance(choice, dict) else next(iter(tools))
        o["tool_calls"] = [{"name": name, "arguments": example(tools.get(name, {}).get("parameters", {"type": "object"}))}]
    if "reply" not in o:
        rf = body.get("response_format") or {}
        schema = (rf.get("json_schema") or {}).get("schema") or rf.get("schema")
        if o.get("tool_calls"):
            o["reply"] = ""
        elif schema:
            o["reply"] = json.dumps(example(schema))
        elif rf.get("type") in ("json_object", "json_schema"):
            o["reply"] = "{}"
        else:
            o["reply"] = ("Fake answer using the tool result: " if after_tool else "Fake answer to: ") + (_text(msgs[-1]) if msgs else "")
    words = re.findall(r"\s*\S+\s*$|\s*\S+", o["reply"]) or ([o["reply"]] if o["reply"] else [])
    limit = body.get("max_tokens") or body.get("max_completion_tokens")
    if limit and len(words) > limit:
        words, o["finish_reason"] = words[:limit], "length"
    o["words"], o["reply"] = words, "".join(words)
    o.setdefault("finish_reason", "tool_calls" if o.get("tool_calls") else "stop")
    o["n_in"] = sum(len(_text(m).split()) for m in msgs) or 1
    return o


def _calls(o):
    return [{"index": i, "id": f"call_{i}", "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] if isinstance(
        c["arguments"], str) else json.dumps(c["arguments"])}} for i, c in enumerate(o.get("tool_calls") or [])]


def _base(body, o, kind):
    n = max(1, len(o["words"]))
    return {"id": "chatcmpl-fake", "object": kind, "created": int(time.time()), "model": body.get("model") or "fake",
            "usage": {"prompt_tokens": o["n_in"], "completion_tokens": n, "total_tokens": o["n_in"] + n},
            "timings": {"prompt_n": o["n_in"], "cache_n": 0, "predicted_n": n, "prompt_ms": 1.0, "predicted_ms": 1.0,
                        "prompt_per_second": o["n_in"] * 1000.0, "predicted_per_second": n * 1000.0}}


def completion(body, o):
    m = {"role": "assistant", "content": o["reply"]}
    if o.get("reasoning"):
        m["reasoning_content"] = o["reasoning"]
    if o.get("tool_calls"):
        m["tool_calls"] = [{k: v for k, v in c.items() if k != "index"} for c in _calls(o)]
    return {**_base(body, o, "chat.completion"), "choices": [{"index": 0, "message": m, "finish_reason": o["finish_reason"]}]}


def chunks(body, o):
    """(delay in seconds, chunk) pairs of a streamed answer."""
    base = {k: v for k, v in _base(body, o, "chat.completion.chunk").items() if k not in ("usage", "timings")}
    one = lambda d, f=None, **kw: {**base, "choices": [{"index": 0, "delta": d, "finish_reason": f}], **kw}
    pause = o.get("token_delay_ms", 0) / 1000
    if body.get("return_progress"):
        yield 0, {**base, "choices": [], "prompt_progress": {"total": o["n_in"], "cache": 0, "processed": o["n_in"], "time_ms": 1}}
    yield 0, one({"role": "assistant", "content": ""})
    if o.get("reasoning"):
        yield 0, one({"reasoning_content": o["reasoning"]})
    for i, w in enumerate(o["words"]):
        if o.get("break_after") is not None and i >= o["break_after"]:
            return
        yield pause, one({"content": w})
    for c in _calls(o):
        yield 0, one({"tool_calls": [c]})
    full = _base(body, o, "")
    yield 0, one({}, o["finish_reason"], usage=full["usage"], timings=full["timings"])


def error(status, message="fake error"):
    return {"error": {"message": message, "type": "rate_limit" if status == 429 else "fake", "code": status}}


class FakeLLM:
    """The fake as a local HTTP server in a thread."""
    def __init__(self, replies=(), port=0):
        self.replies, self.requests, self._lock = list(replies), [], threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def send(self, status, obj):
                b = json.dumps(obj).encode()
                self.send_response(status); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
                self.end_headers(); self.wfile.write(b)

            def do_GET(self):
                if self.path == "/v1/models":
                    return self.send(200, {"object": "list", "data": [{"id": "fake", "object": "model", "owned_by": "fake"}]})
                self.send(200, {"requests": outer.requests} if self.path == "/fake/requests" else {"status": "ok"})

            def do_POST(self):
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                except ValueError:
                    return self.send(400, error(400, "the body is not JSON"))
                if not self.path.endswith("/chat/completions"):
                    return self.send(404, error(404, "the fake only has /v1/chat/completions and /v1/models"))
                with outer._lock:
                    outer.requests.append(body)
                    opts = body.get("fake") or (outer.replies.pop(0) if outer.replies else None)
                o = plan(body, opts)
                time.sleep(o.get("delay_ms", 0) / 1000)
                if o.get("error"):
                    return self.send(o["error"], error(o["error"]))
                try:
                    if not body.get("stream"):
                        return self.send(200, completion(body, o))
                    self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
                    for wait, c in chunks(body, o):
                        time.sleep(wait); self.wfile.write(b"data: " + json.dumps(c).encode() + b"\n\n"); self.wfile.flush()
                    if o.get("break_after") is None:
                        self.wfile.write(b"data: [DONE]\n\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self._srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        self._srv.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._srv.server_port}"

    def __enter__(self):
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *a):
        self._srv.shutdown(); self._srv.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Fake LLM server"); ap.add_argument("--port", type=int, default=9090)
    f = FakeLLM(port=ap.parse_args().port)
    print(f"fake LLM on {f.url}/v1 (requests seen: {f.url}/fake/requests)", flush=True)
    try:
        f._srv.serve_forever()
    except KeyboardInterrupt:
        pass
