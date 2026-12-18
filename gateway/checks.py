"""Connection point for your own checks of questions and answers, for example a classifier. None is built in.

Setting "checks": [{"name", "url" or "plugin", "input": true, "output": true, "every": 200, "on_error": "block", "timeout": 5}]
  url      POST {"text", "where": "input" | "output", "done": bool}; must answer {"action": "allow" | "stop" | "replace", "text"?, "reason"?}
  plugin   plugins/NAME.py on the server with a function check(text, where, done) that returns the same (run in a thread)
  every    an answer is checked each time this many characters were added; they are shown only after the check
"done" is true with the last part, if any text was left for it. "text" is the question, or the whole answer so far up to 8000 characters. "replace" gives a new text for the part not shown yet ("new" in the request).
"""
import asyncio, importlib.util, re

import httpx

import config as C
from guard import Blocked

FIELDS = {"name", "url", "plugin", "input", "output", "every", "on_error", "timeout"}
PLUGINS = C.ROOT / "plugins"
_loaded = {}                       # plugin name -> (mtime, function)


def check_config(cs):
    if not isinstance(cs, list) or len(cs) > 5:
        raise ValueError("checks must be a list of at most 5 checks")
    for c in cs:
        if not isinstance(c, dict) or set(c) - FIELDS or not re.fullmatch(r"[\w .-]{1,40}", str(c.get("name", ""))):
            raise ValueError(f"a check takes {', '.join(sorted(FIELDS))}; name is required")
        if ("url" in c) == ("plugin" in c):
            raise ValueError(f"check {c['name']}: give a url or a plugin")
        if "url" in c and not re.fullmatch(r"https?://[\w.-]+(:\d+)?(/[\w./-]*)?", str(c["url"])):
            raise ValueError(f"check {c['name']}: the url is not valid")
        if "plugin" in c and (not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", str(c["plugin"])) or not (PLUGINS / f"{c['plugin']}.py").exists()):
            raise ValueError(f"check {c['name']}: there is no plugins/{c['plugin']}.py on the server")
        for k in ("input", "output"):
            if not isinstance(c.get(k, True), bool):
                raise ValueError(f"check {c['name']}: {k} must be true or false")
        if c.get("on_error", "block") not in ("block", "allow"):
            raise ValueError(f"check {c['name']}: on_error must be block or allow")
        for k, lo, hi, d in (("every", 20, 5000, 200), ("timeout", 1, 60, 5)):
            v = c.get(k, d)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                raise ValueError(f"check {c['name']}: {k} must be {lo} to {hi}")
    return cs


def _plugin(name):
    f = PLUGINS / f"{name}.py"
    t = f.stat().st_mtime
    if _loaded.get(name, (None,))[0] != t:
        spec = importlib.util.spec_from_file_location(f"llm_plugin_{name}", f)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _loaded[name] = (t, m.check)
    return _loaded[name][1]


async def _ask(c, text, new, where, done):
    limit = c.get("timeout", 5)
    if "plugin" in c:
        return await asyncio.wait_for(asyncio.to_thread(_plugin(c["plugin"]), text, where, done), limit)
    async with httpx.AsyncClient(timeout=limit, trust_env=False) as h:
        r = await h.post(c["url"], json={"text": text, "new": new, "where": where, "done": done})
        r.raise_for_status()
        return r.json()


async def run(cs, text, new, where, done=True):
    """The part `new` of `text` after all checks; raises Blocked. A check that fails counts as a refusal unless set otherwise."""
    for c in cs:
        if not c.get(where, True):
            continue
        try:
            r = await _ask(c, text[-8000:], new, where, done)
            act = r["action"]
            if act not in ("allow", "stop", "replace") or act == "replace" and not isinstance(r.get("text"), str):
                raise ValueError("unknown answer")
        except Exception as e:
            print(f"check {c['name']}: {e!r}", flush=True)
            if c.get("on_error", "block") == "block":
                raise Blocked(f"the check \"{c['name']}\" did not work") from None
            continue
        if act == "stop":
            raise Blocked(f"{c['name']}: {str(r.get('reason') or 'not allowed')[:100]}")
        if act == "replace":
            text, new = text[:len(text) - len(new)] + r["text"], r["text"]
    return new


class Answer:
    """Holds back an answer until it was checked."""
    def __init__(self, cs):
        self.cs = [c for c in cs if c.get("output", True)]
        self.every = min([c.get("every", 200) for c in self.cs], default=0)
        self.shown, self.wait = "", ""

    async def feed(self, piece, done=False):
        self.wait += piece
        if not self.wait or not done and len(self.wait) < self.every:
            return ""
        out = await run(self.cs, self.shown + self.wait, self.wait, "output", done)
        self.shown, self.wait = self.shown + out, ""
        return out
