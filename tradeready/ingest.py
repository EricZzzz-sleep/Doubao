"""Step 1: read every file in the data room (and the website snapshot) into pages of text.

Native text first; OCR (tesseract) for scans and photos. Results are cached by file hash.
"""
import email
import email.policy
import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config

IMAGE_EXT = {".jpg", ".jpeg", ".png"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _ocr_image(path: Path, lang="eng+fra") -> str:
    if not shutil.which("tesseract"):
        return ""
    r = subprocess.run(["tesseract", str(path), "-", "-l", lang, "--psm", "3"],
                       capture_output=True, text=True)
    if r.returncode != 0 and "fra" in lang:  # French pack missing: retry English only
        r = subprocess.run(["tesseract", str(path), "-", "--psm", "3"], capture_output=True, text=True)
    return r.stdout


def _pdf_pages(path: Path) -> list[str]:
    if not shutil.which("pdftotext"):  # pure-Python fallback (pip install pypdf)
        try:
            from pypdf import PdfReader
            return [p.extract_text(extraction_mode="layout") or "" for p in PdfReader(str(path)).pages] or [""]
        except Exception:
            return [""]
    out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True).stdout
    pages = out.split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return pages or [""]


def _ocr_pdf(path: Path) -> list[str]:
    if not shutil.which("pdftoppm") or not shutil.which("tesseract"):
        return [""]
    with tempfile.TemporaryDirectory() as td:
        subprocess.run(["pdftoppm", "-r", "200", "-png", str(path), f"{td}/p"], check=False)
        return [_ocr_image(p) for p in sorted(Path(td).glob("p*.png"))]


def _docx(path: Path) -> list[str]:
    import docx
    d = docx.Document(str(path))
    t = "\n".join(p.text for p in d.paragraphs)
    for tb in d.tables:
        for row in tb.rows:
            t += "\n" + " | ".join(c.text.strip() for c in row.cells)
    return [t]


def _xlsx(path: Path) -> list[str]:
    import openpyxl
    wb = openpyxl.load_workbook(str(path), data_only=True)
    pages = []
    for ws in wb:
        rows = [f"## sheet {ws.title}"]
        for r in ws.iter_rows(values_only=True):
            if any(c is not None for c in r):
                rows.append(" | ".join("" if c is None else str(c) for c in r))
        pages.append("\n".join(rows))
    return pages


def _eml(path: Path) -> list[str]:
    msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    head = "\n".join(f"{h}: {msg[h]}" for h in ("From", "To", "Cc", "Date", "Subject") if msg[h])
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body else ""
    return [head + "\n\n" + text]


def _html(path: Path) -> list[str]:
    import re
    html = path.read_text(errors="ignore")
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    return [re.sub(r"[ \t]+", " ", text)]


def read_file(path: Path) -> tuple[list[str], str]:
    """Return (pages, method)."""
    ext = path.suffix.lower()
    cache = config.CACHE_DIR / (sha256(path) + ".txt")
    if cache.exists():
        method, _, body = cache.read_text().partition("\n")
        return body.split("\f"), method
    method = "native"
    if ext == ".pdf":
        pages = _pdf_pages(path)
        if sum(len(p.strip()) for p in pages) < 40:
            pages, method = _ocr_pdf(path), "ocr"
    elif ext in IMAGE_EXT:
        pages, method = [_ocr_image(path)], "ocr"
    elif ext == ".docx":
        pages = _docx(path)
    elif ext == ".xlsx":
        pages = _xlsx(path)
    elif ext == ".eml":
        pages = _eml(path)
    elif ext in (".html", ".htm"):
        pages = _html(path)
    elif ext in (".csv", ".txt", ".edi", ".ics", ".md"):
        pages = [path.read_text(errors="ignore")]
    else:
        pages, method = [""], "unsupported"
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(method + "\n" + "\f".join(pages))
    return pages, method


def iter_files():
    for base, prefix in ((config.DATA_DIR, ""), (config.WEBSITE_DIR, "website/")):
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_file() and not p.name.startswith(".") and p.name != "tradeready.json":
                yield prefix + str(p.relative_to(base)), p


def ingest(con, verbose=True):
    n = ocr = 0
    for rel, path in iter_files():
        pages, method = read_file(path)
        con.execute(
            "INSERT OR REPLACE INTO documents(id, sha256, ext, size, folder, n_pages, text_method) "
            "VALUES (?,?,?,?,?,?,?)",
            (rel, sha256(path), path.suffix.lower(), path.stat().st_size,
             str(Path(rel).parent), len(pages), method))
        con.execute("DELETE FROM pages WHERE doc_id=?", (rel,))
        for i, t in enumerate(pages, 1):
            con.execute("INSERT INTO pages VALUES (?,?,?,?)", (rel, i, t, method))
        n += 1
        ocr += method == "ocr"
    if verbose:
        print(f"ingest: {n} files, {ocr} via OCR")
    return n


def file_path(doc_id: str) -> Path:
    if doc_id.startswith("website/"):
        return config.WEBSITE_DIR / doc_id[len("website/"):]
    return config.DATA_DIR / doc_id
