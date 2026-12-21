# local-research-llm-server

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/mascots-dark.gif"><img src="docs/mascots-light.gif" width="640" alt="The four mascots, moving: a phage, a bacterium, an amoeba and a pill"></picture></p>

Language models on your own machine, behind one API that people and programs can share. It runs on ordinary processors, so a small model is always
available for simple repetitive work and for testing code, also on spare capacity of a server or cluster. The same setup is made to use graphics cards
(GPU) for larger models; that part is built but not tested yet.

> **Research project. Not a medical device and not approved for clinical use.** It has no certification and no outside security review. Do not use it, or anything a model in it
> says, to diagnose, treat or decide about patients. Meant for research, development and testing.

This is the low-level layer: models, contexts, accounts, queue, limits and logs. Agents and applications are built on top of it.

![The chat page: a question to the agent Plate checker, the tool it used, and its answer in a table](docs/interface.png)

*A chat with an agent, with a made-up example. The ring below the message box shows how full the model's memory of the conversation is.*

![The page Agents, with four example agents and who they belong to](docs/agents.png)

*Agents: each has its own instructions, tools and notes, and can be shared with colleagues without giving them its keys.*

## Why it was made

Some places cannot use an outside AI service. In clinical research labs and on other sensitive systems, rules about data often mean that patient or study data may not leave
the institute, and that no outside AI agent may run on the cluster. The people there still want to try what a language model can do for their work, and to build and test tools with it.

This project gives them a simple way to do that: a model on their own machine, in a chat page that works like the ones people already know, and an API for their programs.
Examples of what it is meant for:

- **Data quality checks:** an agent that points out missing, odd or contradictory entries.
- **Feature extraction:** turn free text, such as notes and reports, into fixed fields.
- **Internal documentation:** ask questions about your own text files.
- **Database questions:** through an agent that can only ask what you allow ([docs/AGENTS.md](docs/AGENTS.md)).
- **Research and development:** try out models, instructions and tools before anything is used for real.

### Data governance and security, in short

- **Data stays local.** Questions, answers and files stay on the server. Only a tool can send something out, and only to an address that an admin has allowed.
- **Least access.** Each person has an account. An agent holds the key to a database, and the people who use it never see that key.
- **Traceable.** The server records who used which model and when, but not the text, unless an admin switches that on; the page then tells everyone. The owner of an agent sees
  who used which of its tools.
- **No outside agent needed.** An admin can set up and manage everything from the page or a terminal ([ADMIN_API.md](ADMIN_API.md)).

These are technical measures, not an approval. Your own data protection officer, ethics committee or IT security decides whether it may be used with sensitive data. The software
itself has no approval of any kind for clinical use.

## What it is for

**Small, well-defined text work on your own machine.** Prompts, answers and files stay there, unless a tool that an admin allowed calls another address.

| good use | why |
|---|---|
| Places where data may not leave the building | the model runs locally; nothing is sent to an outside AI service |
| Routine work | the same instructions for many inputs: sort, extract fields, summarise, put into a fixed format |
| Data quality checks | point out missing, odd or contradictory entries for a person to look at |
| A small model on top of your own tools | your code or predictive model gives the numbers; the language model calls it and puts the result into words |
| Testing code | a model is always there, without costs per call |

**Keep the job of the model narrow.** A small model reads, sorts and phrases well, but is easily wrong in calculations, facts it was not given and long reasoning. Let code or
a proven model do the numbers, use a fixed output format, let it answer "cannot tell", and have a person check what matters.

**Not for now:** hard open questions, long independent agents, any clinical use or decision about patients, decisions about safety, video and making pictures, and public access from the internet.

**With a lot more computing power** the same server can run larger models, and the limits above become wider. That is a later step: it has not been tested on a GPU or a real
cluster yet, and it would need more than is here now, such as several machines working together.

