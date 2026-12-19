"""Files and speech with real models, through a running server. Switches all four on first (so use a trial server).
   .venv/bin/python bench/media_live.py http://127.0.0.1:PORT KEYFILE [model that looks at pictures]"""
import base64, json, re, sys, time
from pathlib import Path
import httpx
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gateway"))
from extract import png
import pypdfium2 as pdfium
U, KEY, EYE = sys.argv[1], Path(sys.argv[2]).read_text().strip(), (sys.argv[3:] or ["qwen3.5-2b"])[0]
c = httpx.Client(base_url=U, headers={"Authorization": f"Bearer {KEY}"}, timeout=300)
fails = 0


def check(good, what, info=""):
    global fails
    fails += not good
    print("PASS" if good else "FAIL", what, "|", str(info)[:300], flush=True)


def pdf(lines, size=22):
    s = b"BT /F1 %d Tf 40 760 Td " % size + b" ".join(b"(" + t.encode() + b") Tj 0 -%d Td" % (size * 2) for t in lines) + b" ET"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [5 0 R] /Count 1 >>", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", b"<< /Length %d >>\nstream\n" % len(s) + s + b"\nendstream",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 3 0 R >> >> >>"]
    return b"%PDF-1.4\n" + b"".join(b"%d 0 obj\n" % i + o + b"\nendobj\n" for i, o in enumerate(objs, 1)) + b"trailer << /Size 6 /Root 1 0 R >>\n%%EOF"


def ask(parts, text, **k):
    t = time.time()
    r = c.post("/v1/chat/completions", json={"model": EYE, "temperature": 0, "max_tokens": 120, "chat_template_kwargs": {"enable_thinking": False}, "messages": [{"role": "user", "content": [*parts, {"type": "text", "text": text}]}], **k}).json()
    return (r["choices"][0]["message"]["content"] if "choices" in r else str(r)), f"{time.time() - t:.0f} s, {(r.get('usage') or {}).get('prompt_tokens')} tokens read"


c.put("/admin/settings", json={"media": {"documents": True, "images": True, "transcribe": True, "speak": True}}).raise_for_status()
print(json.dumps({k: v["models"] for k, v in c.get("/admin/media").json()["kinds"].items()}))
say = "The sample was stored at minus twenty degrees. Please measure it again tomorrow morning."
t = time.time(); r = c.post("/v1/audio/speech", json={"input": say})
check(r.status_code == 200 and r.content[:4] == b"RIFF", "text to speech", f"{time.time() - t:.0f} s, {len(r.content) // 1000} kB" if r.status_code == 200 else r.text)
if r.status_code == 200:
    t = time.time(); r = c.post("/v1/audio/transcriptions", files={"file": ("a.wav", r.content, "audio/wav")}); heard = r.json().get("text", r.text)
    w = lambda x: set(re.findall(r"[a-z]+", x.lower()))
    check(len(w(say) & w(heard)) >= 0.8 * len(w(say)) - 2, "and back to text", f"{time.time() - t:.0f} s: {heard}")
lines = ["Sample: KP-4471", "Species: Klebsiella pneumoniae", "Quality score: 2.31", "Operator: M. Jansen"]
p = pdfium.PdfDocument(pdf(lines))[0].render(scale=1.2, grayscale=True)
img = {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png(p.width, p.height, p.stride, bytes(p.buffer))).decode()}}
a, i = ask([img], "Which sample number and which quality score are on this form? Answer briefly."); check("4471" in a and "2.31" in a, "reads a picture", f"{i}: {a}")
a, i = ask([img], "Which sample number and which quality score are on this form? Answer briefly."); check("4471" in a, "the same again, from the cache", f"{i}: {a}")
f = c.post("/v1/attachments?name=form.pdf", content=pdf(lines)).json(); a, i = ask([{"type": "attachment", "id": f["id"]}], "Who is the operator?"); check("Jansen" in a, "reads a PDF", f"{i}: {a}")
c.delete(f"/v1/attachments/{f['id']}")
sys.exit(bool(fails))
