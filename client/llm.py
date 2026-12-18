"""Tiny client for the local LLM gateway (OpenAI-compatible, llama-server behind it).

    from llm import chat
    text = chat([{"role": "user", "content": "Say hi"}])
    obj  = chat(msgs, json_schema={...})          # -> dict, constrained by grammar on the server
    call = chat(msgs, tools=[...])                # -> {"tool_calls": [{"name":..., "arguments": {...}}], "content": ...}

The model is loaded on demand: the first call after an idle period waits ~15 s for the load, and the model
is unloaded again after IDLE_UNLOAD_MIN minutes without requests. For a working session, hold it in memory:

    llm.keepalive(60)        # keep loaded for 60 min (-1 = until changed, 0 = back to the idle rule)
    ...                      # many chat() calls, none pays the load time
    llm.keepalive(0); llm.unload()

or pass keep_alive=<minutes> to chat(): each call then extends the hold to at least that long after it ends.

Tasks, for repetitive automation (the instructions and schema are sent once and cached; each run sends only
the new values, and the output is JSON forced by a grammar, so it always parses):

    llm.define_task("stock_alert", instructions="...", schema={...}, model="qwen3.5-4b", keep_alive=30)
    llm.run_task("stock_alert", {"ticker": "ASML", "price": 712.4, "prev_close": 735.0})   # -> dict
    llm.run_tasks("stock_alert", [input1, input2, ...])                                     # -> list
    for r in llm.batch_results(llm.submit("stock_alert", thousands)): ...                   # in the background

Only dependency: httpx. The key is read from ~/.config/local-llm/key (or $LOCAL_LLM_KEY).
"""
import json, os
from pathlib import Path

import httpx

BASE_URL = os.environ.get("LOCAL_LLM_URL", "http://127.0.0.1:8080")


def _key():
    return os.environ.get("LOCAL_LLM_KEY") or (Path.home() / ".config/local-llm/key").read_text().strip()


_client = None


def _http():
    global _client
    if _client is None:
        _client = httpx.Client(base_url=BASE_URL, headers={"Authorization": f"Bearer {_key()}"},
                               timeout=httpx.Timeout(connect=5, read=1800, write=30, pool=30))
    return _client


class ContextOverflow(RuntimeError):
    """The prompt does not fit in the per-slot context (see CTX_PER_SLOT in config.env)."""


def chat_raw(messages, json_schema=None, tools=None, reasoning=False, max_tokens=1024, temperature=0.0,
             seed=0, truncate_history=False, model=None, keep_alive=None, **extra):
    """Return the full response dict (choices, usage, timings).

    reasoning: "low" | "medium" | "high" -> reasoning effort, for models with an effort setting;
               the next three are for models with a thinking switch (Qwen3.5):
               False -> thinking disabled (fast); True -> thinking enabled, unlimited;
               int   -> thinking enabled with that token budget (llama-server `reasoning_budget`,
                        honoured only by server builds that support per-request budgets).
    model: a name from models.toml that is on disk; None = the loaded model, or the default if none is loaded.
               A different model than the loaded one is switched in when the server is idle (HTTP 409 otherwise).
    keep_alive: minutes to keep the model loaded after this call (-1 = until changed).
    truncate_history: if the history no longer fits the context, the server answers 400. By default that
               raises ContextOverflow; with True the oldest non-system turns are dropped (two messages at a
               time) and the call is retried, so long conversations keep working with a sliding window.
    """
    body = {"messages": messages, "max_tokens": max_tokens, "temperature": temperature, "seed": seed,
            "cache_prompt": True}
    if isinstance(reasoning, str):           # effort style: "low" | "medium" | "high"
        body["reasoning_effort"] = reasoning
        body["chat_template_kwargs"] = {"reasoning_effort": reasoning}
    else:                                    # Qwen style: thinking on / off
        body["chat_template_kwargs"] = {"enable_thinking": bool(reasoning)}
    if isinstance(reasoning, int) and not isinstance(reasoning, bool):
        body["reasoning_budget"] = reasoning
    if json_schema is not None:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "strict": True, "schema": json_schema}}
    if tools is not None:
        body["tools"] = tools
    if model is not None:
        body["model"] = model
    if keep_alive is not None:
        body["keep_alive"] = keep_alive
    body.update(extra)
    while True:
        r = _http().post("/v1/chat/completions", json=body)
        if r.status_code == 200:
            out = r.json()
            out["dropped_messages"] = len(messages) - len(body["messages"])
            return out
        try:
            err = r.json().get("error", {})
        except Exception:
            err = {}
        if err.get("type") == "exceed_context_size_error":
            msgs = body["messages"]
            first = next((i for i, m in enumerate(msgs) if m["role"] != "system"), None)
            if truncate_history and first is not None and len(msgs) - first > 1:
                body["messages"] = msgs[:first] + msgs[first + min(2, len(msgs) - first - 1):]
                continue
            raise ContextOverflow(err.get("message", r.text[:300]))
        raise RuntimeError(f"LLM error {r.status_code}: {r.text[:500]}")


def chat(messages, json_schema=None, tools=None, reasoning=False, **kw):
    """text (str) by default; dict when json_schema is given; dict with tool_calls when tools are given."""
    msg = chat_raw(messages, json_schema, tools, reasoning, **kw)["choices"][0]["message"]
    content = msg.get("content") or ""
    if tools is not None:
        calls = [{"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"] or "{}")}
                 for c in (msg.get("tool_calls") or [])]
        return {"tool_calls": calls, "content": content}
    if json_schema is not None:
        return json.loads(content)
    return content


