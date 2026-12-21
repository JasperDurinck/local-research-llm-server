# local-research-llm-server: admin calls

For an admin, or an AI assistant writing calls for one. Write one call per line or block, in this form:

```
# comments start with a hash
GET /admin/state
PUT /admin/machine {"THREADS": 4, "JOB_HOURS": "22-6"}
```

Paste them in the app on the page Command line, or run `python client/llmctl.py run calls.txt`. Simple `curl` commands work too. Calls run from top to
bottom and stop at the first error. Before anything is changed, the present setup is saved, so it can be restored.

Rules for an assistant: use only calls from this list, change only what was asked, start with a GET when the present value matters, never put
passwords, keys or secrets in a call (write `"env:NAME"` and say that NAME goes in `.env`), and explain each change in a comment.

| call | what it does |
|---|---|
| `GET /admin/state` | loaded models, memory, queue, loading progress |
| `GET /stats?seconds=60` | load of the machine, running and recent requests, speeds |
| `GET /admin/machine` | all machine settings with explanation, present value and whether it was changed |
| `PUT /admin/machine {KEY: value}` | change some of them; `null` = back to the default |
| `GET /admin/settings` / `PUT` | `site_name`, `site_text` (what the page calls itself; empty = the default); `chat_prompt`, `chat_tools` (instruction at the start of every chat on the page; tools `auto` or empty = off); `show_data`, `data_text`, `data_short` (the page "Your data": where data is stored and what may be entered); access: `allowed_models`, `registration` (`closed`, `approve`, `open`), `auto_approve_domains` (only for addresses confirmed by single sign-on), `tiers`, `default_tier`, `agents`, `checks`, `bookings`, `max_requests`, `tokens_per_day`, `max_queued_jobs`, `max_keep_alive_min`, `log_days`, `log_content`, `show_load` (may others see how busy the machine is), `tool_hosts`, `guard`, `guard_admins`, `sso` |
| `PUT /admin/settings {"agent_can": {"memory": true, "notes": true, "share": true, "keys": true}}` | what agents can do: remember people, keep notes for everyone, invite colleagues, have keys for programs |
| `PUT /admin/settings {"cli": {"enabled": true, "areas": ["look", "agents", "memory", "tools", "projects", "tasks", "account"], "context": true, "source": ""}}` | the page Command line for people who are not admins: on or off, what can be done there, whether the text to copy may hold what they have, and the public address of the code. Per group: tier field `cli`, `[]` = no such page |
| `PUT /admin/settings {"talks": {"enabled": true, "groups": true, "keep_days": 0}}` | messages between people: on or off, group conversations, how long they are kept (0 = until people delete them). Per group of accounts: tier field `talks`: `false`. An admin cannot read them |
| `PUT /admin/settings {"terms": {"enabled": true, "title": "", "text": "", "programs": false}}` | rules that people agree to before they can use the server; empty = the standard text; lines with `-` become a list; `programs`: also stop API keys of people who did not agree; `"again": true`: ask everyone again |
| `GET /admin/terms` | who agreed, when, to which text |
| `PUT /admin/settings {"tour": true}` | offer the tour to new people |
| `PUT /admin/settings {"history": {"mode": "choice", "days": 0}}` | are chats kept: `choice` (people can start temporary ones), `on`, `off` (nothing is stored); delete chats nobody used for so many days, 0 = never |
| `PUT /admin/settings {"show_data": true, "data_show": ["safety", "kept", "leaves", "place"]}` | the page Your data, and which parts people see |
| `PUT /admin/settings {"tool_approval": "first"}` | ask people in the chat before a tool is used: `first` (tools that send or change something), `changes` (only those that can change something), `off` |
| `PUT /admin/settings {"tool_max_s": 600}` | the longest time limit a tool may have, 5 to 3600 seconds |
| `GET /admin/log?limit=200&q=text` | what admins changed, newest first; kept for `admin_log_days` |
| `GET /admin/media` | files and speech: what is on, what works here, which models could be downloaded for it |
| `PUT /admin/settings {"media": {"documents": true, "images": false, "transcribe": false, "speak": false}}` | switch them; also `transcribe_model`, `speak_model` (empty = the first that can; `fake` for testing), `reader_model` (reads pictures and scans for models that cannot see; empty = off), `reader_prompt` (empty = the usual), `voice`, `max_mb`, `max_pages`. Explained in docs/MEDIA.md |
| `GET /admin/models` | catalogue: on disk, loaded, settings |
| `POST /admin/models {"name", "repo", "file", "mmproj"?, "can"?, "download": true}` | add a GGUF file from Hugging Face and download it; `mmproj`: its second file for pictures or sound, with `can`: `["image"]`, `["transcribe"]` or `["speak"]` |
| `GET /admin/hub?q=text` or `?repo=owner/name` | search Hugging Face / list the files of a repository |
| `PATCH /admin/models/{name} {"parallel", "ctx_per_slot", "max_tokens", "copies", "device", "notes", "chat", "can", "cards"}` | settings of one model; `null` = default; applies at the next load. `cards`: `auto`, `all` or `0,1` |
| `POST` / `DELETE /admin/models/{name}/download` | start or resume / stop a download |
| `DELETE /admin/models/{name}` | delete the model file |
| `POST /admin/load {"model"}`, `POST /admin/unload {"model"?, "force": false}` | load / unload; `force: true` cuts off running requests |
| `POST /admin/keepalive {"model", "minutes"}` | keep loaded: minutes, `-1` = until changed, `0` = normal |
| `GET /admin/accounts` / `POST {"name", "role"?, "note"?}` | list / create; creating returns an API key once |
| `PATCH /admin/accounts/{name} {"pending": false, "tier", "role", "disabled", "note", "limits": {...}}` | approve or change one; `limits` takes the fields of a tier |
| `GET` / `POST /admin/invites {"tier", "uses", "days", "note"}`, `DELETE /admin/invites/{id}` | codes that let people register without approval |
| `DELETE /admin/accounts/{name}` | delete the account with its chats, files and keys |
| `GET /admin/database` | the database: kind, size, what takes the room, per account, backups. Numbers only |
| `POST /admin/database/{what}` | `backup`, `check` (the database and the newest backup), `restart-database` (only one of its own), `restart-server`, `delete-old {"name"}` (what is left after a move) |
| `GET /admin/storage` | disk space: free, used, and per model file with its last use |
| `GET /admin/usage?by=account&days=30`, `GET /admin/requests?limit=50&errors=1&q=text` | usage; request log without texts |
| `GET /v1/queue`, `POST /v1/cancel {"client_id"}` | the queue; stop a request |
| `GET /v1/bookings`, `PATCH /v1/bookings/{id} {"status": "approved", "note"?}` | bookings; approve or decline (`"declined"`). Rules: `PUT /admin/settings {"bookings": {"enabled": true, "auto_hours": 2, "max_hours": 24}}` |
| `PUT /admin/settings {"calendar": {"enabled": true, "notice_h": 24}}` | the calendar: on or off, and how many hours ahead every page tells people |
| `POST /admin/calendar {"kind", "title", "start", "end", "repeat"?, "until"?, "share"?, "device"?, "note"?}`, `PATCH` / `DELETE /admin/calendar/{id}` | `kind`: `down` (closed: only admins can use a model, background work waits), `compute` (an announcement, with `share` in percent of `device`: `cpu`, `gpu` or `all`), `info`. Times are seconds since 1970; `repeat`: `daily`, `weekdays`, `weekly`. |
| `GET /admin/configs` / `POST {"name", "note"?}` | saved configurations / save the present setup |
| `GET /admin/configs/{name}` | one as TOML |
| `POST /admin/configs/{name}/restore {"dry_run": true}` | what would change; `false` restores it |
| `GET /admin/manifest` / `POST {"toml", "dry_run"}` | the whole setup as one file / check or apply one |

