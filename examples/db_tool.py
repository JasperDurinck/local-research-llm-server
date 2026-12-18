"""A tool server for one database, read only: the program between an agent and your data. Standard library only.

    DB_FILE=samples.db TOOL_KEY="a long secret" python3 examples/db_tool.py        (without DB_FILE: a small example database)

Then, on the page Tools: Connect a tool server, http://127.0.0.1:9100, with the key. On the page Agents: give the tools to an agent and
invite people. They can ask the agent about samples; they never get the key or the database.

Why fixed questions and not "let the model write SQL": whoever may use the agent can let it call these functions with any value. So each
function is one question that everybody in the group may ask, with its values passed separately (?), a limit on the rows, and a connection
that cannot write. For PostgreSQL or MySQL do the same, with a database account that may only SELECT from the views you choose.
"""
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
from llm_tools import serve, tool

FILE = os.environ.get("DB_FILE", "/tmp/example_samples.db")


def example(path):
    d = sqlite3.connect(path)
    d.executescript("""CREATE TABLE IF NOT EXISTS samples(id TEXT PRIMARY KEY, species TEXT, taken TEXT, status TEXT, note TEXT);
        INSERT OR IGNORE INTO samples VALUES('KP-014','Klebsiella pneumoniae','2026-12-01','measured','repeat, first spot was empty'),
        ('EC-201','Escherichia coli','2026-12-03','waiting',''), ('KP-015','Klebsiella pneumoniae','2026-12-04','failed','label unreadable');""")
    d.commit()
    d.close()


def rows(sql, *values):
    d = sqlite3.connect(f"file:{FILE}?mode=ro", uri=True, timeout=5)       # read only, whatever the SQL says
    d.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in d.execute(sql, values).fetchmany(20)]
    finally:
        d.close()


@tool("Look up one sample: species, date, status and note", sample="number of the sample, such as KP-014", keywords="sample status note")
def sample_lookup(sample: str):
    r = rows("SELECT * FROM samples WHERE id=?", sample.strip().upper())
    if not r:
        raise ValueError(f"no sample {sample}")
    return r[0]


@tool("List samples with one status, newest first, at most 20", status="waiting, measured or failed", keywords="samples list waiting failed measured")
def samples_with_status(status: str):
    r = rows("SELECT id, species, taken, note FROM samples WHERE status=? ORDER BY taken DESC", status.strip().lower())
    return {"count": len(r), "samples": r}


if __name__ == "__main__":
    if "DB_FILE" not in os.environ:
        example(FILE)
    if len(key := os.environ.get("TOOL_KEY", "")) < 12:
        sys.exit("set TOOL_KEY to a secret of at least 12 characters")
    serve(int(os.environ.get("PORT", 9100)), name="samples", key=key)
