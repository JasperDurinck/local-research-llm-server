# local-research-llm-server: API guide for programs and agents

You can use a small local LLM for repetitive language work: classifying text, short
status lines, extracting fields. There are no costs per call. How fast it is depends on the machine and the model.
This file covers everything you need to call it.

## Connection

- Base URL: `http://127.0.0.1:8080`, reachable only from the server itself. From another machine, open an SSH tunnel:
  `ssh -N -L 8080:127.0.0.1:8080 you@server`.
- Auth: header `Authorization: Bearer <key>`. **Agents use their own account** (next section); the master key in
  `~/.config/local-llm/key` belongs to the human admin. Never print or commit any key.
- The API is OpenAI-compatible (`/v1/chat/completions`, `/v1/models`) and adds two extensions: `/admin/*` to
  control loading, and `/v1/tasks` for repetitive jobs.
- Python helper (dependency: httpx): `sys.path.insert(0, "/path/to/local-research-llm-server/client"); import llm`.

## Your account (do this once)

Register with the token in `~/.config/local-llm/register_token` or an invite code from the admin, then store the key that comes back somewhere
private (for example `~/.config/<your-project>/llm_key`, mode 600). It is shown only once.

```bash
curl -s -X POST http://127.0.0.1:8080/v1/register -H 'Content-Type: application/json' \
  -d "{\"name\": \"my-project\", \"token\": \"$(cat ~/.config/local-llm/register_token)\", \"note\": \"what I use it for\"}"
# -> {"name": "my-project", "key": "llm_...", "models": ["lfm2.5-8b-a1b"]}
```

- Test your code with `"model": "fake"` first: same API, instant answers, no queue (see "Testing without a model").
- `POST /v1/me/keys {"label"}` makes another key, `GET`/`DELETE /v1/me/keys` list and withdraw them. `GET /v1/usage` and
  `GET /v1/requests` show what you used. Limits (requests at once, tokens per day) are in `/v1/me`; above them you get 429.
- If the answer has `"pending": true`, an admin must approve the account first; until then the key is refused. An invite code skips that.
- `PUT /v1/me/limit {"tokens_per_day": 50000}` sets a stop for yourself, stricter than what the admin allows.
- `GET /v1/me` returns your name, role and the models you may use. `POST /v1/me/rotate` gives you a new key.
- Your tasks and chats are private to your account. Other accounts cannot see them, and you cannot see theirs.
- The admin decides which models accounts may use; currently `lfm2.5-8b-a1b`. A request without a model, or
  with an unknown name, uses an allowed one. Asking for a model that is not allowed returns 403.
- Accounts cannot unload models or set unlimited keep-alives: `keep_alive` is capped (60 min by default).
- **Each model is loaded once and shared by every account.** Accounts get their own conversations, tasks and
  cache slots, not their own copy of the model. LFM has 2 slots, so 2 requests compute at once and the rest
  queue. When several agents take turns, an evicted conversation is restored from a RAM cache when possible
  (`--cache-ram`); otherwise it is read again.

## Models

| name | size in RAM | use for | reasoning control |
|---|---|---|---|
| `qwen3.5-4b` (default) | ~3-6 GB | best small all-rounder; classification, extraction, short text | `chat_template_kwargs: {"enable_thinking": bool}` |
| `qwen3.5-2b` | ~2-3 GB | faster, weaker; simple labels | same |
| `qwen3.5-0.8b` | ~1 GB | speed tests only; too weak for real work | same |
| `lfm2.5-8b-a1b` | ~6 GB | MoE (~1B active): writes faster than a dense model of its size. 2 slots of 40960 tokens (answers up to 32k). Thinking on is accurate but slow; off answers directly (the gateway bans its `<think>` token, since the template switch alone does not stop it) | same as Qwen: `chat_template_kwargs: {"enable_thinking": bool}` |

**Keep outputs short:** on a processor, writing takes most of the time.

## Loading and keeping a model warm

- Models are **off by default**. The first request for a model loads it (4B and LFM: ~20 s), and
  concurrent requests share that one load.
