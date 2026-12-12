#!/usr/bin/env bash
# Run on your PC with the SSH tunnel open, or on the server itself.
# export LOCAL_LLM_KEY=...   (the content of ~/.config/local-llm/key on the server)
# The first call after an idle period waits ~15-20 s while the model loads.
BASE=${LOCAL_LLM_URL:-http://localhost:8080/v1}
KEY=${LOCAL_LLM_KEY:-$(cat ~/.config/local-llm/key)}

curl -s "$BASE/models" -H "Authorization: Bearer $KEY"; echo

curl -s "$BASE/chat/completions" -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d '{
  "model": "qwen3.5-4b",
  "messages": [{"role": "system", "content": "You are concise."},
               {"role": "user", "content": "In one sentence, what is a calibrated probability?"}],
  "max_tokens": 80,
  "chat_template_kwargs": {"enable_thinking": false}
}'; echo

# streaming (server-sent events)
curl -sN "$BASE/chat/completions" -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" -d '{
  "messages": [{"role": "user", "content": "Count from 1 to 5."}],
  "max_tokens": 40, "stream": true, "chat_template_kwargs": {"enable_thinking": false}
}'

# on-demand control (the model loads by itself on the first request; these are optional)
ROOT_URL=${BASE%/v1}
curl -s "$ROOT_URL/admin/state" -H "Authorization: Bearer $KEY"; echo                                   # off / starting / ready
curl -s -X POST "$ROOT_URL/admin/keepalive" -H "Authorization: Bearer $KEY" -d '{"minutes": 60}'; echo   # hold for a session
curl -s -X POST "$ROOT_URL/admin/keepalive" -H "Authorization: Bearer $KEY" -d '{"minutes": 0}'; echo    # back to the idle rule