def call(method, path, body=None, timeout=600):
    """Any endpoint of the API guide: call("POST", "/v1/jobs", {...}). Returns the JSON; raises RuntimeError with the message."""
    r = _http().request(method, path, json=body, timeout=timeout)
    j = r.json()
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code}: {(j.get('error') or {}).get('message') if isinstance(j.get('error'), dict) else j}")
    return j


def _admin(method, path, body=None):
    r = _http().request(method, path, json=body)
    if r.status_code != 200:
        raise RuntimeError(f"{path} -> {r.status_code}: {r.text[:300]}")
    return r.json()


def state():
    """{'state': 'off'|'starting'|'ready', 'model', 'unload_in_s', 'keep_alive', 'rss_backend_gb', ...}"""
    return _admin("GET", "/admin/state")


def keepalive(minutes):
    """Hold the model in memory: minutes > 0 for that long, -1 until changed, 0 back to the idle rule."""
    return _admin("POST", "/admin/keepalive", {"minutes": minutes})


def load(model=None):
    """Load a model now (default model if None) and wait until it is ready."""
    return _admin("POST", "/admin/load", {"model": model} if model else {})


def unload(model=None, force=True):
    """Unload a model now (None = all loaded models); by default even with requests in flight (they end with
    an error). force=False: refused (409) while requests are in flight."""
    body = {"force": force}
    if model:
        body["model"] = model
    return _admin("POST", "/admin/unload", body)


class TaskError(RuntimeError):
    """A task run failed (model could not load, output not valid JSON, ...). .result has the full result."""
    def __init__(self, result):
        super().__init__(result.get("error"))
        self.result = result


def define_task(name, instructions, schema=None, model=None, examples=None, max_tokens=256, keep_alive=None,
                think=False, temperature=0.0, description=None, reasoning_effort=None, **more):
    """Create or replace a stored task. schema: JSON Schema of the output (None = plain text).
    examples: [{"input": ..., "output": ...}] few-shot pairs (part of the cached prefix).
    model: None = whatever is loaded (else the default). keep_alive: minutes the model stays loaded after
    each run (-1 = until changed), so a periodic job does not pay a load every time.
    more: abstain, probabilities, think_tokens, seed (docs/TASKS.md)."""
    t = {"instructions": instructions, "max_tokens": max_tokens, "think": think, "temperature": temperature, **more}
    for k, v in (("schema", schema), ("model", model), ("examples", examples), ("keep_alive", keep_alive),
                 ("description", description), ("reasoning_effort", reasoning_effort)):
        if v is not None:
            t[k] = v
    r = _http().put(f"/v1/tasks/{name}", json=t)
    if r.status_code != 200:
        raise RuntimeError(f"define_task {name} -> {r.status_code}: {r.text[:300]}")
    return r.json()


def run_task(name, input, full=False, context=None):
    """Run a stored task on one input (dict, list, number or text). Returns the output (dict when the task has a schema; fields the
    model could not tell are None); full=True returns the whole result with version, probabilities, token counts and timings. Raises TaskError."""
    r = _http().post(f"/v1/tasks/{name}/run", json={"input": input, **({"context": context} if context is not None else {})})
    res = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"ok": False, "error": r.text}
    if "error" in res and isinstance(res["error"], dict):
        res = {"ok": False, "error": res["error"].get("message")}
    if not res.get("ok"):
        raise TaskError(res)
    return res if full else res["output"]


def run_tasks(name, inputs, full=False, context=None):
    """Run a stored task on up to 256 inputs; the server decides how many at once. context: facts for all of them, read once. Returns a list in
    input order: outputs, or TaskError objects for the runs that failed (full=True: the result dicts)."""
    r = _http().post(f"/v1/tasks/{name}/run", json={"inputs": list(inputs), **({"context": context} if context is not None else {})})
    if r.status_code != 200:
        raise RuntimeError(f"run_tasks {name} -> {r.status_code}: {r.text[:300]}")
    out = r.json()["results"]
    return out if full else [x["output"] if x.get("ok") else TaskError(x) for x in out]


def submit(name, inputs, context=None, tag=None):
    """Start a batch in the background (up to 10,000 inputs; goes on after a restart). Returns its id."""
    return call("POST", "/v1/batches", {"task": name, "inputs": list(inputs), **({"context": context} if context is not None else {}), **({"tag": tag} if tag else {})})["id"]


def batch(bid, wait=0):
    """Progress of a batch: status, done, ok, failed, abstained, about_s_left. wait: up to 60 s for the end."""
    return call("GET", f"/v1/batches/{bid}?wait={wait}")


def batch_results(bid, follow=True):
    """The results of a batch, each a dict with "index", as they are finished. follow: wait for the rest."""
    after = 0
    while True:
        r = call("GET", f"/v1/batches/{bid}/results?after={after}")
        yield from r["results"]
        if not r["results"]:
            if not follow or r["status"] not in ("queued", "running"):
                return
            batch(bid, 10)
        after = r["next"]


def tasks():
    return _admin("GET", "/v1/tasks")["tasks"]


if __name__ == "__main__":
    print(chat([{"role": "user", "content": "In one sentence: what is a calibrated probability?"}]))
