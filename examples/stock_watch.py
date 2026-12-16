"""Stock watch with a small local model: code does the numbers, the model reads the text.

Each update: Python computes the % move, threshold alert and level crossings exactly; the LLM task only
classifies the attached headline (relevant? sentiment?), which code cannot do. The task's instructions and
schema are sent once and cached by the server; each run sends only the new values, and the answer is JSON
forced by a grammar, so it always parses.

    .venv/bin/python examples/stock_watch.py          # on the server (gateway on 127.0.0.1:8080)

Prices here are made-up sample values; plug in your own feed.
"""
import sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
import llm

llm.define_task(
    "headline", model="qwen3.5-4b", keep_alive=30, max_tokens=40,
    description="news headline -> relevant + sentiment for one ticker",
    instructions=("You read one news headline about a listed company. relevant: does it plausibly matter for "
                  "that company's share price? sentiment: its direction for the share price."),
    schema={"type": "object", "additionalProperties": False, "required": ["relevant", "sentiment"],
            "properties": {"relevant": {"type": "boolean"},
                           "sentiment": {"type": "string", "enum": ["positive", "negative", "neutral"]}}},
    examples=[{"input": {"ticker": "XYZ", "headline": "XYZ wins $2bn multi-year defence contract"},
               "output": {"relevant": True, "sentiment": "positive"}}])


def check(u):
    """Deterministic part: exact move, threshold alert, crossed levels."""
    move = (u["price"] / u["prev_close"] - 1) * 100
    crossed = [l for l in u["levels"] if min(u["price"], u["prev_close"]) < l <= max(u["price"], u["prev_close"])]
    return {"move_pct": round(move, 2), "alert": abs(move) >= u["alert_pct"] or bool(crossed), "crossed": crossed}


updates = [
    {"ticker": "ASML", "price": 712.4, "prev_close": 735.0, "alert_pct": 2, "levels": [700],
     "headline": "ASML cuts 2026 outlook on new China export rules"},
    {"ticker": "NVDA", "price": 181.2, "prev_close": 180.9, "alert_pct": 3, "levels": [200],
     "headline": "Nvidia CEO to give keynote at trade show next month"},
    {"ticker": "SAP", "price": 251.0, "prev_close": 246.0, "alert_pct": 3, "levels": [250],
     "headline": "SAP cloud revenue beats estimates, shares rise"},
]

for u in updates:
    t = time.time()
    num = check(u)
    news = llm.run_task("headline", {"ticker": u["ticker"], "headline": u["headline"]}, full=True)
    print(f"{u['ticker']:5} {num['move_pct']:+6.2f}%  alert={num['alert']!s:5} crossed={num['crossed']}  "
          f"news={news['output']}  [{time.time() - t:.1f} s, prefix cached {news['tokens']['cached']} tok, "
          f"new {news['tokens']['new']} tok]")