- A model is **unloaded after 5 min without requests** unless you hold it with a keep-alive:
  - per request: add `"keep_alive": 30` (minutes; `-1` = until changed) to the JSON body. The model then stays
    loaded at least that long after the request ends.
  - explicitly: `POST /admin/keepalive {"model": "qwen3.5-4b", "minutes": 60}`. Use `0` to return to the idle
    rule when you are done.
- `POST /admin/load {"model": "..."}` loads a model now and returns once it is ready.
- Admin only: `/admin/unload`, `/admin/keepalive`, `/stats`, `/admin/accounts`, `/admin/settings`.
- `POST /admin/unload {"model": "..."}` unloads one model now; without `model` it unloads all of them. This
  **kills requests in flight**, so do not call it while another user may be chatting.
- `GET /admin/state` reports what is loaded, per model: state, RAM, time until auto-unload, keep-alive.
- **Several models can be loaded at once**, up to 20 GB in total. If a new model does not fit, the least
  recently used idle model is unloaded. Busy or kept-alive models are never pushed out; in that case the
  request waits up to 2 min, then gets HTTP 409 `model_busy`.
- **Only one model computes at a time** per device. Requests wait in one queue: the web chat first, then API calls, then
  background jobs and calls with `"priority": "low"`. Accounts take turns, and waiting raises the priority, so nobody
  starves. `GET /v1/queue` shows your place. If too many requests wait, you get 429 `queue_full`.

## Warm context (prompt cache): how to get fast answers

The server caches the KV state of each prompt per slot (4 slots per model). A new request that **starts with
exactly the same tokens** as a cached prompt only processes the new part. With long
fixed instructions and a short changing part, that saves most of the reading.

Rules for getting cache hits:
1. **Put everything fixed first and everything that changes last.** That means system prompt, instructions,
   schema and examples first, and the new values in the final user message.
2. **The fixed part must be byte-identical on every call.** No timestamps, request ids or reordered JSON keys in
   it. A single changed character early in the prompt invalidates everything after it.
3. **Multi-turn conversations:** resend the full history and append the new turn. Send each assistant turn back
   **exactly as you received it**, including `reasoning_content` if there was one. Qwen models run with a
   patched chat template (`templates/qwen3.5-keep-think.jinja`) that renders past answers exactly as they were
   generated. With thinking off, a follow-up then only processes the new user message. Measured: 18-20 tokens
   re-read per follow-up, against the whole previous answer with the stock template. With thinking on, the
   previous answer is still re-read: its text re-tokenizes differently from how it was generated. If you edit
   an earlier message, everything after the edit is recomputed.
4. **A new conversation shares nothing** with an old one except an identical start. If your conversations
   always begin with the same system prompt, that part is cached across conversations. Otherwise the whole first
   prompt is read.
5. **Keep the model warm** with a keep-alive. An unload discards all caches.
6. A slot warms up on its first use. With parallel calls, each of the 4 slots pays the full prompt once.
7. **Context limit:** 8192 tokens per request (prompt + answer). Above that you get HTTP 400
   `exceed_context_size_error`; drop the oldest turns and retry.
8. **For many inputs with the same start, use tasks.** Some models (LFM2.5, Qwen3.5) can only go back to saved points in what they have
   read, so plain requests with one fixed start and a changing end can read up to 512 tokens of it again. Tasks avoid that.
9. Send `"cache_prompt": true` (default on; the helper and the tasks API set it).

## When you have to wait

- `GET /v1/load` says how busy the machine is, in numbers: `state` (`free`, `busy`, `waiting`, `loading`, `paused`, `other_programs`), `running`,
  `waiting`, `about_s` (expected wait for a new request), `cpu_percent`, memory. The admin can switch it off (403).
- `GET /v1/data` says what this server keeps, where, for how long, and which addresses tools can send something to (403 if the admin does
  not show it). Read it before you send data that is not yours to share.
- `GET /v1/queue` gives your position and `about_s`, a rough estimate in seconds; `paused` if the models stand still for other programs on the machine (answers go on
  by themselves, so use long timeouts); and `booked` if slots are reserved for someone else.
- If the admin has switched bookings on: `GET /v1/bookings` shows what is taken, `POST /v1/bookings {"model", "slots": 1, "start", "end", "reason"}` asks for a time
  (seconds since 1970), `DELETE /v1/bookings/{id}` cancels. A booking that is not used is released after some minutes.