More about who can read what: [Security](#security).

Slides that explain it: [docs/slides.pdf](docs/slides.pdf).

- **API:** OpenAI-compatible, plus stored chats, context editing, JSON tasks, tools, profiles and background jobs.
- **Many inputs:** the same instructions for thousands of inputs, with a fixed output format, abstaining and probabilities ([docs/TASKS.md](docs/TASKS.md)).
- **Own tools:** the model can call your program, in one simple format ([docs/TOOLS.md](docs/TOOLS.md)).
- **Agents:** the model with its own name, instructions, tools, notes and people, and a private memory of each person. Colleagues can use a tool through it without getting its key ([docs/AGENTS.md](docs/AGENTS.md)).
- **Files and speech:** PDF, Word and text files with a question; pictures, speaking and reading aloud with a model that can. Each is a switch of the admin,
  off at first ([docs/MEDIA.md](docs/MEDIA.md)).
- **What is kept:** temporary chats that are never stored, deleting old chats by itself, or storing nothing at all. A page tells people where their data is and how it is protected, with
  facts that the server checks itself, as openly as the admin chooses.
- **First use:** the mascot shows people around, and an admin can let everyone agree to a few rules first. There is a standard text: use your own judgement, think about tools, research
  only unless approved. The server refuses everything until someone agrees, and keeps who agreed to which text (Settings, First use).
- **Messages:** people write to each other, one to one or in a group, if an admin switches it on. Only who is in a conversation can read it on the page or through the API.
- **Web page:** chat, tools, agents, model manager, usage, live status and all settings.
- **Shared use:** accounts, API keys, single sign-on, fair queue, limits per account, a log of every request.
- **Context tools:** count, edit, clear, sum up or trim a conversation.
- **Projects:** chats, text files with versions, saved results and instructions, alone or shared.
- **Filters** for personal data, secrets and words, in questions and answers.
- **Fake model** for testing code without waiting for a real one.

## Install

Linux, Python 3.11+, git and a C++ compiler. No root needed.

```bash
git clone <this repository> local-research-llm-server && cd local-research-llm-server
scripts/setup.sh                       # a few questions with a suggestion for each; then it installs, downloads a model, starts and checks
```

Rather have an AI assistant guide you? `scripts/setup.sh --ask-ai` prints a text to copy into one. `scripts/doctor.sh` says what is wrong and what to do.

| guide | for |
|---|---|
| [docs/GUIDE.md](docs/GUIDE.md) | everyone who uses it; also in the page, under your name, Guide |
| [docs/DATABASE.md](docs/DATABASE.md) | SQLite or PostgreSQL, and how each person only gets their own data |
| [docs/DEPLOY.md](docs/DEPLOY.md) | whoever installs and manages it: HTTPS, where data is and how to protect it, backups, new versions, moving |
| [ADMIN_API.md](ADMIN_API.md), [API_HANDOFF.md](API_HANDOFF.md) | all admin commands; the API for programs |

## Setup in one file

`scripts/manifest.sh export > manifest.toml` writes everything an admin configures: models with checksums, machine settings,
access, limits, sign-on, accounts and shared tools. `check` shows what a file would change, and `apply` applies it. Applying twice is safe, and
nothing is ever deleted. The same is on the page under Settings, Setup file.

To show the name of your own group or company, set it under Settings, Name, or in the file: `site_name` and `site_text` under `[access]`.

Secrets are never in that file. They live in `.env` (copy `.env.example`), and settings refer to them as `"env:NAME"`.

| what | where | in git |
|---|---|---|
| defaults of the machine, model catalogue | `config.env`, `models.toml` | yes |
| changes made by admins | `data/config.json`, `data/accounts.db` | no |
| secrets | `.env`, or `~/.config/local-llm/` | no |
| model files | `models/` | no |

## Configuring without the page, or with help from an AI assistant

- **Command line** (in the menu, under More): for people who do not want to go through all settings. "Copy the guide" gives one text for an AI assistant of your choice, for example one in
  the browser: how to write commands, what you may do, and what you have now. Say what you want, paste the whole answer back, and see in plain words what each command would do and what changes
  from what to what. Then run it, and undo it if you like. Commands run with your own rights, never more.
- **An admin decides** who else has this page and what can be done there (Settings, Command line, and per group under Groups; off at first). Keys, passwords and chats are never possible there.
  For admins the page also has the admin calls, and the present setup is saved before anything changes.
- **An assistant that can read web pages** can start at [llms.txt](llms.txt): [docs/CLI.md](docs/CLI.md) for users, [ADMIN_API.md](ADMIN_API.md) for admins.
- **Terminal:** `client/llmctl.py`, one file without dependencies: `llmctl.py status`, `run calls.txt`, `config save night`, `config restore night`.
- **Where no outside agent may run**, this is the way to use one anyway: it never touches the system, it only sees the text that you copy. You can read that text first.

## How it works

```
programs, browser -> gateway (Python, one process) -> one llama-server per loaded model (llama.cpp)
                     sign-in, queue, limits, log,       127.0.0.1 only, own internal key
                     tools, chats, web page
```

- Models load on the first request and unload when idle. A memory limit covers all of them together.
- One model computes at a time per device, because two on the same cores slow each other down badly.
- The queue goes by priority (web chat, API, background), then takes turns between accounts. One slot stays free of background work.
- A long prompt holds up new requests for the same model until it is read. Send long
  texts as background jobs, or leave out what the model does not need.
- Background jobs can be limited to certain hours and to when other programs leave the processor free.

| file | task |
|---|---|
| `gateway/app.py` | requests, loading and unloading, tool loop, stored chats |
| `gateway/tasks.py` | the same question for many inputs, batches, reading the shared part once |
| `gateway/scheduler.py`, `resources.py`, `bookings.py` | the queue; pausing, memory and copies; bookings |
| `gateway/auth.py`, `accounts.py` | sign-in, sessions, keys, sign-on; the database |
| `gateway/media.py`, `extract.py` | files, pictures and speech; a model that reads for models that cannot see; reading PDF and Word in a separate process |
| `gateway/agenda.py` | the calendar: closed times, computing power, what is planned |
| `gateway/storage.py` | the page Storage: database, backups, restarting |
| `gateway/db.py`, `dbtool.py` | SQLite or PostgreSQL, the rules per person; moving, backup |
| `gateway/history.py`, `safety.py`, `datainfo.py` | what is kept; how it is protected; the page Your data |
| `gateway/welcome.py` | rules at the first use, the tour |
| `gateway/talks.py` | messages between people |
| `gateway/cli.py`, `commands.py` | commands that people paste: the list, the guide, checking, running, undo |
| `gateway/webchats.py`, `live.py` | chats of the page: sharing, archive; answers that go on when the page is left |
| `gateway/admin.py`, `config.py`, `hub.py`, `manifest.py` | administration, settings, downloads, setup file |
| `gateway/policy.py`, `checks.py` | groups and limits; connection point for own checks |
| `gateway/tools.py`, `projects.py`, `context.py` | tools, profiles and jobs, context control |
| `gateway/compact.py`, `guard.py` | shortening conversations, filters |
| `gateway/workspaces.py`, `agents.py` | projects, files, sharing; agents with their people, notes and keys |
| `scripts/backend.sh` | starts a model server; the only place where CPU and GPU differ |
| `client/llm.py`, `llm_tools.py`, `fake_llm.py` | Python helper; offer your functions as tools; fake model for tests |
| `web/` | the page, plain JavaScript without a build step |

## CPU and GPU

`scripts/build.sh cpu` builds for this machine's processor. `scripts/build.sh gpu` builds a second server for NVIDIA cards, next to the first one; then
choose GPU per model on the Models page, or as the default under Machine. With several cards, models on different cards work at the same time
([docs/cluster.md](docs/cluster.md)). **The GPU path has only been tested with simulated cards:** it was written on a machine without one.

## Sharing the machine

These limits are always on; change them under Settings, Machine, and per account or group under Accounts:

| limit | default |
|---|---|
| memory of all models together (`MEM_CAP_GB`) | 20 GB; above it the newest model is stopped |
| memory left for other programs (`LEAVE_FREE_GB`) | 2 GB; idle models are unloaded first, a busy one only when almost nothing is left |
| processor cores (`CORES`) | 4 of them, 4-7 |
| computing time of one answer (`ANSWER_MAX_MIN`) | 60 minutes; waiting and pauses do not count |
| waiting requests (`MAX_QUEUE`) | 100; per account 4 at the same time |
| disk for models, and disk kept free (`MODELS_DISK_GB`, `DISK_FREE_GB`) | 50 GB, and 2 GB |
| tokens per account per day | no limit until an admin sets one |

By default the models use their cores freely. On a machine with other work they can **pause** for other programs, **leave memory free**, or use **only spare time**; on
a large one, a model can run in several **copies**. People can be put in **groups** by trust (limits, place in the queue, tools) and, if you switch it on,
**book** slots. Nothing of this shows until you use it. See [docs/cluster.md](docs/cluster.md), also for Slurm.

## Security

- Accounts cannot read each other's chats, tasks, jobs, profiles or request text, and there is no page or call that shows them to an admin. An admin who wants to can still get in: by
  giving an account a new key (that is in the admin log, and the old keys stop working), or as whoever manages the machine.
  Whoever can read the files on the server can read the database, so protect the machine itself.
- With PostgreSQL, the database itself also keeps people apart: a query without a filter still gives only one's own and shared rows ([docs/DATABASE.md](docs/DATABASE.md)).
- Keys, passwords and sessions are stored only as hashes. The browser session is a cookie that scripts cannot read.
- Prompts and answers are not logged unless an admin switches that on; the Usage page then says so to everyone.
- Files that people add are read in a separate process with limits. Pictures and sound only go to the models on this machine; addresses are never opened.
- The model can only call addresses that an admin has listed, and tools that change something only when the request names them.
  In the chat, people are asked before a tool sends or changes something ([docs/TOOLS.md](docs/TOOLS.md)).
- What admins change is written down: who, when, from what to what (Settings, Admin log).

### Network

The server listens on `127.0.0.1` only. To open it to a network, put a web server with HTTPS (nginx, Caddy) in front of it rather than
changing `HOST`: without HTTPS, passwords and keys travel unprotected. Set the public address under Single sign-on, so cookies are marked secure.

## Daily use

| command | |
|---|---|
| `scripts/gateway.sh start / stop / restart` | the server; `scripts/status.sh` shows what runs |
| `scripts/config.sh set KEY VALUE` | change a setting without the page |
| `scripts/doctor.sh` | what is fine, what is not, and what to do |
| `scripts/service.sh install` | start at boot and back up every night (cron, no root) |
| `scripts/db.sh` | which database is used; make or use a PostgreSQL, and back |
| `scripts/backup.sh` | back up accounts, chats and settings to `data/backups/`. Copy them to another disk too |
| `scripts/restore.sh` | list the backups; `--test` checks the newest one without changing anything; `restore.sh NAME` puts one back |
| `scripts/test.sh`, `scripts/test-ui.sh` | all tests, without a model and without touching the running server |

The full API is in [API_HANDOFF.md](API_HANDOFF.md), also served at `/v1/help`.

## Licence

[MIT](LICENSE). The models and [llama.cpp](https://github.com/ggml-org/llama.cpp) are not part of this repository and have their own licences; `models.toml` names the one of each model.
Found a security problem? Please report it privately (on GitHub: Security, Report a vulnerability), not in a public issue.
