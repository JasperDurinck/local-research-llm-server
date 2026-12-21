"""Making a conversation shorter.

  trim     no model needed: drops old thinking, shortens old tool results, then leaves out the oldest messages
  summary  the model sums up the older messages; the newest stay as they are. The request for the summary is put at the end
           of the conversation, so what is already in the prompt cache is not read again.
"""
import json, re

from starlette.routing import Route

import accounts as A
import admin as Adm
import app as G
import context as Ctx
import projects as P

ASK = ("Sum up our conversation so far, so that you can continue it from the summary alone. Keep every fact, number, name, decision, "
       "preference and open question. Write short notes, at most 250 words. No introduction, no advice, and do not answer anything again.")
HEAD = "Summary of the earlier conversation:\n"
AUTO_AT = 0.75                    # auto_compact: from this share of the context


def _turns(messages):
    """[system messages], [[user, ..., answer], ...]: a turn is never cut, so tool calls keep their results."""
    sys_ = [m for m in messages if m.get("role") == "system"]
    turns = []
    for m in messages:
        if m.get("role") == "system":
            continue
        if m.get("role") == "user" or not turns:
            turns.append([])
        turns[-1].append(m)
    return sys_, turns


def size(messages):
    """Rough token count without the model: 3 characters per token, on the safe side for English."""
    return sum(len(json.dumps(m, ensure_ascii=False)) for m in messages) // 3


def trim(messages, target, keep=1):
    """Shorten to about `target` tokens; the system prompt and the last `keep` turns always stay."""
    sys_, turns = _turns(messages)
    old, new = turns[:-keep] if keep else turns, turns[-keep:] if keep else []
    def light(m):
        m = {k: v for k, v in m.items() if k != "reasoning_content"}
        return {**m, "content": m["content"][:200] + " ...(shortened)"} if m.get("role") == "tool" and len(m.get("content") or "") > 220 else m
    flat, long = lambda ts: [m for t in ts for m in t], lambda ms: sum(len(json.dumps(m, ensure_ascii=False)) for m in ms)
    rest = long(sys_) + long(flat(new))
    each = [long(t) for t in old]                 # measured once: a long conversation must not keep the server from its other work
    if (rest + sum(each)) // 3 > target:
        old = [[light(m) for m in t] for t in old]
        each = [long(t) for t in old]
    total, at = rest + sum(each), 0
    while at < len(old) and total // 3 > target:
        total -= each[at]
        at += 1
    return sys_ + flat(old[at:]) + flat(new)


def with_summary(sys_, summary):
    base = "\n\n".join(m["content"] for m in sys_ if isinstance(m.get("content"), str) and m["content"])
    return {"role": "system", "content": (base + "\n\n" if base else "") + HEAD + summary}


def missing_numbers(old, summary):
    """Numbers people wrote that the summary lacks: a cheap check on what got lost."""
    num = lambda s: {x.replace(",", "").rstrip(".") for x in re.findall(r"(?<!\w)\d[\d.,]*", s)}
    return sorted(num(" ".join(m["content"] for m in old if m.get("role") == "user" and isinstance(m.get("content"), str))) - num(summary))[:50]


def keep_numbers(old, summary):
    """Add the sentences with numbers the summary lost, word for word. Returns (summary, numbers still missing)."""
    lost, add = set(missing_numbers(old, summary)), []
    for m in old:
        for sent in re.split(r"(?<=[.!?])\s+|\n", m["content"]) if m.get("role") == "user" and isinstance(m.get("content"), str) else ():
            if lost & set(missing_numbers([{"role": "user", "content": sent}], "")) and len(sent) < 400 and sum(map(len, add)) < 1500:
                add.append(sent.strip())
                lost -= set(missing_numbers([{"role": "user", "content": sent}], ""))
    return summary + ("\n\nThe user also said: " + " ".join(f'"{s}"' for s in add) if add else ""), sorted(lost)