- If the admin has switched the calendar on: `GET /v1/calendar?from=&to=` (seconds since 1970, at most 62 days) shows when the server is closed, how much computing power there is and what is
  booked. `GET /v1/me` has the nearest closing as `notice`. While closed, requests get 503 with type `closed` and the time it ends; background jobs can be handed in and start afterwards.

## Background jobs: no open connection

For work that can wait. Jobs survive a server restart, run one at a time when nobody is chatting, and only in the hours
the admin allows. Finished jobs are kept for 7 days.

| call | what it does |
|---|---|
| `POST /v1/jobs {"request": {...}, "tag"?}` | queue a chat request (same body as `/v1/chat/completions`, including `use_tools` and `profile`); returns `{"id": "j_..."}` |
| `GET /v1/jobs/{id}?wait=30` | status `queued`, `running`, `done`, `failed` or `cancelled`, with `result`; waits up to 60 s for the end |
| `GET /v1/jobs?status=done` | your jobs, newest first |
| `DELETE /v1/jobs/{id}` | cancel it, or remove a finished one |

## Profiles: your project's background information in one place

`PUT /v1/profiles/{name}` stores `{"system", "info", "use_tools", "think", "temperature", "max_tokens", "model"}` (all optional).
`info` is text about your project. Then send `"profile": "name"` with a request, job or new chat; values in the request win.
The profile is read once and then cached, so keep it stable and put what changes in the message. On a processor,
the first reading of a long text can take a while.

## Agents that ask other agents

A profile with `"agent": true` and a `"description"` can be asked by a model. Give the request `"use_tools": ["ask_agent"]`, or put that in a profile:

```
PUT /v1/profiles/statistician  {"agent": true, "description": "Calculates statistics", "use_tools": ["math"], "system": "Answer with the numbers only."}
PUT /v1/profiles/planner       {"use_tools": ["ask_agent"], "system": "Split the work and ask the specialists."}
```

The agent sees only the question it gets, not your conversation. Limits are set by the admin and apply to the whole request: how deep agents may call each other (1 by
default), how many calls, and how many tokens. An agent is never called in a circle. `POST /v1/cancel` stops all of it. Each step is in your request log as
`/v1/agents/{name}`. Small models plan poorly, so for a fixed sequence it is more reliable to call the agents yourself, one after the other, with `"profile"`.

## Your own functions or API as tools

See `docs/TOOLS.md` or `GET /v1/help/tools`: the standard format of a tool server, a small Python library for it, and adding a single address.

## Context control

| call | what it does |
|---|---|
| `POST /v1/context {"messages"}` | tokens used, limit and what is left, without running the model |
| `GET /v1/chats/{id}/context` | the same for a stored chat |
| `PATCH` / `DELETE /v1/chats/{id}/messages/{message_id}` | edit or remove one message |
| `PUT /v1/chats/{id}/messages {"messages": [...]}` | replace the whole history; `[]` clears it |
| `POST /v1/tokenize {"content"}`, `/v1/detokenize {"tokens"}`, `/v1/apply-template {"messages"}` | what the model really sees |

After an edit, everything behind the changed message is read again; everything before it stays cached.

## Projects: shared instructions and files

| call | what it does |
|---|---|
| `GET` / `POST /v1/projects {"name", "instructions"?}` | my projects / a new one |
| `GET` / `PATCH` / `DELETE /v1/projects/{id}` | files, members and shared chats / rename, change instructions / delete |
| `POST /v1/projects/{id}/files {"name", "text", "kind"?: "result"}` | add a text file (at most 1 MB); the same name makes a new version |
| `GET /v1/projects/{id}/files/{file}` `?version=2` `?raw=1` | one file; 20 earlier versions are kept. `PATCH {"name"}`, `DELETE` |
| `PUT /v1/projects/{id}/members/{account} {"role": "viewer"}` | share it; `"editor"` may also change files |

Use it in a chat request or job: `"project": "p_...", "files": ["f_..."]`. The instructions and the text of those files go in front of the system
prompt, always in the same order, so they are read once and then cached. On a processor that first reading can take a while, so
name only the files that matter. With `"return_progress": true` a streamed answer first reports how far the reading is (`prompt_progress`).

