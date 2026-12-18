"""A connector: puts an API you already have behind the standard tool format, so the model can use it.
   python examples/tool_server.py      then add http://127.0.0.1:9000 with header X-Tool-Key = demo-key on the page Tools.
The "database" here is invented demo data. Replace the bodies of the functions by calls to your own API."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
from llm_tools import serve, tool

DEMO = {("KP-014", "cefepime"): 8.0, ("KP-014", "meropenem"): 0.12, ("EC-201", "cefepime"): 0.25}      # invented values


@tool("Look up the MIC of a strain for one antibiotic, in mg/L", strain="number of the strain, such as KP-014",
      antibiotic="name of the antibiotic, in English", keywords="mic resistance resistant susceptible antibiotic strain")
def mic_lookup(strain: str, antibiotic: str):
    # an existing API:  r = requests.get(f"http://lims.local/api/mic/{strain}", params={"ab": antibiotic}); return r.json()
    v = DEMO.get((strain.upper(), antibiotic.lower()))
    if v is None:
        raise ValueError(f"no MIC for {strain} and {antibiotic}; known: " + ", ".join(f"{s} {a}" for s, a in DEMO))
    return {"strain": strain.upper(), "antibiotic": antibiotic.lower(), "mic_mg_l": v}


@tool("Put a note in the lab notebook", text="the note", changes=True)
def add_note(text: str):
    print("note:", text, flush=True)
    return "saved"


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 9000, name="micro_lab", key="demo-key")