async def _ask(acc, model, messages, names, cid):
    r, e = await G._agent_collect(G._agent(acc, "/v1/compact", {"messages": messages, "temperature": 0, "max_tokens": 600,
                                                               "chat_template_kwargs": {"enable_thinking": False}}, names, model, None, cid))
    if e:
        return None, G._err_dict(e)
    if r["finish_reason"] == "cancelled":
        return None, G._err(499, "cancelled", "cancelled")
    return r["content"].strip(), None


async def summarise(acc, model, messages, limit, names=(), cid=None):
    """Summary of `messages` (with their system prompt). Returns (text, None) or (None, error response)."""
    if size(messages) < limit * 0.8:
        return await _ask(acc, model, messages + [{"role": "user", "content": ASK}], names, cid)
    # too long to read at once: part by part, carrying the summary along
    parts, cur, room = [], "", int(limit * 1.5)                # characters: about half of the context
    for m in messages:
        t = f"{m.get('role')}: {m.get('content') or ''}\n"
        while t:
            cur, t = cur + t[:room - len(cur)], t[room - len(cur):]
            if len(cur) >= room:
                parts.append(cur); cur = ""
    parts += [cur] if cur else []
    text = ""
    for p in parts:
        text, e = await _ask(acc, model, [{"role": "user", "content": (f"Notes so far:\n{text}\n\n" if text else "") + "Next part of a conversation:\n" + p
                                           + "\n\nUpdate the notes. " + ASK}], [], cid)
        if e:
            return None, e
    return text, None


SAVE = ("The older part of this conversation is about to be removed. Is there something in it that the user said, that will still matter in a later conversation, and that is not in your memory yet? "
        "Save it now with the tool remember, one call for each thing, at most three. If there is nothing, answer: nothing.")


async def save_first(acc, model, messages, limit, cid=None):
    """Before an agent's conversation is shortened: one chance to remember what matters. Returns ([what was saved], None) or (None, error response)."""
    if size(messages) >= limit * 0.8:        # too long to read at once: the newest part counts most
        messages = trim(messages, int(limit * 0.6))
    r, e = await G._agent_collect(G._agent(acc, "/v1/compact", {"messages": messages + [{"role": "user", "content": SAVE}], "temperature": 0, "max_tokens": 400,
                                                               "chat_template_kwargs": {"enable_thinking": False}}, ["remember"], model, None, cid))
    if e:
        return None, G._err_dict(e)
    if r["finish_reason"] == "cancelled":
        return None, G._err(499, "cancelled", "cancelled")
    return [x["result"]["remembered"] for x in r["tool_runs"] if isinstance(x["result"], dict) and x["result"].get("remembered")], None


def _args(j):
    keep = j.get("keep", 2)
    if isinstance(keep, bool) or not isinstance(keep, int) or not 0 <= keep <= 100:
        raise ValueError('"keep" is the number of newest exchanges to leave as they are: 0 to 100')
    if j.get("method", "summary") not in ("summary", "trim"):
        raise ValueError('"method" must be "summary" or "trim"')
    return keep, j.get("method", "summary")


