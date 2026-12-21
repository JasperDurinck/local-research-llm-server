"""Steps in a row (a workflow), each with its own model: a scan becomes text, the text becomes fields, the fields become a summary.
   python workflow.py FILE.pdf|.png|.jpg [--reader-only]        needs nothing but Python

Your program decides the order, so it does the same every time, and you can see what each step made. That is more reliable than letting a
small model plan. Copy this file and change FIELDS and the two instructions. A step can also be an agent ("agent": "a_...") or use tools ("use_tools")."""
import base64, json, os, re, sys, urllib.error, urllib.request
from pathlib import Path

KEY = os.environ.get("LOCAL_LLM_KEY") or (Path.home() / ".config/local-llm/key").read_text().strip()
URL = os.environ.get("LOCAL_LLM_URL", "http://localhost:8080/v1")
MODEL = os.environ.get("LOCAL_LLM_MODEL")          # for step 2 and 4; empty = the standard model
KIND = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
FIELDS = {"type": "object", "additionalProperties": False, "required": ["title", "date", "values"], "properties": {
    "title": {"type": "string", "maxLength": 200}, "date": {"type": ["string", "null"], "maxLength": 40},
    "values": {"type": "array", "maxItems": 40, "items": {"type": "object", "additionalProperties": False, "required": ["name", "value"],
               "properties": {"name": {"type": "string", "maxLength": 80}, "value": {"type": "string", "maxLength": 40}}}}}}


def call(path, body):
    r = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(r, timeout=3600))
    except urllib.error.HTTPError as e:
        sys.exit(f"{path}: {json.load(e)['error']['message']}")


def read(path):
    """Step 1: the text of every page. Scans are read by the model the admin chose for that; pages with real text need no model."""
    data = f"data:{KIND[path.suffix.lower()]};base64,{base64.b64encode(path.read_bytes()).decode()}"
    part = {"type": "file", "file": {"filename": path.name, "file_data": data}} if path.suffix.lower() == ".pdf" else {"type": "image_url", "image_url": {"url": data}}
    return call("/read", {"part": part})["pages"]


def fields(text):
    """Step 2: always in the form of FIELDS."""
    task = {"instructions": "Take the title, the date and the measured or counted values from the document. Copy every number exactly. Use only what is in the text; date is null if there is none.",
            "schema": FIELDS, "max_tokens": 1500, **({"model": MODEL} if MODEL else {})}
    r = call("/tasks/_inline/run", {"task": task, "inputs": [text]})["results"][0]
    return r.get("output") or sys.exit(f"step 2 gave no answer: {r}")


def unsupported(f, text):
    """Step 3 is plain code, not a model: which values are not literally in the text?"""
    flat = re.sub(r"\s+", " ", text)
    return [v for v in f["values"] if re.sub(r"\s+", " ", v["value"]).strip() not in flat]


def summary(f):
    """Step 4: sees only the checked fields."""
    facts = "\n".join([f"Title: {f['title']}", f"Date: {f['date']}", *(f"{v['name']}: {v['value']}" for v in f["values"])])
    body = {"messages": [{"role": "user", "content": f"{facts}\n\nWrite two or three full sentences for a colleague that sum this up. Copy numbers exactly and add nothing."}],
            "max_tokens": 300, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False}, **({"model": MODEL} if MODEL else {})}
    return call("/chat/completions", body)["choices"][0]["message"]["content"]


if __name__ == "__main__":
    if len(sys.argv) < 2 or Path(sys.argv[1]).suffix.lower() not in KIND:
        sys.exit(__doc__)
    pages = read(Path(sys.argv[1])); text = "\n\n".join(p["text"] for p in pages)
    by = {p["read_by"] for p in pages if p["read_by"]}
    print(f"1. text of {len(pages)} page(s)" + (f", read by {', '.join(by)}: compare it with the scan" if by else "") + f"\n{text}\n")
    if "--reader-only" in sys.argv:
        sys.exit()
    f = fields(text); print("2. fields\n" + json.dumps(f, indent=1, ensure_ascii=False) + "\n")
    bad = unsupported(f, text); f["values"] = [v for v in f["values"] if v not in bad]
    print(f"3. check: {len(f['values'])} values are in the text" + (f"; left out, because they are not: {bad}" if bad else "") + "\n")
    print("4. summary\n" + summary(f))