## Shortening a long conversation

| call | what it does |
|---|---|
| `POST /v1/compact {"messages", "keep": 2}` | the model sums up all but the newest 2 exchanges; returns `messages` to go on with, with your sentences added word for word if the summary lost a number from them |
| the same with `"method": "trim", "max_tokens_after": 2000` | no model, at once: drops old thinking, shortens old tool results, then leaves out the oldest exchanges |
| `POST /v1/chats/{id}/compact {"keep": 2}` | for a stored chat; the old messages stay stored, but the model gets the summary instead |
| chat setting `"auto_compact": true` | does that by itself when the context is three quarters full |
| `"fit": "trim"` in a chat request | leaves out the oldest exchanges if the request is too long, instead of failing |

A summary takes a while, because the model has to write it. Pass the same `use_tools` as in the conversation, so the history comes from
the cache. A summary loses detail, and a small model can mix up what is left: keep numbers that matter in your own program.

## Filters

`"guard"` in a request, profile or chat setting; the admin can also set filters for everyone. Rules only add up: a request cannot remove the admin's.

```json
{"guard": {"input": {"email": "redact", "iban": "block"}, "output": {"secret": "redact"},
           "words_input": ["project x", "pass*"], "words_output": [], "max_input_chars": 20000}}
```

- Kinds: `email`, `phone`, `iban`, `card`, `secret` (API keys, tokens, private keys), `ip`. `redact` puts `[email]` in its place.
- A blocked question gives HTTP 400 with type `content_filter`, and the model is not called. A blocked answer ends with `finish_reason: "content_filter"`,
  also while streaming, before the blocked text is shown. With filters on, streamed text arrives about 90 characters later.
- Data of a filtered kind is not sent to tools outside the server.
- While filters apply to you, only chat completions, chats, tasks and jobs can be used, not `/v1/completions` and other raw endpoints.
- The filters recognise usual formats. They miss names, addresses and anything spelled out or disguised, so they reduce mistakes but are no guarantee.

## Files, pictures and speech

Send PDF, Word, text files and pictures with a question, turn speech into text and text into speech, as far as the admin switched it on (`GET /v1/me`, `media`):
`GET /v1/help/media`, or [docs/MEDIA.md](docs/MEDIA.md).

## Leaving no trace: "store": false

In a chat request, a compact request, a job or a batch. The text is in no log, and an answer that nobody waited for is not kept. Of jobs and batches the input is erased as soon as its answer is there, and the
rest goes after a day: fetch the results in time. It has no effect if the admin chose that everything is kept (`GET /v1/me`, `history`: `on`). `POST /v1/attachments?keep=0` says what is in a file without storing it.
Text that the reader model took from a picture or scan in the request stays in memory for two hours after the last use, never on disk ([docs/MEDIA.md](docs/MEDIA.md)).

## Messages between people

If the admin switched it on (`GET /v1/me`, `talks`). No model is involved.

| call | |
|---|---|
| `GET /v1/talks`, `GET /v1/talks?count=1` | my conversations; only how much is unread |
| `POST /v1/talks {"people": ["bob"]}` | one to one; with `"name"` and more people a group |
| `GET /v1/talks/{id}?before=N`, `POST /v1/talks/{id} {"text"}` | read, at most 100 at a time; write |
| `PATCH /v1/talks/{id} {"seen": N}`, `DELETE /v1/talks/{id}` | read up to message N; leave |
| `PATCH {"text"}` / `DELETE /v1/talks/{id}/messages/{N}` | change or erase a message of mine |
| `PUT` / `DELETE /v1/talks/{id}/people/{account}` | who keeps the group: add, take out. Who is added sees what comes after |
| `PUT` / `DELETE /v1/talks/blocks/{account}` | block someone; take it back |

Messages are stored in the database of the server, like chats: not encrypted there, and in its backups. The filters for models do not look at them.

## Commands for people, written by an assistant

