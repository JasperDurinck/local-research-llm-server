"""Text out of a PDF or Word file. Runs as a separate process with limits on memory and time and without secrets in its environment,
because a file from outside can be broken or made to do harm (media.py: read_document).

  extract.py pdf|docx MAX_PAGES MAX_SCANS < file     -> JSON on stdout: {"pages": [text, ...], "scans": {page: png in base64}, "total": pages in the file}

A page with (almost) no text is taken for a scan; the first MAX_SCANS of them are drawn as a picture, for models that can look at one.
"""
import base64, io, json, re, resource, struct, sys, zipfile, zlib

MEMORY, SECONDS = 2 * 2**30, 60
SCAN_SIDE = 1568                         # longest side of a drawn page in pixels: enough to read normal print
MAX_XML = 50 * 2**20


def png(width, height, stride, gray):
    """8-bit grayscale PNG."""
    rows = b"".join(b"\0" + gray[y * stride:y * stride + width] for y in range(height))
    part = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows, 6)) + part(b"IEND", b"")


def pdf(data, max_pages, max_scans):
    import pypdfium2 as pdfium
    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        raise ValueError("the PDF has a password" if "assword" in str(e) else "this is not a PDF that can be read") from None
    pages, scans = [], {}
    for i in range(min(len(doc), max_pages)):
        page = doc[i]
        tp = page.get_textpage()
        text = tp.get_text_bounded().replace("\r\n", "\n").replace("\x00", "").replace("\ufffe", "-").strip()
        tp.close()
        if len(text) < 20 and len(scans) < max_scans:
            w, h = page.get_size()
            b = page.render(scale=min(SCAN_SIDE / max(w, h, 1), 4), grayscale=True)
            scans[i + 1] = base64.b64encode(png(b.width, b.height, b.stride, bytes(b.buffer))).decode()
            b.close()
        pages.append(text)
        page.close()
    return {"pages": pages, "scans": scans, "total": len(doc)}


def docx(data, *_):
    import xml.etree.ElementTree as ET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo("word/document.xml").file_size > MAX_XML:
                raise ValueError("the Word file is too large")
            with z.open("word/document.xml") as f:
                xml = f.read(MAX_XML + 1)
        if len(xml) > MAX_XML or b"<!DOCTYPE" in xml[:2000]:
            raise ValueError("this Word file cannot be read")
        body = ET.fromstring(xml).find(W + "body")
    except (zipfile.BadZipFile, KeyError, ET.ParseError, RuntimeError, NotImplementedError):
        raise ValueError("this is not a Word file that can be read (.docx)") from None

    def para(p):
        return "".join(x.text or "" if x.tag == W + "t" else "\t" if x.tag == W + "tab" else "\n" if x.tag in (W + "br", W + "cr") else "" for x in p.iter())

    def blocks(e):
        for x in e:
            if x.tag == W + "p":
                yield para(x)
            elif x.tag == W + "tbl":
                for r in x.iter(W + "tr"):
                    yield " | ".join(" ".join(para(p) for p in c.iter(W + "p")).strip() for c in r.findall(W + "tc"))
            elif x.tag in (W + "sdt", W + "sdtContent", W + "ins"):
                yield from blocks(x)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(blocks(body if body is not None else ()))).strip()
    return {"pages": [text], "scans": {}, "total": 1}


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (SECONDS, SECONDS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))              # writes no files
    try:
        out = {"pdf": pdf, "docx": docx}[sys.argv[1]](sys.stdin.buffer.read(), int(sys.argv[2]), int(sys.argv[3]))
    except ValueError as e:
        out = {"error": str(e)}
    except MemoryError:
        out = {"error": "the file needs too much memory to read"}
    sys.stdout.write(json.dumps(out))
