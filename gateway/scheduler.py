"""Who may use the model next. Pure logic, no I/O (tests/test_scheduler.py).

- One model computes at a time per device: two models on the same cores slow each other ~30x (thread barriers stall).
- A model serves as many requests at once as it has slots; the rest wait here, not inside llama-server.
- Order: priority (0 web chat, 1 API, 2 background), then the account with the fewest running requests, then first come.
- Waiting raises the priority by one step per AGE_S seconds, so nothing waits forever.
- Background work leaves one slot free when a model has more than one.
- When the best waiting request needs another model, no new request starts on the current one, so it gets its turn.
"""
import asyncio, itertools, time
from collections import Counter

AGE_S = 60


class QueueFull(Exception):
    pass


class Scheduler:
    def __init__(self, slots, device=lambda model: "cpu", max_queue=lambda: 100, clock=time.monotonic):
        self.slots, self.device, self.max_queue, self.clock = slots, device, max_queue, clock
        self.running, self.waiting, self._ids = {}, [], itertools.count(1)

    def _key(self, w):
        mine = sum(r["account"] == w["account"] for r in self.running.values())
        return (w["priority"] - (self.clock() - w["since"]) // AGE_S, mine, w["id"])

    def order(self):
        return sorted(self.waiting, key=self._key)

    def _verdict(self, w):
        on_model = 0
        for r in self.running.values():
            if r["model"] == w["model"]:
                on_model += 1
            elif self.device(r["model"]) == self.device(w["model"]):
                return "other model"
        n = max(1, self.slots(w["model"]))
        return "go" if on_model < (n - 1 if w["priority"] >= 2 and n > 1 else n) else "no slot"

    def _grant(self):
        moved = True
        while moved:
            moved, closed = False, set()
            for w in self.order():
                if self.device(w["model"]) in closed:
                    continue
                v = self._verdict(w)
                if v == "go":
                    self.waiting.remove(w)
                    self.running[w["id"]] = w
                    if not w["future"].done():
                        w["future"].set_result(True)
                    moved = True
                    break                                  # the order depends on what runs: sort again
                if v == "other model":
                    closed.add(self.device(w["model"]))    # let the device run empty for it

    async def acquire(self, model, account=None, priority=1):
        """Wait for a slot; returns a ticket for release(). Raises QueueFull."""
        w = {"id": next(self._ids), "model": model, "account": account, "priority": priority, "since": self.clock(),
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

    def release(self, ticket):
        if self.running.pop(ticket, None) is not None:
            self._grant()

    def view(self):
        now, c = self.clock(), Counter(r["model"] for r in self.running.values())
        return {"model": next(iter(c), None), "running": len(self.running), "waiting": len(self.waiting), "by_model": dict(c),
                "queue": [{"position": i + 1, "account": w["account"], "model": w["model"], "priority": w["priority"],
                           "waiting_s": round(now - w["since"], 1)} for i, w in enumerate(self.order())]}
