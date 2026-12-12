"""Plain `requests` against the local server (pip install requests): JSON-schema output and streaming.
Run on your PC with the SSH tunnel open:  LOCAL_LLM_KEY=... python requests_client.py"""
import json, os
from pathlib import Path
import requests

key = os.environ.get("LOCAL_LLM_KEY") or (Path.home() / ".config/local-llm/key").read_text().strip()
url = os.environ.get("LOCAL_LLM_URL", "http://localhost:8080/v1") + "/chat/completions"
headers = {"Authorization": f"Bearer {key}"}

# structured output: the server constrains generation to this JSON schema
schema = {"type": "object", "additionalProperties": False, "required": ["pathogen", "drug", "site"],
          "properties": {"pathogen": {"type": "string"}, "drug": {"type": "string"},
                         "site": {"enum": ["hospital_A", "hospital_B", None]}}}
body = {"messages": [{"role": "user", "content": "As JSON: how likely is cipro resistance in E. coli at hospital B?"}],
        "max_tokens": 80, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "query", "strict": True, "schema": schema}}}
r = requests.post(url, headers=headers, json=body, timeout=600)
r.raise_for_status()
j = r.json()
print("json:", json.loads(j["choices"][0]["message"]["content"]))
print("speed: prefill %.1f tok/s, decode %.1f tok/s" % (j["timings"]["prompt_per_second"], j["timings"]["predicted_per_second"]))

# streaming
body = {"messages": [{"role": "user", "content": "Name three Gram-negative bacteria, comma separated."}],
        "max_tokens": 40, "stream": True, "chat_template_kwargs": {"enable_thinking": False}}
with requests.post(url, headers=headers, json=body, stream=True, timeout=600) as r:
    r.raise_for_status()
    for line in r.iter_lines():
        if line.startswith(b"data: ") and line != b"data: [DONE]":
            delta = json.loads(line[6:])["choices"][0]["delta"].get("content")
            if delta:
                print(delta, end="", flush=True)
print()
