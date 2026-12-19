"""The commands of the page Command line for everyone, in one list: the guide for an assistant, the check before something runs and
docs/CLI.md are all made from it.   python3 gateway/commands.py > docs/CLI.md"""
import re

AREAS = {"look": "look things up", "agents": "agents and their notes", "memory": "what agents remember about me", "tools": "tools", "projects": "projects and files", "tasks": "tasks and profiles", "account": "my own limit"}
# kind: read; change; share = gives other people or programs access, or sends something out; delete = gone for good
# area, call, kind, what it does in words ({} = name of the thing), body and remarks
LIST = [
    ("look", "GET /v1/me", "read", "Show my rights and limits", ""),
    ("look", "GET /v1/models", "read", "List the models", ""),
    ("look", "GET /v1/usage", "read", "Show what I used", "`?days=30`"),
    ("look", "GET /v1/load", "read", "Show how busy the machine is", ""),
    ("look", "GET /v1/queue", "read", "Show my place in the queue", ""),
    ("agents", "GET /v1/agents", "read", "List my agents", "gives the `id` of each"),
    ("agents", "GET /v1/agents/{id}", "read", "Show the agent {}", "instructions, tools, people"),
    ("agents", "POST /v1/agents", "change", "Make a new agent", '`{"name", "description": one sentence, "instructions": text, "tools": [names of own tools], "memory": true, "notes": "off" / "read" / "write", "icon": "phage" / "bacterium" / "amoeba" / "drug", "model": name or null}`. Only name and description are needed'),
    ("agents", "PATCH /v1/agents/{id}", "change", "Change the agent {}", "the same fields; what is left out stays"),
    ("agents", "DELETE /v1/agents/{id}", "delete", "Delete the agent {}, with its notes, for everyone", ""),
    ("agents", "GET /v1/agents/{id}/notes", "read", "Read the notes of the agent {}", ""),
    ("agents", "POST /v1/agents/{id}/notes", "share", "Add a note for everyone who uses the agent {}", '`{"text"}`'),
    ("agents", "PATCH /v1/agents/{id}/notes/{note}", "change", "Pin or unpin a note of the agent {}", '`{"pinned": true}`: a pinned note is in every conversation'),
    ("agents", "DELETE /v1/agents/{id}/notes/{note}", "delete", "Delete a note of the agent {}", ""),
    ("agents", "PUT /v1/agents/{id}/people/{account}", "share", "Give someone access to the agent {}", '`{"role": "user" or "editor"}`'),
    ("agents", "DELETE /v1/agents/{id}/people/{account}", "delete", "Take someone out of the agent {}", ""),
    ("memory", "GET /v1/agents/{id}/memory", "read", "Show what the agent {} remembers about me", ""),
    ("memory", "POST /v1/agents/{id}/memory", "change", "Let the agent {} remember something about me", '`{"text"}`, at most 300 characters'),
    ("memory", "DELETE /v1/agents/{id}/memory/{number}", "delete", "Let the agent {} forget one thing", ""),
    ("memory", "DELETE /v1/agents/{id}/memory", "delete", "Let the agent {} forget everything about me", ""),
    ("tools", "GET /v1/me/tools", "read", "List my tools and which are on", ""),
    ("tools", "PUT /v1/me/tools", "change", "Choose which tools my chats use", '`{"tools": {name: true or false}}`, and if it should change also `"when": "auto" (when needed) / "always" / "off"`; what is left out stays'),
    ("tools", "GET /v1/tools/{name}", "read", "Show my tool {}", ""),
    ("tools", "PUT /v1/tools/{name}", "share", "Add or replace my tool {}, which sends what the model asks to an address", '`{"description", "url": "http://host:port/path/{x}", "method": "GET", "parameters": {"x": {"type": "string", "description"}}, "required": ["x"], "read_only": true, "timeout": 15}`. The address must be allowed by an admin. Never write a key here: the person adds it on the page Tools'),
    ("tools", "DELETE /v1/tools/{name}", "delete", "Delete my tool {}", ""),
    ("tools", "GET /v1/approvals", "read", "List the tools I always allow", ""),
    ("tools", "DELETE /v1/approvals", "change", "Ask me again before a tool is used", "all of them, or one with `?key=`"),
    ("projects", "GET /v1/projects", "read", "List my projects", ""),
    ("projects", "GET /v1/projects/{id}", "read", "Show the project {}", ""),
    ("projects", "POST /v1/projects", "change", "Make a new project", '`{"name", "instructions"}`'),
    ("projects", "PATCH /v1/projects/{id}", "change", "Change the project {}", '`{"name", "instructions"}`'),
    ("projects", "DELETE /v1/projects/{id}", "delete", "Delete the project {}, with its files, for everyone", ""),
    ("projects", "POST /v1/projects/{id}/files", "change", "Add a text file to the project {}", '`{"name", "text"}`; an existing name gets a new version'),
    ("projects", "PUT /v1/projects/{id}/members/{account}", "share", "Give someone access to the project {}", '`{"role": "viewer" or "editor"}`'),
    ("projects", "DELETE /v1/projects/{id}/members/{account}", "delete", "Take someone out of the project {}", ""),
    ("tasks", "GET /v1/tasks", "read", "List my tasks", ""),
    ("tasks", "GET /v1/tasks/{name}", "read", "Show the task {}", ""),
    ("tasks", "PUT /v1/tasks/{name}", "change", "Store the task {}", '`{"instructions", "schema": JSON Schema of the answer, "examples": [{"input", "output"}], "max_tokens": 80, "abstain": true}`: the same question for many inputs. `abstain`: the model may say that it cannot tell. Many inputs go through the API: `POST /v1/batches`'),
    ("tasks", "POST /v1/tasks/{name}/run", "read", "Run the task {}", '`{"input"}` or `{"inputs": [...]}`, at most 20 here'),
    ("tasks", "DELETE /v1/tasks/{name}", "delete", "Delete the task {}", ""),
    ("tasks", "GET /v1/profiles", "read", "List my profiles", ""),
    ("tasks", "GET /v1/profiles/{name}", "read", "Show the profile {}", ""),
    ("tasks", "PUT /v1/profiles/{name}", "change", "Store the profile {}", '`{"description", "system": instructions, "info": background text, "model", "max_tokens", "temperature"}`: saved instructions for programs'),
    ("tasks", "DELETE /v1/profiles/{name}", "delete", "Delete the profile {}", ""),
    ("account", "PUT /v1/me/limit", "change", "Set my own limit", '`{"tokens_per_day": 50000}`; 0 = none. It can only be stricter than the limit of the admin'),
]
_RX = [(a, m, re.compile("^" + re.sub(r"\\{\w+\\}", "([^/?]+)", re.escape(p)) + "$"), k, t) for a, c, k, t, _ in LIST for m, p in [c.split(" ")]]


