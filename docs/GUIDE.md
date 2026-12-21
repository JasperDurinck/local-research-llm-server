# Using the server

A place to work with language models that run on a machine of your own group. No account at an AI company, and nothing to install: you open a page in your browser.

## In one minute

1. Open the address you got, and sign in. If you are new, choose "Create an account" and enter the code from your admin.
2. Go to **Chat** and ask something. The first answer takes longer, because the model has to be loaded.
3. Check what matters. A model can be wrong, also when it sounds sure.

The mascot can show you everything: click your name at the bottom left, then **Show me around**.

## What is it good for?

| good | less good |
|---|---|
| shorten, rewrite, translate, put in a table | facts that you did not give it |
| find what is missing or odd in a text you paste | calculating in its head: let it use the calculator |
| turn free text into fixed fields | long reasoning with many steps |
| explain code or a message | deciding anything about patients: not allowed without approval |

**Ask like you would ask a colleague.** Say what you want, paste the text it is about, and say what the answer should look like: "Make a table with sample, date and problem.
If something is not in the text, write: not given."

## Your chats

- They are private. With ⋯ next to a chat you can rename, share, archive or delete it.
- **Temporary chat:** the button in a new chat. It is never stored on the server, and gone when you close the page. No agent remembers it.
- **Share:** people you add read the whole chat and can write in it.
- The circle with a percentage shows how full the model's memory is. Near 100%: Options, Shorten, or start a new chat.

## Files, pictures and speech

Drag a file into the window, or use the paper clip. You see only what your server can do. Of a document only the text is kept. A picture needs a model that can look at pictures,
or your admin lets another model read it first: then click **Check what was read**, because it can misread numbers.
More: [Files and speech](MEDIA.md).

## Agents

An agent is the model with one job: its own instructions, tools and memory. Make one for something you do often, on the page **Agents**, and share it with colleagues.

- It remembers what matters about your work. Only you see that; on its page you can read it and let it forget.
- It can use a tool with a key, for example for a database, without you or your colleagues seeing that key.

More: [Agents](AGENTS.md).

## When the model wants to use a tool

A small bar asks you first if a tool sends something to another address or can change something. It shows exactly what is sent. Allow it once, always, or not. What stays on the server, such as the
calculator, does not ask.

## Projects and messages

- **Projects** keep chats, files and results together, alone or with others.
- **Messages** are between people, if your admin switched them on. No model reads along.
- **Calendar** (under More, if your admin switched it on): per day, week or month, when the server is closed, how much computing power there is, when background work runs, and what is booked.
  A line at the top of every page tells you about a closing ahead of time.

## Where is my data?

Click your name, then **Your data**. It says what is kept, for how long, who can read it, how it is protected, and what can go to other systems. The server checks the facts itself, and also
says what is not so good. The short version:

- What you write stays on the server, unless you let a tool send something elsewhere.
- Other people cannot read your chats, and admins cannot on these pages. Whoever manages the machine itself could open the files.
- Only enter what you are allowed to use here. Ask your admin when in doubt.

## No wish to look for settings?

If your admin opened it: **More, Command line**. Copy the guide, paste it in an AI assistant you already use, say what you want, and paste its answer back. You see in plain words what it will do before
it runs.

## If something does not work

| you see | do this |
|---|---|
| "Waiting in line" | someone else is first; it goes on by itself |
| "Loading" | the model is being loaded, up to a few minutes for a large one |
| "This conversation no longer fits" | Options, Shorten, or a new chat |
| the answer stops in the middle | Continue, under the answer |
| the answer is nonsense | ask again in a new chat, shorter and more precise, or choose another model |
| "The server is closed until ..." | an admin planned this; your chats can still be read, and background jobs start by themselves afterwards |
| "The connection was lost" | wait: the server goes on, and the page picks it up |

Anything else: ask your admin, and say at what time it happened.

## For your own programs

Make a key under Settings, API keys. It speaks the OpenAI format, so most libraries work: see the page **API**.
