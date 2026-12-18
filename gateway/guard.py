"""Filters for what goes into and comes out of the model. Pure logic, no I/O (tests/test_guard.py).

A guard is a JSON object:
  input, output     {type: "redact" | "block"} for the types below
  words_input, words_output   phrases that block; case does not matter, * stands for any letters (pass*)
  max_input_chars   longest message text in total
Rules are combined with combine(): the stricter one wins, so a request can add rules but never remove the admin's.

These are pattern filters. They catch well-formed data, not data that is spelled out or disguised. There is no filter by
topic: the 1B-class model we tried as a judge allowed everything, or blocked valid questions.
"""
import re

TYPES = {"email": "email addresses", "phone": "phone numbers", "iban": "bank accounts (IBAN)", "card": "payment card numbers",
         "secret": "API keys, tokens and private keys", "ip": "IP addresses"}
FIELDS = {"input", "output", "words_input", "words_output", "max_input_chars"}
HOLD = 90                         # streamed text held back, so that a match split over chunks is still found

# every pattern is linear: bounded repeats, no nested quantifiers
RX = {
    "email": re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,5}"),
    "secret": re.compile(r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----|\beyJ[\w-]{10,2000}\.[\w-]{10,4000}\.[\w-]{10,2000}"
                         r"|\b(?:sk|pk|rk|llm|ghp|gho|ghs|glpat|hf|xox[abprs]|AKIA|AIza)[-_]?[A-Za-z0-9_-]{16,200}"),
    "iban": re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"),
    "card": re.compile(r"(?<![\d.,])(?:\d{13,19}|\d{4}(?:[ -]\d{2,7}){2,4})(?![\d.,]?\d)"),
    "ip": re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.]?\d)"),
    "phone": re.compile(r"(?<![\w.,+-])(?:\+\d{1,3}|(?<!\d )(?:00\d{1,3}|0\d))(?:[ ./-]?\(?\d{1,4}\)?){2,6}(?![\w]|[.,]\d)"),
}


def _luhn(s):
    d = [int(c) for c in reversed(re.sub(r"\D", "", s))]
    return len(d) >= 13 and sum(x if i % 2 == 0 else x * 2 - 9 * (x > 4) for i, x in enumerate(d)) % 10 == 0


def _iban(s):
    s = s.replace(" ", "")
    return 15 <= len(s) <= 34 and int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


def _real(t, s):
    return _luhn(s) if t == "card" else _iban(s) if t == "iban" else 8 <= len(re.sub(r"\D", "", s)) <= 15 if t == "phone" else True


def _find(t, text):
    """(start, end) of every match. When a number candidate is not valid (check digit, length), shorter ones are tried, because
    a following number may have been read along."""
    if t not in ("card", "iban", "phone"):
        yield from (m.span() for m in RX[t].finditer(text) if _real(t, m.group()))
        return
    pos = 0
    while m := RX[t].search(text, pos):
        s, e = m.span()
        ends = [e] + [i for i in range(e - 1, s + 7, -1) if text[i] in " -./"]
        good = next((x for x in ends if _real(t, text[s:x])), None)
        gap = re.compile(r"[ ./-]").search(text, s, e)
        pos = good or (gap.end() if gap else e)
        if good:
            yield s, good


def _word_rx(w):
    return re.compile(r"(?<!\w)" + r"\w{0,40}".join(re.escape(p) for p in w.split("*")) + r"(?!\w)", re.I)


def check(g):
    """Validate a guard; raises ValueError."""
    if not isinstance(g, dict) or set(g) - FIELDS:
        raise ValueError(f"a guard takes {', '.join(sorted(FIELDS))}")
    for k in ("input", "output"):
        d = g.get(k, {})
        if not isinstance(d, dict) or set(d) - set(TYPES) or not all(v in ("redact", "block") for v in d.values()):
            raise ValueError(f'guard: {k} maps {", ".join(TYPES)} to "redact" or "block"')
    for k in ("words_input", "words_output"):
        w = g.get(k, [])
        if not isinstance(w, list) or len(w) > 500 or not all(isinstance(x, str) and 2 <= len(x.strip()) <= 60 and x.count("*") <= 2 and x.strip("* ") for x in w):
            raise ValueError(f"guard: {k} is a list of at most 500 phrases of 2-60 characters, with at most two *")
    n = g.get("max_input_chars", 0)
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("guard: max_input_chars must be a whole number; 0 = no limit")
    return g


