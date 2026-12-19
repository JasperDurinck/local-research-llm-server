"""Offer your own functions as tools for the model. One file, only the standard library: copy it into your project.

    from llm_tools import tool, serve

    @tool("Look up the MIC of a strain for one antibiotic, in mg/L",
          strain="number of the strain, such as KP-014", antibiotic="name of the antibiotic, in English",
          keywords="mic resistance susceptible antibiotic strain")
    def mic_lookup(strain: str, antibiotic: str = "cefepime"):
        row = my_database(strain, antibiotic)                # or call the API you already have
        if row is None:
            raise ValueError(f"no MIC for {strain}")         # the model reads this and can correct itself
        return {"strain": strain, "antibiotic": antibiotic, "mic_mg_l": row}

    serve(9000, name="micro_lab", key="a long secret")

Then add http://127.0.0.1:9000 on the page Tools (or POST /v1/tools/_import). What is sent over the line is described in docs/TOOLS.md;
any language can do the same.
"""
import contextlib, hmac, inspect, json, threading, typing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOOLS = {}
TYPES = {str: "string", float: "number", int: "integer", bool: "boolean", list: "array"}


def tool(description, *, keywords="", changes=False, timeout=15, tell_user=False, **params):
    """params: a description for each argument. Types and defaults come from the function. changes=True: it does more than read, so the
    model only gets it when someone names it. timeout: seconds the server waits. tell_user=True: user() gives the account name of whoever is
    asking, so that the tool can show each person only their own data. It is as safe as the key: whoever has the key can send any name."""
    def deco(fn):
        sig, hints = inspect.signature(fn), typing.get_type_hints(fn)
        if unknown := set(params) - set(sig.parameters):
            raise TypeError(f"{fn.__name__} has no argument {sorted(unknown)}")
        spec = {}
        for n, p in sig.parameters.items():
            h = hints.get(n, str)
            spec[n] = {"type": TYPES.get(typing.get_origin(h) or h, "string"), "description": params.get(n, n.replace("_", " "))}
            if spec[n]["type"] == "array":
                spec[n]["items"] = {"type": TYPES.get((typing.get_args(h) or (str,))[0], "string")}
        TOOLS[fn.__name__] = fn, {"name": fn.__name__, "description": description, "parameters": spec, "keywords": keywords, "timeout": timeout, "read_only": not changes, **({"tell_user": True} if tell_user else {}),
                                  "required": [n for n, p in sig.parameters.items() if p.default is p.empty]}
        return fn
    return deco


_now = threading.local()


def user():
    """The account name of whoever is asking, or None (not told, or tried without the model server)."""
    return getattr(_now, "user", None)


def call(name, args):
    """Run one tool. Returns (HTTP status, answer)."""
    if name not in TOOLS:
        return 404, {"error": f"no tool {name!r}"}
    fn, d = TOOLS[name]
    if not isinstance(args, dict) or set(args) - set(d["parameters"]) or set(d["required"]) - set(args):
        return 400, {"error": f"arguments: {', '.join(d['parameters'])}; required: {', '.join(d['required']) or 'none'}"}
    try:
        r = fn(**args)
        json.dumps(r, allow_nan=False)
        return 200, r if isinstance(r, dict) else {"result": r}
    except ValueError as e:                      # meant for the model
        return 400, {"error": str(e)[:300]}
    except Exception as e:                       # a fault in the tool: the details stay here
        print(f"{name}: {e!r}", flush=True)
        return 500, {"error": f"{name} failed"}


def server(port=9000, name="my_tools", key=None, host="127.0.0.1"):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data):
            b = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            with contextlib.suppress(OSError):           # the server did not wait any longer
                self.wfile.write(b)

        def allowed(self):
            ok = key is None or hmac.compare_digest(self.headers.get("X-Tool-Key", "").encode(), key.encode())
            if not ok:
                self.reply(401, {"error": "wrong or missing X-Tool-Key"})
            return ok

        def do_GET(self):
            if self.allowed():
                self.reply(200, {"name": name, "tools": [d for _, d in TOOLS.values()]}) if self.path == "/tools" else self.reply(404, {"error": "GET /tools, POST /tools/{name}"})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                return self.reply(413, {"error": "too large"})
            data = self.rfile.read(n)
            if self.allowed():
                _now.user = self.headers.get("X-LLM-User")
                try:
                    args = json.loads(data or b"{}")
                except ValueError:
                    return self.reply(400, {"error": "the body must be JSON"})
                self.reply(*call(self.path.removeprefix("/tools/"), args)) if self.path.startswith("/tools/") else self.reply(404, {"error": "POST /tools/{name}"})

        def log_message(self, *a):
            pass
    return ThreadingHTTPServer((host, port), Handler)


def serve(port=9000, name="my_tools", key=None, host="127.0.0.1"):
    s = server(port, name, key, host)
    print(f"{len(TOOLS)} tools on http://{host}:{s.server_port}/tools", flush=True)
    s.serve_forever()
