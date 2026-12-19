"""Makes small files for the tests: PDF, PNG, Word, WAV. Not a test itself."""
import io, struct, wave, zipfile, zlib


def make_pdf(pages, scan=()):
    """A small PDF: one line of text per page; the pages in scan hold only a drawn box."""
    objs, kids = [None, None, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"], []
    for i, t in enumerate(pages, 1):
        s = b"50 50 300 200 re f" if i in scan else b"BT /F1 12 Tf 40 700 Td (" + t.encode() + b") Tj ET"
        objs.append(b"<< /Length %d >>\nstream\n" % len(s) + s + b"\nendstream")
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents %d 0 R /Resources << /Font << /F1 3 0 R >> >> >>" % len(objs))
        kids.append(b"%d 0 R" % len(objs))
    objs[0], objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % len(kids)
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out)); out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    return out + b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, x)


def make_png(w=8, h=8):
    p = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + p(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + p(b"IDAT", zlib.compress(b"".join(b"\0" + b"\xff\0\0" * 8 for _ in range(8)))) + p(b"IEND", b"")


def make_docx(xml):
    o = io.BytesIO()
    with zipfile.ZipFile(o, "w", zipfile.ZIP_DEFLATED) as z: z.writestr("word/document.xml", xml)
    return o.getvalue()


def make_wav():
    o = io.BytesIO()
    with wave.open(o, "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * 16000)
    return o.getvalue()