@Adm.handler(admin=False)
async def compact(request, acc, j):
    """POST /v1/compact {"messages", "keep"?: 2, "method"?: "summary" | "trim", "max_tokens_after"?, "model"?, "use_tools"?}: a shorter
    list of messages to go on with. Pass the same use_tools as in the conversation, so its cached part is recognised."""
    msgs, (keep, method) = j.get("messages"), _args(j)
    if G.Hist.pop(j):                        # a temporary chat
        acc = {**acc, "nostore": True}
    if j.get("agent"):                       # shortening a chat with an agent: it keeps its instructions, tools and memory
        e = {k: j[k] for k in ("agent", "messages", "model", "memory", "memory_until") if k in j}
        try:
            acc = G.Ag.enter(acc, e)
        except ValueError as ex:
            return G._err(400, str(ex), "bad_request")
        msgs, j = e.get("messages"), {**j, **e}
    if not isinstance(msgs, list) or not msgs or not all(isinstance(m, dict) for m in msgs):
        raise ValueError('"messages" is required')
    msgs = await G.Media.resolve(acc, msgs, see=False)         # pictures cannot be summed up: only their name stays
    want, e = G._pick(acc, j.get("model"))
    if e:
        return e
    limit = Ctx._ctx_limit(want or G._primary() or G._config()["MODEL"])
    sys_, turns = _turns(msgs)
    if method == "trim":
        t = j.get("max_tokens_after", limit // 2)
        if isinstance(t, bool) or not isinstance(t, int) or t < 1:
            raise ValueError('"max_tokens_after" must be a whole number')
        out = trim(msgs, t, max(1, keep))
        return {"messages": out, "removed": len(msgs) - len(out), "estimated_tokens": {"before": size(msgs), "after": size(out)}}
    old, new = sum(turns[:len(turns) - keep], []), sum(turns[len(turns) - keep:], []) if keep else []
    if not old:
        return {"messages": msgs, "removed": 0, "summary": None, "estimated_tokens": {"before": size(msgs), "after": size(msgs)}}
    names, saved = G._tool_names(j.get("use_tools"), msgs, acc), []
    if acc.get("memory"):
        saved, e = await save_first(acc, want, sys_ + old, limit, request.headers.get("x-client-id"))
        if e:
            return e
        names = []                           # the summary itself needs no tools
    text, e = await summarise(acc, want, sys_ + old, limit, names, request.headers.get("x-client-id"))
    if e:
        return e
    text, lost = keep_numbers(old, text)
    out = [with_summary(sys_, text)] + new
    return {"messages": out, "removed": len(old), "summary": text, "missing_numbers": lost, **({"remembered": saved} if acc.get("memory") else {}),
            "estimated_tokens": {"before": size(msgs), "after": size(out)}}


async def compact_chat(acc, chat, keep, cid=None, opts=None):
    """Sum up the older part of a stored chat. The messages stay stored and visible, but the model no longer gets them.
    The caller holds the chat's lock. Returns (result, None) or (None, error response)."""
    ms = [m for m in A.messages(chat["id"]) if not (m["meta"] or {}).get("compacted")]
    users = [i for i, m in enumerate(ms) if m["role"] == "user"]
    cut = users[-keep] if keep and len(users) >= keep else 0 if keep else len(ms)
    old = ms[:cut]
    if not old:
        return {"compacted": 0, "summary": chat["settings"].get("summary")}, None
    want, e = G._pick(acc, chat.get("model"))
    if e:
        return None, e
    limit = Ctx._ctx_limit(want or G._primary() or G._config()["MODEL"])
    hist = G._history(chat, old)
    text, e = await summarise(acc, want, hist, limit, G._tool_names((opts or chat["settings"]).get("use_tools"), hist, acc), cid)
    if e:
        return None, e
    text, lost = keep_numbers(old, text)
    for m in old:
        A.update_message(m["id"], m["content"], m["reasoning"], {**(m["meta"] or {}), "compacted": True})
    A.chat_update(acc["name"], chat["id"], settings={**chat["settings"], "summary": text})
    return {"compacted": len(old), "summary": text, "missing_numbers": lost}, None


def nearly_full(chat, msgs, model):
    """From the token counts of the last answer, so it costs nothing."""
    t = next((m["meta"]["tokens"] for m in reversed(msgs) if m["role"] == "assistant" and (m["meta"] or {}).get("tokens")), None)
    return bool(t) and sum(t.get(k) or 0 for k in ("cached", "new", "output")) > AUTO_AT * Ctx._ctx_limit(model)


async def fit(acc, j, want):
    """"fit": "trim" in a chat request: if the conversation is too long for the model, leave out the oldest part."""
    how = j.pop("fit", None)
    if how in (None, "error"):
        return
    if how != "trim":
        raise ValueError('"fit" must be "trim" or "error"; to sum up instead, use POST /v1/compact')
    if isinstance(j.get("messages"), list):
        room = Ctx._ctx_limit(want or G._primary() or G._config()["MODEL"]) - min(int(j.get("max_tokens") or 1024), 4096)
        if size(j["messages"]) > room:
            j["messages"] = trim(j["messages"], max(room, 256))


routes = [Route("/v1/compact", compact, methods=["POST"])]
