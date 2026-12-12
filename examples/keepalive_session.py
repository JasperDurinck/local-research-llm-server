"""Hold the model in memory for a working session (openai package; run with the SSH tunnel open).

The server unloads the model after IDLE_UNLOAD_MIN minutes (default 5) without requests, and the next call then
waits ~15 s for the reload. Two ways to avoid that during a session:

  1. per request: the extra field `keep_alive` (minutes) extends the hold to at least that long after the call;
  2. explicitly:  POST /admin/keepalive {"minutes": 60}   (-1 = until changed, 0 = back to the idle rule).
"""
import json, os, urllib.request
from pathlib import Path
from openai import OpenAI

key = os.environ.get("LOCAL_LLM_KEY") or (Path.home() / ".config/local-llm/key").read_text().strip()
root = os.environ.get("LOCAL_LLM_ROOT", "http://localhost:8080")
client = OpenAI(base_url=root + "/v1", api_key=key)


def admin(path, body=None):
    req = urllib.request.Request(root + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                                 method="POST" if body is not None else "GET")
    return json.load(urllib.request.urlopen(req, timeout=300))


# way 1: every call asks for 30 more minutes
r = client.chat.completions.create(
    model="qwen3.5-4b", max_tokens=16, messages=[{"role": "user", "content": "Reply with exactly: pong"}],
    extra_body={"keep_alive": 30, "chat_template_kwargs": {"enable_thinking": False}})
print(r.choices[0].message.content, "|", admin("/admin/state")["keep_alive"])

# way 2: hold for the session, release at the end
s = admin("/admin/keepalive", {"minutes": 60})
print("state:", s["state"], "| model:", s["model"], "| keep-alive:", s["keep_alive"]["mode"], s["keep_alive"]["remaining_s"], "s")
# ... the session's calls go here ...
admin("/admin/keepalive", {"minutes": 0})      # back to the idle rule (unloads after IDLE_UNLOAD_MIN idle minutes)
# admin("/admin/unload", {})                   # or free the RAM right away
print("released:", admin("/admin/state")["keep_alive"]["mode"])
