"""Low-level context control: count tokens, edit, insert, remove or clear messages of a stored chat; and the web page's
own conversations. Everything is looked up by account, so nobody reaches another account's data.

Editing early messages makes the model read everything after the change again; the part before it stays cached.
"""
import json, re

import httpx
from starlette.responses import JSONResponse
from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import projects as P

TOOLS = {"tokenize": "/tokenize", "detokenize": "/detokenize", "apply-template": "/apply-template"}


async def _backend(acc, model, path, body):
    """Call a small helper endpoint of the model server (loads the model if needed)."""
    want, e = G._pick(acc, model)
    if e:
        return None, e
    rid = G._begin("/v1" + path, False, None, acc["name"])
    name, e = await G._acquire(rid, want)
    if e:
        return None, e
    status = 499
    try:
        r = await G.client.post(G._rurl(rid) + path, json=body, headers={"Authorization": f"Bearer {G.BKEY}"}, timeout=60)
        status = r.status_code
        return ({**r.json(), "model": name}, None) if status == 200 else (None, G._err(400, r.text[:300], "backend"))
    except httpx.HTTPError as ex:
        status = 503
        return None, G._err(503, f"model server: {ex!r}", "backend")
    finally:
        G._finish(rid, status)


def _ctx_limit(model):
    return int(G._models()[model].get("ctx_per_slot") or G._cfg_float("CTX_PER_SLOT", 8192))


async def count(acc, model, messages):
    t, e = await _backend(acc, model, "/apply-template", {"messages": messages})
    if e:
        return None, e
    n, e = await _backend(acc, t["model"], "/tokenize", {"content": t["prompt"], "add_special": False, "parse_special": True})
    if e:
        return None, e
    lim = _ctx_limit(t["model"])
    return {"model": t["model"], "tokens": len(n["tokens"]), "limit": lim, "left": lim - len(n["tokens"])}, None


@Adm.handler(admin=False)
async def helper(request, acc, j):
    """POST /v1/tokenize {"content"}, /v1/detokenize {"tokens"}, /v1/apply-template {"messages"}: what the model really sees."""
    j = dict(j)
    r, e = await _backend(acc, j.pop("model", None), TOOLS[request.url.path.rsplit("/", 1)[1]], j)
    return e or r


@Adm.handler(admin=False)
async def context(request, acc, j):
    """POST /v1/context {"messages", "model"?, "profile"?}: tokens used and left, without running the model."""
    j = P.expand(acc, dict(j))
    if not isinstance(j.get("messages"), list) or not j["messages"]:
        raise ValueError('"messages" is required')
    r, e = await count(acc, j.get("model"), j["messages"])
    return e or r


@Adm.handler(admin=False)
async def chat_context(request, acc, j):
    """GET /v1/chats/{cid}/context: size of the stored conversation."""
    chat = A.chat_get(acc["name"], request.path_params["cid"])
    if chat is None:
        return G._err(404, "no such chat", "not_found")
    hist = G._history(chat, A.messages(chat["id"]))
    if not hist:
        return {"tokens": 0, "limit": None, "left": None, "messages": 0}
    r, e = await count(acc, chat.get("model"), hist)
    return e or {**r, "messages": len(hist)}


@Adm.handler(admin=False)
async def message(request, acc, j):
    """PATCH {"content"} or DELETE one message of a stored chat."""
    cid, mid = request.path_params["cid"], request.path_params["mid"]
    if A.chat_get(acc["name"], cid) is None:
        return G._err(404, "no such chat", "not_found")
    async with G.chat_locks[cid]:
        m = next((m for m in A.messages(cid) if m["id"] == mid), None)
        if m is None:
            return G._err(404, "no such message in this chat", "not_found")
        if request.method == "DELETE":
            A.delete_message(mid)
            return {"deleted": mid}
        if not isinstance(j.get("content"), str) or not j["content"]:
            raise ValueError('"content" (a non-empty string) is required')
        meta = {k: v for k, v in (m["meta"] or {}).items() if k not in ("tool_runs", "tool_messages")} | {"edited": True}
        A.update_message(mid, j["content"], None, meta)          # an edited answer no longer has its old reasoning or tool calls
        return {"id": mid, "role": m["role"], "content": j["content"]}


@Adm.handler(admin=False)
async def history(request, acc, j):
    """PUT /v1/chats/{cid}/messages {"messages": [{"role", "content"}]}: replace the whole history; [] clears it."""
    cid, ms = request.path_params["cid"], j.get("messages")
    if A.chat_get(acc["name"], cid) is None:
        return G._err(404, "no such chat", "not_found")
    if not isinstance(ms, list) or not all(isinstance(m, dict) and set(m) == {"role", "content"} and m["role"] in ("user", "assistant")
                                           and isinstance(m["content"], str) for m in ms):
        raise ValueError('"messages" must be a list of {"role": "user" or "assistant", "content": text}')
    async with G.chat_locks[cid]:
        for m in A.messages(cid):
            A.delete_message(m["id"])
        return {"messages": [{"id": A.add_message(cid, m["role"], m["content"]), **m} for m in ms]}


# ---------- conversations of the web page: one JSON document each, per account ----------
@Adm.handler(admin=False)
async def webchats(request, acc, j):
    return {"chats": sorted(A.items(acc["name"], "webchat").values(), key=lambda c: -(c.get("updated") or 0))}


@Adm.handler(admin=False)
async def webchat(request, acc, j):
    wid = request.path_params["wid"]
    if request.method == "DELETE":
        return {"deleted": A.item_delete(acc["name"], "webchat", wid)}
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", wid) or len(json.dumps(j)) > 5_000_000 or not isinstance(j.get("messages"), list):
        raise ValueError("not a conversation, or larger than 5 MB")
    A.item_put(acc["name"], "webchat", wid, {**j, "id": wid})
    return {"saved": wid}


routes = [
    *[Route("/v1/" + t, helper, methods=["POST"]) for t in TOOLS],
    Route("/v1/context", context, methods=["POST"]), Route("/v1/chats/{cid}/context", chat_context),
    Route("/v1/chats/{cid}/messages/{mid:int}", message, methods=["PATCH", "DELETE"]),
    Route("/v1/chats/{cid}/messages", history, methods=["PUT"]),
    Route("/v1/webchats", webchats), Route("/v1/webchats/{wid}", webchat, methods=["PUT", "DELETE"]),
]
