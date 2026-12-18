"""Filters on their own: .venv/bin/python tests/test_guard.py"""
import random, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gateway"))
import guard as D
fails = 0
def ok(c, m, *i):
    global fails; fails += not c; print(("PASS " if c else "FAIL ") + m, *(i if not c else ()))
red = D.Filter({t: "redact" for t in D.TYPES})
for text, want in [("Mail ann.b+x@uni-gent.be now", "Mail [email] now"), ("call +32 9 264 12 34.", "call [phone]."), ("call 0470/12.34.56 or 0032470123456", "call [phone] or [phone]"),
                   ("IBAN BE68 5390 0754 7034, thanks", "IBAN [iban], thanks"), ("DE89370400440532013000", "[iban]"), ("card 4111 1111 1111 1111!", "card [card]!"), ("at 192.168.1.20:8080", "at [ip]:8080"),
                   ("4111 1111 1111 1111 4111 1111 1111 1111", "[card] [card]"), ("BE68 5390 0754 7034 BE68 5390 0754 7034 +32 9 264 12 34", "[iban] [iban] [phone]"), ("+32 9 264 12 34 4111 1111 1111 1111 ok", "[phone] ok"), ("amex 3782 822463 10005", "amex [card]"), ("12 4111-1111-1111-1111", "12 [card]"), ("key sk-proj-abcdefghij0123456789XYZ", "key [secret]"), ("my llm_" + "a1B2" * 10, "my [secret]"), ("-----BEGIN OPENSSH PRIVATE KEY-----", "[secret]")]: ok(red(text) == want, f"redacts {want}", red(text))
for t in ["AAPL closed at 328.73 on 2026-12-17, up 0.66%", "48271 * 9137 = 441052127", "entry 100, stop 96, size 12500.00", "m/z 1296.6853 and 2465.1989", "version 1.10.0 of 2024.06.01", "P02769 residues 25-607", "1,234,567.89 euro", "order 4111 1111 1111 1112",
          "BE68 5390 0754 7035", "pi 3.14159265358979", "1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16", "2026-12-18 10:45:33", "@handle and a@b", "task-force skeleton", "0.05 0.01 0.001 0.0001"]: ok(red(t) == t, f"leaves alone: {t}", red(t))
w = D.Filter({}, ["project x", "pass*"])
for t, b in [("About Project X?", 1), ("the passwords", 1), ("compass", 0), ("project xy", 0), ("bypass it", 0)]:
    try: w(t); hit = 0
    except D.Blocked as e: hit = 1; ok("assword" not in str(e) and "roject" not in str(e), "the message does not repeat the text")
    ok(hit == b, f"word filter: {t!r} {'blocked' if b else 'passes'}")
g = D.combine({"input": {"email": "block"}, "max_input_chars": 100}, {"input": {"email": "redact", "ip": "redact"}, "max_input_chars": 500}); ok(g["input"] == {"email": "block", "ip": "redact"} and g["max_input_chars"] == 100, "combining keeps the stricter rule", g)
ok(D.combine({}, None, {"input": {}}) is None, "no rules: no guard")
for bad in ({"x": 1}, {"input": {"email": "x"}}, {"input": {"nope": "block"}}, {"words_input": ["*"]}, {"words_input": ["a***b"]}, {"max_input_chars": -1}, {"max_input_chars": True}, []):
    try: D.check(bad); ok(False, f"accepted {bad}")
    except ValueError: ok(True, f"refused {bad}")
ms = [{"role": "user", "content": "I am a@b.be"}, {"role": "assistant", "content": "hi a@b.be"}, {"role": "tool", "content": "c@d.be"}, {"role": "user", "content": [{"type": "text", "text": "e@f.be"}]}]
out = D.clean_messages(D.combine({"input": {"email": "redact"}}), ms); ok("@" not in str(out) and ms[0]["content"] == "I am a@b.be", "every message cleaned, the original untouched", out)
rnd = random.Random(1); pieces = ["plain words here ", "ann@uni.be ", "+32 9 264 12 34 ", "BE68 5390 0754 7034 ", "price 328.73, ", "\n- item ", "4111 1111 1111 1111 ", "sk-abcdefghijklmnop1234567 ", "averyveryverylongword" * 3 + " "]; same = leak = 0
for _ in range(3000):
    t = "".join(rnd.choice(pieces) for _ in range(rnd.randint(1, 25))); s = D.Stream(red); got = []; i = 0
    while i < len(t): n = rnd.randint(1, 12); got.append(s.feed(t[i:i + n])); i += n
    got = "".join(got) + s.end(); same += got == red(t); leak += any(p.strip() in got for p in pieces if "@" in p or "BE68" in p or "4111" in p or "sk-" in p or "+32" in p)
ok(same == 3000 and leak == 0, "streamed in random pieces: same result as at once, nothing leaks", same, leak)
s = D.Stream(D.Filter({}, ["secret plan"])); shown = ""
try:
    for c in "This is fine text that goes on for quite a while before anything bad turns up, long enough to be shown, and then the secret plan appears": shown += s.feed(c)
    s.end(); ok(False, "streamed word not blocked")
except D.Blocked: ok("secret" not in shown and shown.startswith("This is fine"), "a blocked phrase stops the stream before any of it is shown", shown)
t = time.time()
for x in ("a" * 100000, "1 " * 50000, "a@" * 50000, "0" * 100000, "A" * 100000, "1-" * 50000, "eyJ" + "a" * 100000, "a.b-" * 25000, "+32" + " (1)" * 25000, "BE68" + " AAAA" * 20000): red(x); D.Filter({}, ["a*b*c"])(x)
t = time.time() - t; ok(t < 3, f"20 hostile texts of 100,000 characters take {t:.1f} s"); s = D.Stream(red); t = time.time(); [s.feed("ab ") for _ in range(8000)]; t = time.time() - t; ok(t < 3, f"8,000 streamed pieces: {t * 1000 / 8000:.2f} ms each")
print(f"{fails} FAILED" if fails else "ALL PASSED"); sys.exit(bool(fails))