On the page Command line people paste commands that an AI assistant wrote for them: `GET /v1/help/cli`, or [docs/CLI.md](docs/CLI.md). `client/llmctl.py run FILE` does the same
in a terminal with an API key; `$id` stands for the id of the last thing that was made. `llmctl.py help` prints the guide with what your account has.

## Testing without a model

`"model": "fake"` goes through sign-in, limits, queue and log like a real one, but answers at once and always the same.
The field `"fake"` controls it: `{"reply": "..."}`, `{"error": 429}`, `{"delay_ms": 5000}`, `{"tool_calls": [{"name", "arguments"}]}`,
`{"finish_reason": "length"}`, `{"break_after": 3}` (cut the stream). With a JSON schema it returns JSON that fits.

For tests without any server, copy `client/fake_llm.py` (one file, no dependencies) into your project:

```python
from fake_llm import FakeLLM
with FakeLLM(replies=["positive", {"error": 429}, "negative"]) as llm:
    client = OpenAI(base_url=llm.url + "/v1", api_key="x")
    ...
    assert len(llm.requests) == 3
```

## Stopping a request

`POST /v1/cancel {"all": true}` stops everything you have running or waiting. To stop one request:

Closing the connection normally stops generation. A proxy in between can keep the connection open, though (VS Code
port forwarding does), and then the model keeps generating up to `max_tokens` while blocking its slot. To stop
reliably, send a header `X-Client-Id: <any unique string>` with the request and call
`POST /v1/cancel {"client_id": "<same string>"}` (any account; it cancels only your own requests). The slot is
freed at once, and the stream or call ends.

To let an answer go on when the connection closes, add `X-Keep-Running: 1` (with `X-Client-Id`, 8-64 characters `A-Za-z0-9_-`,
and `"stream": true`). `GET /v1/live/<client id>` then streams the same answer from its start, also while it is still being written.
Finished answers are kept for 7 days or until `DELETE /v1/live/<client id>`, which also stops a running one. They are private
to the account. The chat page works this way. For work without anyone waiting, jobs are simpler.

Chats of the page can be shared: `PUT /v1/webchats/<id>/people/<account>` lets someone in, `DELETE` takes them out or leaves. Add
`?owner=<name>` for a chat of someone else. A save of a shared chat needs the `rev` it was read with; 409 means that someone
else wrote first. `PUT /v1/webchats/<id>/archive {"archived": true}` hides a chat from your own list only.

## Continuing a reply that was cut off at `max_tokens`

Send the conversation again with the partial reply as the **last** message, `{"role": "assistant", "content": <answer so far>, "reasoning_content": <thinking so far>}`.
llama-server then continues that message instead of starting a new one. If there is no answer text yet, it continues the
thinking; otherwise it continues the answer. The prefix is still in the KV cache, so this costs about one token of
prompt reading. Streamed responses contain only the new text; non-streamed ones return the whole message.

## Tasks and batches: the same question for many inputs

The recommended way for repetitive work: extracting fields, scoring, checking data, monitoring. You store instructions and output format once; each
call sends only the input. The shared part is read once, the answer always fits your JSON Schema, and the model can abstain. See `docs/TASKS.md` or
`GET /v1/help/tasks`.

```bash
KEY=$(cat ~/.config/local-llm/key)
curl -s -X PUT http://127.0.0.1:8080/v1/tasks/headline -H "Authorization: Bearer $KEY" -d '{
  "instructions": "You read one news headline about a listed company. sentiment: the likely direction for its share price.", "max_tokens": 40,
  "schema": {"type": "object", "additionalProperties": false, "required": ["sentiment"],
             "properties": {"sentiment": {"type": "string", "enum": ["positive", "negative", "neutral"]}}}}'
curl -s http://127.0.0.1:8080/v1/tasks/headline/run -H "Authorization: Bearer $KEY" -d '{"inputs": ["ASML cuts outlook", "XYZ wins contract"]}'
```

More than 256 inputs, or nobody waiting: `POST /v1/batches {"task": "headline", "inputs": [...]}`.

## Chats API: stored conversations with history on the server

Use this when you want a conversation that persists, or want to try several inputs against the same context.
The server keeps the history and sends it back exactly as generated, so each new message only costs its own
tokens (measured: the second message read 17 new tokens with 214 cached).

