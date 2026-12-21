# Running the server

For whoever installs and manages it. You need a Linux machine, Python 3.11 or newer, git and a C++ compiler. No root, no Docker.

## The short way

```bash
git clone <this repository> local-research-llm-server && cd local-research-llm-server
scripts/setup.sh
```

It looks at the machine, asks a few questions with a suggestion for each, and then installs, downloads a model, starts and checks everything. Press Enter each time and you have a good start.

| | |
|---|---|
| `scripts/setup.sh --yes` | no questions: takes every suggestion |
| `scripts/setup.sh --check` | only says what would happen |
| `scripts/setup.sh --example > answers.toml` | the answers as a file; then `scripts/setup.sh --answers answers.toml` |
| `scripts/doctor.sh` | what is fine, what is not, and what to do about it |

Run setup again whenever you like: it starts from what you have now.

## Let an AI assistant guide you

Nobody has to read all this. Copy the output of this command into an assistant you already use:

```bash
scripts/setup.sh --ask-ai
```

It tells the assistant what this machine is and which answers are possible. It asks you a few questions and gives you a file with answers. If something fails later, do the same with
`scripts/doctor.sh --ask-ai`. Both texts hold facts about the machine, but no names, addresses or secrets. The assistant never touches the machine: you run the commands.

After that, the page **Command line** does the same for all settings, agents and tools.

## The first admin

1. On the machine itself open `http://127.0.0.1:8080`. From your own computer, first open a tunnel: `ssh -N -L 8080:127.0.0.1:8080 you@machine`.
2. Choose "First start: create the admin", and enter the master key: `cat ~/.config/local-llm/key`.
3. Use your own admin account from then on. Keep the master key for emergencies.

## Open it to your group

The server only listens on the machine itself, on purpose. For colleagues, put a web server with HTTPS in front of it on the same machine:

```
# /etc/caddy/Caddyfile: Caddy gets and renews the certificate by itself
llm.example.org {
    request_body {
        max_size 40MB        # files that people add
    }
    reverse_proxy 127.0.0.1:8080
}
```

```
# or nginx, inside server { listen 443 ssl; ... }
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_buffering off;             # answers appear while they are written
    proxy_read_timeout 1h;
    client_max_body_size 40m;        # files that people add
}
```

Then, on the page: Settings, Single sign-on, "Address of this server": `https://llm.example.org`, also if you do not use sign-on. Cookies are then only sent over HTTPS.

**Do not** set `HOST=0.0.0.0` without HTTPS: passwords and questions would be readable on the network.

Let people in: Settings, Accounts, Invites, or let them register and approve them. For a whole organisation: Settings, Single sign-on.

## Where data is, and how to protect it

| what | where |
|---|---|
| accounts, chats, agents, messages, the text of documents | `data/accounts.db`, one SQLite file; or PostgreSQL |
| pictures and scanned pages | the same file, or the folder `FILES_DIR` in `.env` |
| machine settings | `data/config.json` |
| secrets | `.env` and `~/.config/local-llm/` |
| backups | `data/backups/`, the newest 14 |
| models | `models/` |

**This program does not encrypt its files.** Whoever can read them as this user or as root can read the chats. So:

1. **Put the folder on an encrypted disk** (LUKS), or ask the managers of the machine whether it is. This matters most.
2. **Give it its own user** on the machine, that nobody else uses, for example `llm`.
3. **Copy the backups** to another, encrypted place. A copy on the same disk does not help if the disk is lost. Pictures in `FILES_DIR` and the secrets are not in them.
4. **Do not use patient data** before your data protection officer has agreed. This is research software without approval for clinical use.

People can see all this themselves, as openly as you choose: Settings, Data notice. The server checks the facts, and you add what it cannot know.

## PostgreSQL instead of a file

For a group or data that matters: `scripts/db.sh create` makes a closed-off PostgreSQL and moves everything into it; `scripts/db.sh use URL` takes one that runs already. The database itself then only gives each
person their own and shared data. All about it: [DATABASE.md](DATABASE.md).

## What to keep, and for how long

Settings, Chats and history:

| choice | |
|---|---|
| people choose (standard) | normal chats are kept; a temporary chat is never stored |
| always kept | no temporary chats |
| never | every chat is temporary, nothing is stored |

You can also delete chats that nobody used for a number of days. Elsewhere: messages (Settings, Messages), the request log (Access and limits), what admins changed (Admin log). The request log holds
no texts unless you switch that on.

## Every day

On the page: **More, Storage**. It shows how the database does and what takes the room, makes and checks a backup, and restarts the database or the server. A backup cannot be
downloaded there, because it holds the chats of everyone. In a terminal:

| | |
|---|---|
| `scripts/status.sh` | what runs |
| `scripts/gateway.sh start` / `stop` / `restart` | the server |
| `scripts/service.sh install` | start with the machine, and a backup every night |
| `scripts/backup.sh` | a backup now |
| `scripts/restore.sh --test` | is the newest backup good? `scripts/restore.sh NAME` puts one back |
| `logs/gateway.log` | what went wrong |

## Closing for maintenance, and other plans

Switch it on under Settings, Calendar. Then **More, Calendar, Add**:

| what | does |
|---|---|
| Closed | really closes: nobody but admins can use a model, background work waits. An answer that has begun is finished. Nothing is restarted or shut down for you. |
| Computing power | only tells people, for example "40% of the processor, every weekday from 9 to 17". To really limit it, use Settings, Machine. |
| Something else | only tells people |

Each can repeat daily, on weekdays or weekly. Closed times and less computing power appear at the top of every page, 24 hours ahead unless you choose otherwise. Times are those of the server's clock.

## A new version

```bash
scripts/backup.sh
git pull
scripts/install.sh            # only does what is missing
scripts/gateway.sh restart
scripts/doctor.sh
```

Back to the old one: `git checkout v0.10.0` (for example), restart, and if needed `scripts/restore.sh NAME`.

## On a cluster, or with graphics cards

[cluster.md](cluster.md): sharing a machine with other work, Slurm, and several cards. `scripts/build.sh gpu` builds for NVIDIA cards. Cards and Slurm have only been tested with stand-ins so far.

## Move to another machine

1. `scripts/backup.sh` on the old one.
2. On the new one: clone, `scripts/install.sh`, then copy `.env`, `~/.config/local-llm/`, `data/backups/` and, if you use it, the folder `FILES_DIR`.
3. `scripts/restore.sh NAME`, and download the models on the page Models.

To make the same setup without the data: `scripts/manifest.sh export > setup.toml`, and on the new machine `scripts/install.sh setup.toml`.

## All settings from a terminal

`python client/llmctl.py run calls.txt` runs the commands of [ADMIN_API.md](../ADMIN_API.md). `scripts/manifest.sh` writes and applies the whole setup as one file.