def combine(*gs):
    """All rules together; block beats redact, the smallest size limit wins."""
    out = {"input": {}, "output": {}, "words_input": [], "words_output": [], "max_input_chars": 0}
    for g in gs:
        g = g or {}
        for k in ("input", "output"):
            for t, a in g.get(k, {}).items():
                out[k][t] = "block" if "block" in (a, out[k].get(t)) else a
        for k in ("words_input", "words_output"):
            out[k] += [w.strip() for w in g.get(k, []) if w.strip() not in out[k]]
        n = g.get("max_input_chars") or 0
        out["max_input_chars"] = min(x for x in (n, out["max_input_chars"]) if x) if n or out["max_input_chars"] else 0
    return out if any(out.values()) else None


class Blocked(Exception):
    """str() names the rules, never the text itself."""


class Filter:
    """One direction: rules {type: action} and blocking phrases."""
    def __init__(self, rules, words=()):
        self.rules, self.words = rules, [(w, _word_rx(w)) for w in words]
        self.hold = max([HOLD] + [len(w) + 10 + 40 * w.count("*") for w in words])

    def __bool__(self):
        return bool(self.rules or self.words)

    def _matches(self, text):
        out = []
        for s, e, t in sorted((s, e, t) for t in self.rules for s, e in _find(t, text)):
            if out and s < out[-1][1]:              # overlapping finds: cover all of it, and the blocking rule counts
                s0, e0, t0 = out[-1]
                out[-1] = (s0, max(e, e0), t if self.rules[t] == "block" else t0)
            else:
                out.append((s, e, t))
        return out

    def found(self, text):
        return sorted({t for *_, t in self._matches(text)} | {"word" for _, rx in self.words if rx.search(text)})

    def __call__(self, text):
        """The text with redactions. Raises Blocked."""
        ms = self._matches(text)
        bad = sorted({t for *_, t in ms if self.rules[t] == "block"}) + (["a blocked word"] if any(rx.search(text) for _, rx in self.words) else [])
        if bad:
            raise Blocked(", ".join(TYPES.get(b, b) for b in bad))
        for s, e, t in reversed(ms):
            text = text[:s] + f"[{t}]" + text[e:]
        return text


class Stream:
    """A Filter for text that arrives in pieces: feed() returns what is safe to show, end() the rest. The result is the
    same as for the whole text at once. `ctx` is already shown text, kept because patterns look at what comes before."""
    def __init__(self, f):
        self.f, self.ctx, self.buf = f, "", ""

    def _take(self, last):
        full, off = self.ctx + self.buf, len(self.ctx)
        ms = [m for m in self.f._matches(full) if m[0] >= off]
        bad = sorted({t for *_, t in ms if self.f.rules[t] == "block"}) + (["a blocked word"] if any(rx.search(full) for _, rx in self.f.words) else [])
        if bad:                                  # before anything of it is shown
            raise Blocked(", ".join(TYPES.get(b, b) for b in bad))
        cut = len(full) if last else len(full) - self.f.hold
        endless = len(self.buf) > 4 * self.f.hold
        before = None
        while not last and cut != before and cut > off:
            before = cut
            for s, e, _ in ms:                   # not inside a match, nor before one that may still grow
                if s < cut < e or (e == len(full) and s < cut):
                    cut = s
            while not endless and cut > off and not full[cut - 1].isspace():
                cut -= 1                         # only between words, unless there is no end to the word
        if cut <= off:
            return ""
        out, pos = "", off
        for s, e, t in ms:
            if e <= cut:
                out, pos = out + full[pos:s] + f"[{t}]", e
        out += full[pos:cut]
        self.ctx, self.buf = full[max(0, cut - 60):cut], full[cut:]
        return out

    def feed(self, piece):
        self.buf += piece
        return self._take(False) if len(self.buf) > self.f.hold else ""

    def end(self):
        return self._take(True)


def texts(messages):
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            yield m, None, c
        elif isinstance(c, list):
            for p in c:
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    yield m, p, p["text"]


def clean_messages(g, messages):
    """Messages after the input rules, as new objects. The same text always gives the same result, so the prompt cache still
    works. Blocking rules look at what people wrote; text from the model, from tools and old answers is only redacted."""
    if g["max_input_chars"] and sum(len(t) for *_, t in texts(messages)) > g["max_input_chars"]:
        raise Blocked(f"longer than {g['max_input_chars']} characters")
    full, soft = Filter(g["input"], g["words_input"]), Filter({t: "redact" for t in g["input"]})
    out = []
    for m in messages:
        f = full if m.get("role") not in ("assistant", "tool") else soft
        c = m.get("content")
        if isinstance(c, str):
            m = {**m, "content": f(c)}
        elif isinstance(c, list):
            m = {**m, "content": [{**p, "text": f(p["text"])} if isinstance(p, dict) and isinstance(p.get("text"), str) else p for p in c]}
        if isinstance(m.get("reasoning_content"), str):
            m = {**m, "reasoning_content": soft(m["reasoning_content"])}
        out.append(m)
    return out