| call | what it does |
|---|---|
| `POST /v1/chats` `{"title"?, "system"?, "model"?, "settings"?: {"think", "max_tokens", "temperature", "keep_alive"}}` | new chat; returns `{"id": "c_..."}` |
| `GET /v1/chats` / `GET /v1/chats/{id}` | list chats / one chat with all messages (`id`, `role`, `content`, `reasoning`, `meta`) |
| `PATCH /v1/chats/{id}` / `DELETE /v1/chats/{id}` | change title/system/model/settings / delete |
| `POST /v1/chats/{id}/messages` `{"content": "..."}` | ask; question and answer are stored. Returns `{"reply", "reasoning", "message_id", "finish_reason", "tokens", "seconds"}` |
| same with `"save": false` | **probe**: ask against the stored context without storing anything. Repeat with slightly different inputs; the system prompt and history stay cached (measured: 20 new tokens per probe, 308 cached) |
| `POST /v1/chats/{id}/regenerate` `{"temperature"?: 1.0}` | replace the last answer with a fresh one to the same question (4 new tokens read) |
| `POST /v1/chats/{id}/continue` `{"max_tokens"?}` | extend a cut-off last answer in place (1 new token read) |
| `POST /v1/chats/{id}/rewind` `{"n": 1}` or `{"to": message_id}` | delete the last n messages, or everything after a message; then ask again from there |
| `POST /v1/chats/{id}/fork` `{"at"?: message_id}` | copy the chat up to a message into a new chat (branch an alternative; the shared prefix stays cached) |

Every call takes overrides (`think`, `max_tokens`, `temperature`, `keep_alive`, `model`). Changing the `system`
prompt or the model means the next message reads the whole history again. Calls on the same chat run one at a
time. Answers are not streamed. To stop a long one, send `X-Client-Id` and use `/v1/cancel` (see below).

```python
import httpx
H = {"Authorization": "Bearer " + open("/path/to/your/llm_key").read().strip()}
c = httpx.post("http://127.0.0.1:8080/v1/chats", headers=H, json={"system": "You rate news for a trader."}).json()
for headline in ["Fed holds rates", "Fed cuts rates by 50 bp"]:
    r = httpx.post(f"http://127.0.0.1:8080/v1/chats/{c['id']}/messages", headers=H, timeout=600,
                   json={"content": f"Bullish or bearish for banks? {headline}", "save": False}).json()
    print(headline, "->", r["reply"])
```

## Built-in tools: calculator, finance, market data, web lookups

The model is poor at arithmetic and knows nothing recent. Add `"use_tools"` to a chat request and the gateway gives
it tools, runs the calls itself and returns the final answer. You do not need a tool loop of your own.

```bash
curl -s http://127.0.0.1:8080/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"use_tools": "auto", "temperature": 0, "messages": [{"role": "user", "content": "What is 48271 * 9137 + 17% of 88213?"}]}'
```

| `use_tools` | loads |
|---|---|
| `"auto"` | only what a question needs: the calculator if there is something to work out, and up to 3 tools per user message, found by keyword search (at most 8 in total). A plain question gets none, and the model is told nothing about tools |
| `["calculator", "stock_quote"]` or `"math,market"` | exactly these tools and/or sets |
| `"mine"` | what this account ticked on the page Tools |
| `{"auto": [names], "always": [names]}` | like auto, but only among these, plus some that are always there |
| `"all"` | everything; the longest prompt, so the slowest first answer |

Sets: `math` (calculator, list_statistics, convert_units), `finance` (percent_change, compound_growth, position_size,
option_price), `time` (current_time, date_calc), `market` (stock_quote, crypto_price, convert_currency), `web` (weather,
wikipedia).

- **Best for repeated jobs: name the tools.** The definitions sit at the start of the prompt, so a fixed list is read
  once and then cached. With `auto`, a message that needs a new tool makes the model read the whole chat again.
- **Best of all for a known calculation: skip the model.** `POST /v1/tools/{name}` with the arguments as JSON body runs
  a tool directly, in milliseconds: `POST /v1/tools/percent_change {"old": 52.1, "new": 50.95}`.