`guard` example: `{"input": {"email": "redact", "iban": "block"}, "output": {"secret": "redact"}, "words_input": [], "words_output": [], "max_input_chars": 0}`.
`tiers` example: `{"new": {"tokens_per_day": 20000, "priority": "last", "own_tools": false, "agents": {"depth": 0}}, "member": {}, "trusted": {"priority": "first", "tokens_per_day": 0}}`.
Fields of a tier: `models`, `max_requests`, `tokens_per_day`, `max_queued_jobs`, `max_keep_alive_min`, `priority` (`first`, `normal`, `last`), `tools` (sets or tools), `own_tools`, `agents`
(`depth`, `calls`, `tokens`), `bookings` (`no`, `ask`, `auto`), `media` (a list of `documents`, `images`, `transcribe`, `speak`; less than what is switched on). What is left out follows the general settings. An account's `limits` win over its tier; a limit people set for themselves can only be stricter.

`checks` connects your own classifier: `[{"name": "safety", "url": "http://127.0.0.1:9100/check", "input": true, "output": true, "every": 200, "on_error": "block", "timeout": 5}]`.
It gets `{"text", "new", "where", "done"}` and answers `{"action": "allow"}`, `{"action": "stop", "reason"}` or `{"action": "replace", "text"}`. Answers are shown only after each check, so
text arrives in steps of `every` characters. With `"plugin": "name"` instead of `url`, the function `check` in `plugins/name.py` on the server is called.

Calls that every account has (chat, jobs, projects) are in the general guide, `GET /v1/help`.
