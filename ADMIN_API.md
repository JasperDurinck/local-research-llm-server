# local-cpu-llm: admin calls

For an admin, or an AI assistant writing calls for one. Write one call per line or block, in this form:

```
# comments start with a hash
GET /admin/state
PUT /admin/machine {"THREADS": 4, "JOB_HOURS": "22-6"}
```

Paste them in the app under Settings, Console, or run `python client/llmctl.py run calls.txt`. Simple `curl` commands work too. Calls run from top to
bottom and stop at the first error. Before anything is changed, the present setup is saved, so it can be restored.

Rules for an assistant: use only calls from this list, change only what was asked, start with a GET when the present value matters, never put
passwords, keys or secrets in a call (write `"env:NAME"` and say that NAME goes in `.env`), and explain each change in a comment.

| call | what it does |
|---|---|
| `GET /admin/state` | loaded models, memory, queue, loading progress |
| `GET /stats?seconds=60` | load of the machine, running and recent requests, speeds |
| `GET /admin/machine` | all machine settings with explanation, present value and whether it was changed |
| `PUT /admin/machine {KEY: value}` | change some of them; `null` = back to the default |
| `GET /admin/settings` / `PUT` | access: `allowed_models`, `registration_open`, `max_requests`, `tokens_per_day`, `max_queued_jobs`, `max_keep_alive_min`, `log_days`, `log_content`, `tool_hosts`, `guard`, `guard_admins`, `sso` |
| `GET /admin/models` | catalogue: on disk, loaded, settings |
| `POST /admin/models {"name", "repo", "file", "download": true}` | add a GGUF file from Hugging Face and download it |
| `GET /admin/hub?q=text` or `?repo=owner/name` | search Hugging Face / list the files of a repository |
| `PATCH /admin/models/{name} {"parallel", "ctx_per_slot", "max_tokens", "device", "notes", "chat"}` | settings of one model; `null` = default; applies at the next load |
| `POST` / `DELETE /admin/models/{name}/download` | start or resume / stop a download |
| `DELETE /admin/models/{name}` | delete the model file |
| `POST /admin/load {"model"}`, `POST /admin/unload {"model"?, "force": false}` | load / unload; `force: true` cuts off running requests |
| `POST /admin/keepalive {"model", "minutes"}` | keep loaded: minutes, `-1` = until changed, `0` = normal |
| `GET /admin/accounts` / `POST {"name", "role"?, "note"?}` | list / create; creating returns an API key once |
| `PATCH /admin/accounts/{name} {"role", "disabled", "note", "limits": {"max_requests", "tokens_per_day", "models"}}` | change one |
| `DELETE /admin/accounts/{name}` | delete the account with its chats, files and keys |
| `GET /admin/usage?by=account&days=30`, `GET /admin/requests?limit=50&errors=1` | usage; request log without texts |
| `GET /v1/queue`, `POST /v1/cancel {"client_id"}` | the queue; stop a request |
| `GET /admin/configs` / `POST {"name", "note"?}` | saved configurations / save the present setup |
| `GET /admin/configs/{name}` | one as TOML |
| `POST /admin/configs/{name}/restore {"dry_run": true}` | what would change; `false` restores it |
| `GET /admin/manifest` / `POST {"toml", "dry_run"}` | the whole setup as one file / check or apply one |

`guard` example: `{"input": {"email": "redact", "iban": "block"}, "output": {"secret": "redact"}, "words_input": [], "words_output": [], "max_input_chars": 0}`.
Calls that every account has (chat, jobs, projects) are in the general guide, `GET /v1/help`.
