"""Who may use the model next. Pure logic, no I/O (tests/test_scheduler.py).

- A model runs as one or more copies (instances), each on a set of cores. One copy computes at a time per core set: two on the same cores
  slow each other ~30x (thread barriers stall).
- A copy serves as many requests at once as it has slots; the rest wait here, not inside llama-server.
- A conversation goes back to the copy it was on, if that has a free slot: its text is in that copy's cache.
- Order: priority (0 web chat, 1 API, 2 background), then the account with the fewest running requests, then first come.
- Waiting raises the priority by one step per AGE_S seconds, so nothing waits forever.
- Background work leaves one slot free when a model has more than one.
- When the best waiting request needs another model, no new request starts on the current one, so it gets its turn.
"""
import asyncio, itertools, time
from collections import Counter, OrderedDict

AGE_S = 60


class QueueFull(Exception):
    pass


class Scheduler:
    def __init__(self, instances, max_queue=lambda: 100, clock=time.monotonic, held=lambda w, running: 0):
        """instances(model) -> [{"id", "slots", "group"}]; group = the core set."""
        self.instances, self.max_queue, self.clock = instances, max_queue, clock
        self.held = held                                   # slots booked by others: a number, or None = wait for the booking to end
        self.sticky = OrderedDict()                        # conversation -> instance id
        self.running, self.waiting, self._ids = {}, [], itertools.count(1)

    def _key(self, w):
        mine = sum(r["account"] == w["account"] for r in self.running.values())
        return (w["priority"] - (self.clock() - w["since"]) // AGE_S, mine, w["id"])

    def order(self):
        return sorted(self.waiting, key=self._key)

    def _verdict(self, w, closed=frozenset()):
        """(instance to use or None, core sets that are busy with another instance)"""
        ins = self.instances(w["model"])
        load, owner = Counter(r["inst"] for r in self.running.values()), {r["group"]: r["inst"] for r in self.running.values()}
        taken = {i["group"] for i in ins if owner.get(i["group"], i["id"]) != i["id"]}
        free = [i for i in ins if i["group"] not in taken | closed and load[i["id"]] < i["slots"]]
        total = sum(max(1, i["slots"]) for i in ins)
        held = self.held(w, self.running.values())
        if held is None or held and sum(load[i["id"]] for i in ins) >= total - held:
            return None, set()
        if w["priority"] >= 2 and total > 1 and sum(load[i["id"]] for i in ins) >= total - 1:
            return None, set()                             # the last slot stays free of background work
        if not free:
            return None, taken
        home = self.sticky.get(w["sticky"]) if w["sticky"] else None
        return next((i for i in free if i["id"] == home), None) or min(free, key=lambda i: load[i["id"]]), set()

    def _grant(self):
        moved = True
        while moved:
            moved, closed = False, set()
            for w in self.order():
                inst, taken = self._verdict(w, closed)
                if inst:
                    self.waiting.remove(w)
                    w.update(inst=inst["id"], group=inst["group"])
                    if w["sticky"]:
                        self.sticky[w["sticky"]] = inst["id"]
                        self.sticky.move_to_end(w["sticky"])
                        if len(self.sticky) > 5000:
                            self.sticky.popitem(last=False)
                    self.running[w["id"]] = w
                    if not w["future"].done():
                        w["future"].set_result(True)
                    moved = True
                    break                                  # the order depends on what runs: sort again
                closed |= taken                            # let those cores run empty for it

    async def acquire(self, model, account=None, priority=1, sticky=None):
        """Wait for a slot; returns a ticket for release(). Raises QueueFull."""
        w = {"id": next(self._ids), "model": model, "account": account, "priority": priority, "sticky": sticky, "since": self.clock(),
             "future": asyncio.get_running_loop().create_future()}
        self.waiting.append(w)
        self._grant()
        if not w["future"].done() and len(self.waiting) > self.max_queue():
            self.waiting.remove(w)
            raise QueueFull(f"{len(self.waiting)} requests are waiting already; try again later or queue a background job")
        try:
            await w["future"]
        except BaseException:
            if w["id"] in self.running:
                self.release(w["id"])                      # granted at the moment the client went away
            else:
                self.waiting.remove(w)
                self._grant()
            raise
        return w["id"]

    def inst(self, ticket):
        return self.running[ticket]["inst"]

    def release(self, ticket):
        if self.running.pop(ticket, None) is not None:
            self._grant()

    def view(self):
        now, c = self.clock(), Counter(r["model"] for r in self.running.values())
        return {"model": next(iter(c), None), "running": len(self.running), "waiting": len(self.waiting), "by_model": dict(c),
                "queue": [{"position": i + 1, "account": w["account"], "model": w["model"], "priority": w["priority"],
                           "waiting_s": round(now - w["since"], 1)} for i, w in enumerate(self.order())]}
