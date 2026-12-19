"""What an account may do: general settings, then its tier, then its own limits, then the limit it set for itself.

A tier is a named set of rules the admin gives to accounts by trust, for example new, member, trusted. A field that a tier leaves out
follows the general settings, so with the single tier "member" = {} nothing changes.
"""
import re

import accounts as A
import tools as T

NAME = re.compile(r"^[a-z][a-z0-9_-]{0,29}$")
ORDER = {"first": -1, "normal": 0, "last": 1}
FIELDS = {"models": "models it may use", "max_requests": "requests at the same time", "tokens_per_day": "tokens per day; 0 = no limit",
          "max_queued_jobs": "unfinished background jobs; 0 = none allowed", "max_keep_alive_min": "longest keep-alive in minutes", "priority": "first, normal or last in the queue",
          "tools": "built-in tools and sets it may use", "bookings": "no, ask (an admin approves) or auto", "own_tools": "may register its own API as tools", "agents": "depth, calls and tokens for agents that call agents",
          "media": "files and speech it may use: documents, images, transcribe, speak; leave out = all that is switched on",
          "talks": "true or false: may send messages to other people, if that is switched on",
          "cli": "areas of the page Command line; [] = no such page"}
AGENTS = {"depth": (0, 5), "calls": (0, 100), "tokens": (0, 10_000_000)}


def check_rules(r, models):
    """Validate the rules of one tier (or an account's own limits)."""
    if not isinstance(r, dict) or set(r) - set(FIELDS):
        raise ValueError(f"a tier takes {', '.join(FIELDS)}")
    for k, hi in (("max_requests", 10000), ("tokens_per_day", 10**12), ("max_queued_jobs", 100000), ("max_keep_alive_min", 100000)):
        if k in r and (isinstance(r[k], bool) or not isinstance(r[k], int) or not (1 if k == "max_requests" else 0) <= r[k] <= hi):
            raise ValueError(f"{k} must be a whole number up to {hi}")
    if "models" in r and not (isinstance(r["models"], list) and all(isinstance(m, str) and (models is None or m in models) for m in r["models"])):
        raise ValueError("models must be a list of known models")
    if "priority" in r and r["priority"] not in ORDER:
        raise ValueError("priority must be first, normal or last")
    if "bookings" in r and r["bookings"] not in ("no", "ask", "auto"):
        raise ValueError("bookings must be no, ask or auto")
    if "own_tools" in r and not isinstance(r["own_tools"], bool):
        raise ValueError("own_tools must be true or false")
    if "tools" in r and not (isinstance(r["tools"], list) and all(t in T.TOOLS or t in T.SETS for t in r["tools"])):
        raise ValueError(f"tools must be a list of: {', '.join(T.SETS)}, {', '.join(T.TOOLS)}")
    if "media" in r and not (isinstance(r["media"], list) and all(x in ("documents", "images", "transcribe", "speak") for x in r["media"])):
        raise ValueError("media must be a list of documents, images, transcribe, speak")
    if "talks" in r and not isinstance(r["talks"], bool):
        raise ValueError("talks must be true or false")
    if "cli" in r:
        import cli
        cli.check_areas(r["cli"])
    if "agents" in r:
        a = r["agents"]
        if not isinstance(a, dict) or set(a) - set(AGENTS) or any(isinstance(v, bool) or not isinstance(v, int) or not AGENTS[k][0] <= v <= AGENTS[k][1] for k, v in a.items()):
            raise ValueError("agents takes depth (0-5), calls (0-100) and tokens")
    return r


def check_tiers(tiers, models):
    if not isinstance(tiers, dict) or not 1 <= len(tiers) <= 20 or not all(isinstance(n, str) and NAME.match(n) for n in tiers):
        raise ValueError("tiers maps 1 to 20 names (a-z, 0-9, _ -) to rules")
    for n, r in tiers.items():
        try:
            check_rules(r, models)
        except ValueError as e:
            raise ValueError(f"tier {n}: {e}") from None
    return tiers


def of(acc):
    """The rules that hold for this account now."""
    s = A.settings()
    if acc["role"] == "admin":
        p = {"models": None, "max_requests": 0, "tokens_per_day": 0, "max_queued_jobs": s["max_queued_jobs"], "max_keep_alive_min": None, "priority": "normal", "tools": None, "bookings": "auto",
             "own_tools": True, "talks": True, "cli": s["cli"]["areas"], "agents": {**s["agents"], "depth": max(s["agents"]["depth"], 1)}, "tier": None}
        own = {k: v for k, v in (acc.get("limits") or {}).items() if k == "tokens_per_day"}
    else:
        tiers = s["tiers"]
        tier = acc.get("tier") if acc.get("tier") in tiers else s["default_tier"]
        r = tiers.get(tier, {})
        p = {"models": s["allowed_models"], "max_requests": s["max_requests"], "tokens_per_day": s["tokens_per_day"], "max_queued_jobs": s["max_queued_jobs"],
             "max_keep_alive_min": s["max_keep_alive_min"], "priority": "normal", "tools": None, "bookings": "ask", "own_tools": True, "talks": True, "cli": s["cli"]["areas"], **{k: v for k, v in r.items() if k != "agents"},
             "agents": {**s["agents"], **r.get("agents", {})}, "tier": tier}
        own = {k: v for k, v in (acc.get("limits") or {}).items() if k in FIELDS and (v not in (None, []) or k in ("media", "cli") and v == [])}
    p.update(own)
    mine = acc.get("self_limit") or 0                       # what people set for themselves can only be stricter
    if mine:
        p["tokens_per_day"] = min(mine, p["tokens_per_day"] or mine)
    return p


def may_use(p, tool):
    """Is this built-in tool allowed?"""
    t = T.TOOLS.get(tool)
    return t is None or p["tools"] is None or tool in p["tools"] or t["set"] in p["tools"]
