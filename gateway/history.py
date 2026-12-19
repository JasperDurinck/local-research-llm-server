"""What is kept of conversations. Setting "history":

  mode   choice   people choose: normal chats are kept, a temporary chat is never stored (the standard)
         on       every chat is kept; no temporary chats
         off      no chat is kept on the server at all; what is there stays readable until it is deleted
  days   delete chats that nobody used for so many days; 0 = never

"store": false in a request says the same for one call: its text is in no log, and an answer nobody waited for is not kept. For jobs and batches:
the input is erased as soon as its answer is there, and the rest goes after a day.
"""
import time

import accounts as A
import app as G

MODES = ("choice", "on", "off")
SHORT_S = 86400                          # results of jobs and batches with "store": false


def check_settings(h):
    old = A.settings()["history"]
    if not isinstance(h, dict) or set(h) - set(old):
        raise ValueError("history takes mode and days")
    if "mode" in h and h["mode"] not in MODES:
        raise ValueError(f"history: mode must be one of {', '.join(MODES)}")
    if "days" in h and (isinstance(h["days"], bool) or not isinstance(h["days"], int) or not 0 <= h["days"] <= 36500):
        raise ValueError("history: days is a whole number; 0 = until people delete them")
    return {**old, **h}


def mode():
    return A.settings()["history"]["mode"]


def closed():
    """An error response if no chats may be stored here."""
    return G._err(403, "chats are not stored on this server; the admin has switched that off", "history_off") if mode() == "off" else None


def pop(j):
    """Take "store" out of a request. True if nothing of it may be kept."""
    v = j.pop("store", None) if isinstance(j, dict) else None
    return v is False and mode() != "on" or mode() == "off"


def prune():
    if days := A.settings()["history"]["days"]:
        old = time.time() - days * 86400
        for r in A.db().execute("SELECT account, name FROM items WHERE kind='webchat' AND updated<?", (old,)).fetchall():
            G.Web._forget(r["account"], r["name"])
            A.item_delete(r["account"], "webchat", r["name"])
        for r in A.db().execute("SELECT account, id FROM chats WHERE updated<?", (old,)).fetchall():
            A.chat_delete(r["account"], r["id"])
