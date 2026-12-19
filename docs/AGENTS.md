# Agents: share a narrow access without sharing the key

An agent is the model with its own name, instructions, tools, memory, notes and people, for one kind of work. You make it on the page **Agents**, invite
colleagues, and they choose it at the start of a chat.

```
colleague -> agent -> tool (with your key) -> your program -> database
                 the key stays on the server: not in the chat, not told to the model, not shown to the colleague
```

## An agent that can read a database

1. **A program with fixed questions.** Copy `examples/db_tool.py` and write one function per question, such as "look up one sample". Give it a database
   account that can only read, and only the tables or views it needs.
2. **Connect it.** Page Tools, Connect a tool server, with its address and key. An admin must have allowed the address.
3. **Make the agent.** Page Agents, New agent: instructions, and tick only the tools it needs.
4. **Invite people.** They can use the agent at once, and no longer as soon as you take them out.

Do not let the model write free database commands. Whoever may use an agent can let it call its tools with any value, on purpose or because a text they
pasted misled the model. The safe limit is what the program and its database account allow, not what the instructions say.

## Who may do what

| | uses it | can change it | owner |
|---|---|---|---|
| talk to it, read notes, add notes | yes | yes | yes |
| change instructions, pin notes, make keys for programs | | yes | yes |
| choose the tools, invite people, see which tools were used, delete it | | | yes |

- The tools are those of the **owner**. If an admin removes an address, or the owner's account is disabled, the agent loses them at once. If the owner's
  account is deleted, the first person who can change it becomes owner, without the old tools.
- Before a tool sends or changes something, the person who uses the agent is asked ([TOOLS.md](TOOLS.md)). A tool can be told who that person is.
- Tokens, models and filters are those of the person who asks.
- Everyone who uses the agent sees its instructions, what its tools were asked in their own chats, and the answers.
- Admins of this server do not get into an agent by being admin. Whoever can read the files of the server can read the keys in them.

## What it remembers

An agent knows its name and its work, and it has a **memory of each person** it talks to. When you tell it something that still matters next time, such as a
preference, a decision or a fixed setting, it saves one short sentence by itself. You see this in the chat ("Remembered: ..."), and it reads its memory at the start of each new chat.

- **Private per person.** Nobody else can read it: not the other people of the agent, not its owner, not an admin through the page or the API.
- **Yours to change.** On the page of the agent, "What it remembers about you": add something, let it forget one thing, or everything. Or just tell it in the chat.
- In a chat that you **share**, the memory is not used, because the others read along. A key for programs never opens it either.
- It holds 4000 characters, because the model reads all of it; when it is full, the oldest goes. The same thing twice is kept once. If something new may have made something older untrue, the agent
  is told so, and can remove it.
- **Shortening a chat:** the agent first gets a chance to save what still matters from the part that goes.
- It can be switched off per agent (Edit, "Remembers"), and by an admin for all agents.
- A small model misses things and sometimes saves something useless. Look at the list now and then, and put what must always hold in the instructions.

Why a tool, and not marks in the text or a question after each answer? We tried all three with a small model. It mostly forgot the marks, and when asked afterwards it always found something to
write down, also when there was nothing, and sometimes something untrue. `bench/memory_live.py` repeats the test for your model.

From a program: `"agent": "a_..."` uses the memory of the account whose key you use; `"memory": false` leaves it out. `GET`, `POST {"text"}`, `DELETE /v1/agents/{id}/memory` and `DELETE .../memory/{number}`.

## Notes and chats

- **Notes** are shared by everyone who uses the agent. It can search them, and add one when asked, if you allow that. **Pinned** notes are in every
  conversation, so keep them short (4000 characters together).
- **Chats** are private. Share one with ⋯, Share; "Add everyone of this agent" adds the people it has now. They can then read it and write in it.
- All of this is stored in the one database file of this server (SQLite, `data/accounts.db`), and is in its backups.

## What an admin can switch off

Settings, Agents: remembering people, notes for everyone, inviting colleagues, and keys for programs. What is off disappears for everyone; what people already have in a memory stays visible to
them until they delete it. In the API: `PUT /admin/settings {"agent_can": {"memory": false}}`.

## From a program

Make a key on the page of the agent. It opens this one agent and nothing else: no chats, no settings, no other tools. Any OpenAI library works:

```python
from openai import OpenAI
agent = OpenAI(base_url="http://127.0.0.1:8080/v1", api_key="llma_...")
r = agent.chat.completions.create(model="", messages=[{"role": "user", "content": "Which samples failed this week?"}])
print(r.choices[0].message.content)
```

With your normal key, name the agent: `"agent": "a_..."` in the body of `POST /v1/chat/completions` or of a background job. Leave out `use_tools`: an agent
brings its own. With a fixed answer format (`response_format`) it works without tools.

| call | what it does |
|---|---|
| `GET` / `POST /v1/agents` | those you can use / make one: `name`, `description`, `instructions`, `tools`, `notes` (`off`, `read`, `write`), `model`, `icon` |
| `GET` / `PATCH` / `DELETE /v1/agents/{id}` | one agent |
| `PUT` / `DELETE /v1/agents/{id}/people/{account}` | `{"role": "user"}` or `"editor"`; take out, or leave |
| `GET` / `POST /v1/agents/{id}/notes`, `PATCH` / `DELETE .../notes/{n}` | notes; `?q=words`; `{"pinned": true}` |
| `POST /v1/agents/{id}/keys`, `DELETE .../keys/{id}` | keys for programs |