def find(method, path):
    """(area, kind, words, name in the path or None) of a call, or None if it is not in the list."""
    p, _, q = path.partition("?")
    for a, m, rx, k, t in _RX:
        if m == method and (hit := rx.match(p)) and (not q or m == "GET" or p == "/v1/approvals"):
            return a, k, t, hit.group(1) if hit.groups() else None
    return None


RULES = """You help someone who uses local-research-llm-server, a server for language models on their own machine, with a web page and an API. You cannot
reach it. You write commands; the person pastes your answer on its page Command line, sees in plain words what each line does, and runs it.

**How to answer**

- First ask what you need to know, if the wish is not clear. One or two short questions, no more.
- Then give all commands in **one code block**, one per line: `METHOD /path {JSON}`. The JSON may run over several lines. Lines that start with `#` are
  comments: say there in a few words why.
- Use only commands from the list below. Nothing else will run.
- `$id` stands for the id of the last agent or project that was made in the same block. So you can make an agent and go on with it in the lines after it, also after
  adding a note or a memory.
- For another person, use their account name on the server. If you do not know it, ask.
- Change only what was asked. To change something you have not seen, first give only the `GET` line and ask for the result; there is a button to copy it.
- Never write passwords, API keys or personal data of patients in a command, and do not ask for them.
- After the code block, say in one or two sentences what will be different.

**Example**

```
# an agent for checking sample notes
POST /v1/agents {"name": "Note checker", "description": "Checks notes of lab samples", "instructions": "Name what is missing or odd in a note. If you are not sure, say so."}
# it should know this from the start
POST /v1/agents/$id/memory {"text": "Wants concentrations in mg/L."}
```

**Good to know for agents:** the models here are often small. Give an agent one narrow job and short, concrete instructions, tell it to say when it is not sure, and
give it only the tools it needs. Let a tool do calculations and comparisons.
"""


def table(areas):
    out = []
    for a, title in AREAS.items():
        rows = [x for x in LIST if x[0] == a]
        if a in areas and rows:
            out += [f"### {title[0].upper() + title[1:]}", "", "| command | what it does |", "|---|---|"] + [
                f"| `{c}` | {t.replace(' {}', '')}{'. ' + d if d else ''} |" for _, c, _, t, d in rows] + [""]
    return "\n".join(out)


def guide(areas):
    return f"# Commands for local-research-llm-server\n\n{RULES}\n## Commands\n\n{table(areas)}"


if __name__ == "__main__":
    print("<!-- made by: python3 gateway/commands.py > docs/CLI.md -->\n" + guide(AREAS), end="")
