"""OpenAI Python package against the local server (pip install openai). Multi-turn + streaming.
Run on your PC with the SSH tunnel open:  LOCAL_LLM_KEY=... python openai_client.py"""
import os
from pathlib import Path
from openai import OpenAI

key = os.environ.get("LOCAL_LLM_KEY") or (Path.home() / ".config/local-llm/key").read_text().strip()
client = OpenAI(base_url=os.environ.get("LOCAL_LLM_URL", "http://localhost:8080/v1"), api_key=key)
no_think = {"chat_template_kwargs": {"enable_thinking": False}}   # set True to let the model reason first

print("models:", [m.id for m in client.models.list()])
model = client.models.list().data[0].id

# multi-turn: the client keeps the history and sends it every time
history = [{"role": "system", "content": "You are concise."},
           {"role": "user", "content": "My sample ID is K-77. What does MALDI-TOF identify, in one sentence?"}]
r = client.chat.completions.create(model=model, messages=history, max_tokens=80, extra_body=no_think)
print("turn 1:", r.choices[0].message.content)
history += [{"role": "assistant", "content": r.choices[0].message.content},
            {"role": "user", "content": "What was my sample ID? Reply with the ID only."}]

# streaming
print("turn 2 (streamed): ", end="", flush=True)
for chunk in client.chat.completions.create(model=model, messages=history, max_tokens=20, stream=True, extra_body=no_think):
    if chunk.choices and chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="", flush=True)
print()
