"""Tests for gateway/tools.py without the model: .venv/bin/python bench/test_tools.py [--web]"""
import asyncio, math, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gateway"))
import tools as T
fails = 0
def run(n, **a): return asyncio.run(T.run(n, a))
def ok(c, msg):
    global fails; fails += not c; print(("PASS " if c else "FAIL ") + msg)
calc = lambda e: run("calculator", expression=e)
for e, want in [("48271*9137 + 0.17*88213", 441067123.21), ("0.1+0.2", 0.3), ("2^10", 1024), ("-3**2", -9), ("comb(52,5)", 2598960),
                ("sqrt(2)", math.sqrt(2)), ("normcdf(1.96)", 0.9750021048517795), ("17 % 5", 2), ("round(2.675,2)", 2.68), ("10**400/10**399", 10)]:
    r = calc(e); ok("result" in r and math.isclose(r["result"], want, rel_tol=1e-11), f"{e} = {r}")
ok("e+400" in str(calc("10**400")["result"]), "huge integers are shortened")
ok("exact_fraction" not in calc("0.1+0.2"), "no fraction for terminating decimals")
ok(calc("(7/6)**6")["exact_fraction"] == "117649/46656", "exact fraction")
t = time.time()
for e in ["9**9**9", "9**9**9**9", "factorial(10**9)", "__import__('os').system('id')", "(1).__class__", "1/0", "1,234*2", "x+1", "[1]*9**9", "(-8)**0.5",
          "comb(1000,500)**1000", "(" * 400 + "1" + ")" * 400, "2**0.5**-9999"]:
    r = calc(e); ok("error" in r, f"refused {e[:32]!r}: {str(r)[:90]}")
ok(time.time() - t < 1, "hostile expressions all end quickly")
ok(abs(run("convert_units", value=90, from_unit="lbs", to_unit="kg")["result"] - 40.8233133) < 1e-6, "90 lbs in kg")
ok(abs(run("convert_units", value="98.6", from_unit="F", to_unit="C")["result"] - 37) < 1e-9, "98.6 F in C, number sent as string")
ok("error" in run("convert_units", value=1, from_unit="kg", to_unit="m"), "kg to m refused")
r = run("list_statistics", numbers=[2, 4, 4, 4, 5, 5, 7, 9]); ok(r["mean"] == 5 and abs(r["sample_sd"] - 2.13808993529) < 1e-9, "statistics")
r = run("date_calc", start="2026-12-18", end="2027-01-04"); ok(r["days"] == 17 and r["weekdays_mon_fri"] == 11, f"dates {r}")
ok("2026-12-31" in run("date_calc", start="2026-12-18", add_days=13)["result"], "add days")
ok(run("compound_growth", principal=1000, annual_rate_percent=5, years=10)["future_value"] == 1628.89, "compound growth")
ok(run("compound_growth", principal=0, annual_rate_percent=6, years=1, periods_per_year=12, contribution=100)["future_value"] == 1233.56, "monthly contributions")
r = run("position_size", account=50000, risk_percent=1, entry=100, stop=96, target=112); ok(r["units"] == 125 and r["reward_risk"] == 3, "position size long")
r = run("position_size", account=50000, risk_percent=1, entry=100, stop=104, target=92); ok(r["side"] == "short" and r["reward_risk"] == 2, "position size short")
c = run("option_price", kind="call", spot=100, strike=100, days=365, vol_percent=20, rate_percent=5)
p = run("option_price", kind="put", spot=100, strike=100, days=365, vol_percent=20, rate_percent=5)
ok(abs(c["price"] - 10.4506) < 1e-4 and abs(p["price"] - 5.57353) < 1e-4 and abs(c["theta_per_day"] + 6.41403 / 365) < 1e-5, f"Black-Scholes textbook case {c}")
ok("error" in run("calculator") and "error" in run("nope") and "error" in run("calculator", expression="1", x=2), "bad calls give errors")
for q, want in [("What is Apple stock trading at?", "stock_quote"), ("How many euros is 250 dollars?", "convert_currency"), ("will it rain in Ghent tomorrow", "weather"),
                ("convert 90 lbs to kg", "convert_units"), ("price a call option with strike 100", "option_price"), ("who founded Genentech", "wikipedia"),
                ("what day is it today", "current_time"), ("standard deviation of 3 4 5", "list_statistics"), ("bitcoin price", "crypto_price"), ("What time is it?", "current_time"), ("Who was Rosalind Franklin?", "wikipedia"), ("How many kg is 187 lbs?", "convert_units"), ("average of 4, 8 and 15", "list_statistics"),
                ("how many shares if I risk 1% with a stop at 96", "position_size"), ("how many days until 2027-03-01", "date_calc")]:
    s = T.select("auto", [q]); ok(want in s, f"auto: {q!r} -> {s}")
for q in ("test", "Hello! Who are you?", "Explain MALDI-TOF in two sentences", "Write a short mail to cancel the meeting of 18/12/2026", "What is ESI?", "Summarise chapter 2 for me", "How does a transformer model work?", "Explain the price of anarchy", "What is the best time to plant tomatoes?",
          "Can you change the date format in my python code?", "Give me a short history of penicillin", "What is a standard deviation?", "The sample was stored at a cold temperature", "Who are you?"):
    ok(T.select("auto", [q]) == [], f"auto: no tools for {q!r}")
for q in ("what is 2 * 3", "48271*9137", "how much is 17% of 88213?", "What is the sum of 4 and 9", "I have 12 plates of 96 wells, how many wells?"):
    ok("calculator" in T.select("auto", [q]), f"auto: the calculator for {q!r}")
for q, want in [("Standard deviation of 12, 15, 11, 19?", 1), ("What is 48271 * 9137?", 1), ("(3+4) * 2", 1), ("12 times 14", 1), ("My account is 50000, risk 1%, entry 100, stop 96. How many shares?", 1), ("percent change from 52.10 to 50.95", 1), ("convert 187 lbs to 85 kg?", 1), ("What is 17% of 88213 plus 5?", 1), ("3 / 7 + 2 / 9", 1),
                ("What is a standard deviation?", 0), ("Explain option volatility", 0), ("What happened between 2020 and 2024?", 0), ("Compare chapter 2 and chapter 3", 0), ("Meet on 18/12/2026 or 19/12/2026", 0), ("Is 91 prime?", 0), ("Call 1-2 people", 0)]:
    ok(bool(T.must_calculate(q, T.select("auto", [q]))) == bool(want), f"must calculate {'yes' if want else 'no'}: {q}")
if "--web" in sys.argv:
    async def web():
        calls = [("stock_quote", {"symbol": "AAPL"}), ("stock_quote", {"symbol": "ZZZZNOPE"}), ("crypto_price", {"coin": "BTC"}),
                 ("convert_currency", {"amount": 250, "from_currency": "USD", "to_currency": "EUR"}), ("weather", {"city": "Ghent"}), ("wikipedia", {"query": "Genentech"})]
        for (n, a), r in zip(calls, await asyncio.gather(*(T.run(n, a) for n, a in calls))):
            ok(("error" in r) == (a.get("symbol") == "ZZZZNOPE"), f"{n} {a} -> {str(r)[:330]}")
    asyncio.run(web())
print("FAILED" if fails else "ALL PASSED", fails); sys.exit(bool(fails))
