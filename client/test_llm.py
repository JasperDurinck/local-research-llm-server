"""Smoke test of client/llm.py against the running stack: plain chat, JSON schema, tool call, reasoning."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import llm

t = time.time()
txt = llm.chat([{"role": "user", "content": "What is 17 + 25? Reply with the number only."}], max_tokens=16)
print("plain:", repr(txt), f"{time.time()-t:.1f}s"); assert "42" in txt

t = time.time()
schema = {"type": "object", "properties": {"pathogen": {"type": "string"}, "drug": {"type": "string"},
          "resistant": {"type": "boolean"}}, "required": ["pathogen", "drug", "resistant"], "additionalProperties": False}
obj = llm.chat([{"role": "user", "content": "Extract as JSON: 'The E. coli isolate was resistant to ciprofloxacin.'"}], json_schema=schema, max_tokens=64)
print("json:", obj, f"{time.time()-t:.1f}s"); assert set(obj) == {"pathogen", "drug", "resistant"} and obj["resistant"] is True

t = time.time()
tools = [{"type": "function", "function": {"name": "get_patient_trace", "description": "Fetch the belief trace of one patient.",
          "parameters": {"type": "object", "properties": {"patient_id": {"type": "string"}}, "required": ["patient_id"]}}},
         {"type": "function", "function": {"name": "get_weather", "description": "Weather for a city.",
          "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
call = llm.chat([{"role": "user", "content": "Show me the belief trace of patient P-1042."}], tools=tools, max_tokens=96)
print("tool:", call, f"{time.time()-t:.1f}s")
assert call["tool_calls"] and call["tool_calls"][0] == {"name": "get_patient_trace", "arguments": {"patient_id": "P-1042"}}

t = time.time()
r = llm.chat_raw([{"role": "user", "content": "Is 91 prime? Answer yes or no."}], reasoning=True, max_tokens=400)
m = r["choices"][0]["message"]
print("reasoning on:", repr(m.get("content")), "| reasoning chars:", len(m.get("reasoning_content") or ""), "| out tokens:", r["usage"]["completion_tokens"], f"{time.time()-t:.1f}s")
r = llm.chat_raw([{"role": "user", "content": "Is 91 prime? Answer yes or no."}], reasoning=False, max_tokens=400)
m = r["choices"][0]["message"]
print("reasoning off:", repr(m.get("content")), "| reasoning chars:", len(m.get("reasoning_content") or ""), "| out tokens:", r["usage"]["completion_tokens"])
print("ALL OK")