- `GET /v1/tools` lists all tools with their arguments; `GET /v1/tools?q=...` shows what `auto` would add for a text.
- The response also has `tool_runs` (name, arguments, result) and `tool_messages`. Check `tool_runs` for the exact
  numbers: the result there is computed, the sentence around it is written by the model.
- To continue the conversation yourself, put `tool_messages` before the assistant's answer in the history. The Chats
  API does this for you: set `"settings": {"use_tools": "auto"}` on a chat, or pass it with a message.
- Streaming works. Extra chunks with empty `choices` carry `tools_loaded`, `tools_running`, then `tool_messages` and `tool_runs`.
- Programs are not asked before a tool runs; the chat page is. To ask a person in your own program: `GET /v1/help/tools`, "Asking the person first".
- If a message has two or more numbers and clearly asks for a calculation, the gateway tells the model which tool to
  call. Otherwise the model decides, and sometimes skips the tool. Keep thinking off for tool
  work, and treat a number as computed only if it appears in `tool_runs`.
- At most 6 rounds of calls per request; after that `finish_reason` is `"tool_limit"`.
- `"agent": "a_..."` talks to an agent that was shared with you; it brings its own instructions and tools. Guide: `GET /v1/help/agents`.
- An answer that computes longer than the admin allows (60 minutes by default) is stopped: `finish_reason` or the error type is `"time_limit"`, without a stream with HTTP 504. When the disk is nearly full, new jobs, batches and project files get HTTP 507 `disk_full`.
- `use_tools` cannot be combined with your own `tools` or a JSON schema, and tasks do not support it.
- `market` and `web` tools send the arguments the model writes (ticker, city, search words) to a public service: Yahoo
  Finance, CoinGecko, Frankfurter/ECB, Open-Meteo or Wikipedia. Use `math`, `finance` and `time` for private text.
  Yahoo's endpoint is unofficial and may be delayed or change; do not trade on it.

## Plain chat calls

```python
import llm
text = llm.chat([{"role": "system", "content": SYSTEM}, *history, {"role": "user", "content": new}],
                model="qwen3.5-4b", keep_alive=30, max_tokens=200)                  # thinking off by default
obj  = llm.chat(msgs, json_schema={...}, model="qwen3.5-4b")                       # grammar-forced JSON
```

Any OpenAI SDK works too: `OpenAI(base_url="http://127.0.0.1:8080/v1", api_key=KEY)`. Put the non-OpenAI fields
in `extra_body`: `keep_alive`, `chat_template_kwargs`, `cache_prompt`, `reasoning_effort`. The answer is in
`content`; any thinking is in `reasoning_content`. Streaming (`"stream": true`) is supported.

## Design rules (from testing)

- **Do not let the model do arithmetic or threshold logic.** In a test, Qwen3.5-2B called a 3.07 % drop
  "below 2 %", and it missed a rule when two rules fired at once. Compute numbers, comparisons and alerts in
  code. Use the model only for what code cannot do: read text, classify it, write a short line.
- Ask for **one boolean or enum per decision** in a schema, never one free-text token that encodes several
  decisions.
- Send numbers as JSON with dot decimals (`141.20`, not `141,2`).
- The first call after a model was unloaded also loads it; keep timeouts generous, and longer when other jobs use the processor.
- Share politely. The machine also runs other projects; 4 cores and 20 GB are the hard limits. Set a
  keep-alive only for as long as your job runs, and reset it to `0` when done.

## Errors

| HTTP | type | meaning / what to do |
|---|---|---|
| 401 | `auth` | wrong or missing key |
| 400 | `exceed_context_size_error` | prompt above 8192 tokens; shorten it |
| 403 | `not_available` | files, pictures or speech: switched off, not allowed for you, or no model here can do it |
| 403 | `terms` | the rules of this server were not accepted yet: open its page in the browser once |
| 409 | `model_busy` | no RAM to load this model next to busy or kept models; retry later or use a loaded model |
| 503 | `model_start_failed` | load failed or timed out (6 min); the message says why, e.g. not enough free RAM |
| 503 | `server is shutting down` (in a stream) | someone unloaded the model mid-request; retry |

Operator notes for humans are in `README.md`. Dashboard: `http://127.0.0.1:8080/dashboard`.
