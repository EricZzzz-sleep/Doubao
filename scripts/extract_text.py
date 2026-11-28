#!/usr/bin/env python3
"""Extract text from every file in the Avonbrook data room into one .txt per file.

Usage:  python scripts/extract_text.py data/Avonbrook out/text
Needs:  pdftotext (poppler-utils), pip install python-docx openpyxl
Images and scanned PDFs come out empty; OCR them separately (tesseract or a vision model).
"""
import os, subprocess, sys

def extract(path: str) -> str:
    f = path.lower()
    if f.endswith(".pdf"):
        return subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True).stdout
    if f.endswith(".docx"):
        import docx
        d = docx.Document(path)
        t = "\n".join(p.text for p in d.paragraphs)
        for tb in d.tables:
            for r in tb.rows:
                t += "\n" + " | ".join(c.text for c in r.cells)
        return t
    if f.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True)
        t = ""
        for ws in wb:
            t += f"\n## sheet {ws.title}\n"
            for row in ws.iter_rows(values_only=True):
                if any(c is not None for c in row):
                    t += " | ".join("" if c is None else str(c) for c in row) + "\n"
        return t
    if f.endswith((".eml", ".csv", ".txt", ".edi", ".ics")):
        return open(path, errors="ignore").read()
    return ""  # images: needs OCR

def main(src: str, out: str) -> None:
    os.makedirs(out, exist_ok=True)
    n = empty = 0
    for root, _, files in os.walk(src):
        for name in files:
            p = os.path.join(root, name)
            rel = os.path.relpath(p, src)
            try:
                text = extract(p)
            except Exception as e:  # keep going on bad files
                text = f"ERROR: {e}"
            with open(os.path.join(out, rel.replace(os.sep, "__") + ".txt"), "w") as fh:
                fh.write(text)
            n += 1
            empty += not text.strip()
    print(f"{n} files extracted, {empty} empty (need OCR)")

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/Avonbrook",
         sys.argv[2] if len(sys.argv) > 2 else "out/text")
