# The database

| | SQLite (the standard) | PostgreSQL |
|---|---|---|
| what it is | one file, `data/accounts.db` | a database server, of its own or one that runs already |
| set up | nothing to do | one command |
| who can read what | checked by this program | checked by this program, **and once more by the database itself** |
| good for | one person, a small group, trying it out | a group, data that matters, an institute that manages its databases centrally |

Everything works the same with both, for users too. You can go from one to the other and back at any time.

## A PostgreSQL of its own: closed off

```bash
scripts/db.sh create
```

That is all. It makes a PostgreSQL in `data/postgres`, moves everything into it, and starts the server again. It needs the programs of PostgreSQL 13 or newer on the machine, not a running
server: `sudo apt install postgresql`. Without root: put them in a folder of yours and write `PG_BIN=/that/folder/bin` in `.env`.

- **No network at all.** Its only door is a socket in a folder that only the account of this program can open, with a long random password on top.
- The server uses a database user **without special rights**. If someone gives it one that may read everything, the server refuses to start.
- It starts and stops together with the server.
- Its own log holds no texts of people.

## One that runs already

1. Give its manager the output of `scripts/db.sh sql`: a user without special rights, and an empty database that nobody else can open.
2. `scripts/db.sh use 'postgresql://llm:PASSWORD@db.example.org/llm?sslmode=verify-full'`

Over a network the connection must be encrypted; without `sslmode` `verify-full`, `verify-ca` or `require` it is refused. Use a direct connection, or a pooler in *session* mode: the server tells the
database for each statement whom it is for, and *transaction* mode would mix that up. One database is for one server; a second one is refused.

The address with the password is kept in `.env`, which only its owner can read. Give the server its own account on the machine, and nobody else can read it.

## Each person only their own

For every request the server tells the database for whom it works. Rules in the database (row level security) then decide which rows exist for that person:

| | who can see it |
|---|---|
| chats and the files in them | its owner, and people it is shared with |
| agents, their notes | the people of the agent |
| what an agent remembers about someone | only that person |
| projects and their files | the members |
| messages between people | who is in the conversation |
| jobs, batches, tasks, the text in the request log | only who made them |
| tools | its owner, people of an agent that has the tool, and everyone if an admin shared it |

- Before someone's sign-in is checked, no rows of people exist at all.
- So a mistake in a query of this program gives nothing, instead of something of someone else. `tests/test_db.py` checks this with queries that have no filter at all.
- The rules also hold for the owner of the tables. Names of accounts, settings, rights and bookings have no such rules: they hold no texts of people.

**What it does not do.** It is a second lock, not a vault. The program itself can do work for anyone, so whoever can change the program, or reads the password in `.env`, gets past it. The same holds
for the managers of the database. And the files on the disk are not encrypted by it: use an encrypted disk ([DEPLOY.md](DEPLOY.md)).

## Moving, backups

- `scripts/db.sh create`, `use` and `back` first make a backup, then move everything in one go, and count every table afterwards. If anything goes wrong, nothing has changed.
- The old database stays until you delete it. After a move from SQLite that is `data/accounts.db.<date>.old`: it holds everything in readable form.
- `scripts/backup.sh` always makes one SQLite file, whatever database you use. So a backup of one can be put back into the other. `scripts/restore.sh --test` checks the newest one.
- `scripts/db.sh status` says what is used, and whether the rules are in place.

## Files

The text of documents is in the database. So are pictures, unless you give them a folder of their own with `FILES_DIR` in `.env`, for example on a larger or encrypted disk. That is wise when many people add
many pictures. Include that folder in your backups: `backup.sh` does not.

## For developers

The SQL is written once, in what both databases understand; `gateway/db.py` translates the few differences and holds the rules. A new table needs a line in `SEE` there (or in `OPEN`, if it holds nothing of people); a test
fails without it. Run the tests on PostgreSQL with `LLM_TEST_PG="host=/folder/of/the/socket user=boss dbname=postgres" scripts/test.sh`: `boss` is a superuser, and there is a role `llm` without rights.
