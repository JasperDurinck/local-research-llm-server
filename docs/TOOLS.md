# Own tools: let the model use your program

A tool is a function of yours that the model can call: look up a sample, run your prediction model, query a database. You describe it; the
model decides when to use it and fills in the arguments; the server calls your program and gives the answer back to the model.

```
question -> model -> "mic_lookup {strain: KP-014}" -> this server -> your program -> your API or database
answer   <- model <-  {"mic_mg_l": 8.0}            <- this server <- your program
```

## The quick way: Python

Copy `client/llm_tools.py` (one file, no packages) next to your code:

```python
from llm_tools import tool, serve

@tool("Look up the MIC of a strain for one antibiotic, in mg/L",
      strain="number of the strain, such as KP-014", antibiotic="name of the antibiotic, in English",
      keywords="mic resistant susceptible antibiotic strain")
def mic_lookup(strain: str, antibiotic: str = "cefepime"):
    value = lims.get_mic(strain, antibiotic)          # the API or code you already have
    if value is None:
        raise ValueError(f"no MIC for {strain}")      # the model reads this and can correct itself
    return {"strain": strain, "antibiotic": antibiotic, "mic_mg_l": value}

serve(9000, name="micro_lab", key="a long secret")
```

Start it, then choose **Connect a tool server** on the page Tools and enter `http://127.0.0.1:9000` and the key. After a change in your
program, connect again: tools are updated, and removed if they are gone. `examples/tool_server.py` is a working example.

An admin must first allow the address (Settings, Access and limits), because the server will send data to it.

## The format, for any language

Your program answers two requests. If you already have an API in another form, this small program in between is the connector.

**`GET /tools`** lists what you offer:

```json
{"name": "micro_lab", "tools": [{
  "name": "mic_lookup",
  "description": "Look up the MIC of a strain for one antibiotic, in mg/L",
  "parameters": {"strain": {"type": "string", "description": "number of the strain, such as KP-014"},
                 "antibiotic": {"type": "string", "description": "name of the antibiotic, in English"}},
  "required": ["strain"],
  "keywords": "mic resistant susceptible antibiotic strain",
  "read_only": true,
  "timeout": 15}]}
```

| field | meaning |
|---|---|
| `name` | 2-40 characters `a-z 0-9 _`. The model chooses by name and description, so make both clear |
| `description` | one or two sentences, at most 600 characters: what it does and what comes back |
| `parameters` | up to 12; `type` is `string`, `number`, `integer`, `boolean` or `array`; `enum` is allowed. Describe each with an example |
| `required` | the parameters that must be there |
| `keywords` | words in a question that call for this tool. Without them, the words of the description are used |
| `read_only` | `true` if it changes nothing. Otherwise the model only gets it when someone switches it on or names it |
| `timeout` | seconds, 15 if left out. At most what the admin allows: 60, or up to 3600 (Settings, Access and limits). For longer work, give one tool that starts it and one that asks how far it is |
| `tell_user` | `true`: your program gets the account name of whoever is asking, see below |

**`POST /tools/mic_lookup`** runs it. The body holds the arguments: `{"strain": "KP-014"}`.

- It worked: status 200 and a JSON object. Put units in the names (`mic_mg_l`) and leave out what the model does not need: it gets at most
  2500 characters, and reading costs time.
- It did not: status 400 and `{"error": "no MIC for KP-999; known strains start with KP- or EC-"}`. The model reads this text.
- The key arrives in the header you chose, by default `X-Tool-Key`. Check it.

## How the model gets to know a tool

Name, description and parameters are text in the prompt; nothing in the model changes, and it does not have to be loaded again.

| setting on the page Tools | what happens | cost |
|---|---|---|
| When needed (standard) | a tool is described in the question where its keywords come up | none for other questions |
| Always | all ticked tools are described at the start of the chat | about 100 tokens per tool, read once per chat |
| Off | none | none |

Programs choose per request: `"use_tools": ["mic_lookup"]`, a whole group `"micro_lab"`, `"auto"`, `"mine"` (what is ticked on the page), or
`{"auto": ["mic_lookup", "calculator"], "always": []}`. For fixed jobs, name the tools.

## Asking the person first

In the chat, a small bar above the text box appears when the model calls a tool that sends something to another address or can change something. It shows the tool,
where it goes and exactly what is sent. The time limit of the tool starts after the answer.

| choice | holds for |
|---|---|
| Allow once | this call |
| Always allow | this tool at this address, in all your chats; take it back on the page Tools. Not for tools that can change something |
| Allow all in this chat | every tool that only reads, in this chat |
| Allow in this chat | one tool that can change something, in this chat |
| Deny | the model is told, and goes on without it |

- Tools that work on this server only, such as the calculator, do not ask. An admin can also choose to ask only for tools that change something, or never (Settings, Chat).
- In an agent, whoever uses it is asked. After 30 minutes without an answer it counts as no.
- **Programs are not asked.** A program that has a person in front of it can do the same as the page: send `"tool_approval": {}` with a streamed request. An event with
  `tool_approval` (`id`, `name`, `arguments`, `host`, `changes`) then waits for `POST /v1/approvals/{id} {"allow": true, "remember"?: "tool" | "all" | "always"}`.
- It protects against mistakes, it is not an access right. What a tool may do at all is decided by your program and by the account it uses in a database.

## Who is asking

If people may see different data, set `tell_user`. Your program then gets the account name in the header `X-LLM-User`, and the agent, if there is one, in `X-LLM-Agent`:

```python
from llm_tools import tool, serve, user

@tool("Samples of the person who asks", tell_user=True)
def my_samples():
    return samples_of(user())          # None: not told, so give nothing
```

- The page shows people which tools get their name. Nobody can fill in another name here, also not with a header of their own.
- It is as safe as the key: anyone who has the key can call your program directly with any name. So let an admin or one agent hold the key, and refuse calls without it.

## A single address, without a tool server

If your API is simple, the model can call it directly: **Add one address** on the page, or

```bash
curl -X PUT http://127.0.0.1:8080/v1/tools/sample_status -H "Authorization: Bearer $KEY" -d '{
  "description": "Where a sample is and when its result is expected", "url": "http://127.0.0.1:9000/samples/{sample}", "method": "GET",
  "parameters": {"sample": {"type": "string", "description": "lab number"}}, "headers": {"X-Api-Key": "..."}}'
```

`{name}` in the address is filled in; other arguments go behind `?` (GET, DELETE) or in a JSON body. Redirects are not followed.

## Calls

| call | what it does |
|---|---|
| `POST /v1/tools/_import {"url", "headers"?}` | add or update all tools of a tool server |
| `GET /v1/tools`, `GET` / `PUT` / `DELETE /v1/tools/{name}` | all tools / one of your own |
| `POST /v1/tools/{name}` | run it without the model: the way to test it |
| `GET /v1/approvals`, `DELETE /v1/approvals?key=...` | what you always allow; ask again |
| `GET` / `PUT /v1/me/tools {"when", "tools": {name: true}}` | what is ticked on the page Tools |

## Keep in mind

- Check arguments in your program. A small model makes mistakes, and text it has read can try to mislead it.
- Say honestly whether a tool changes something (`read_only`, or `changes=True` in Python): what people are asked depends on it.
- Compute in the tool, not in the model: return the result, not the numbers to work with.
- Arguments go to your program as the model writes them, so they can hold what someone typed. Log with care.
