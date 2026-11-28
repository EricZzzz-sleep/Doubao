"""Read any spreadsheet or CSV: find the header row, map columns to canonical names, decide the table kind."""
import csv
import io
import re
from dataclasses import dataclass, field

import openpyxl

from .ingest import file_path
from .lexicon import COLUMNS, TABLE_KINDS, fold

_FRAGS = sorted(((fold(f), canon) for canon, fs in COLUMNS.items() for f in fs), key=lambda x: -len(x[0]))


def map_header(cell) -> tuple[str | None, int]:
    h = fold(cell).replace("_", " ")
    if not h:
        return None, 0
    best, score = None, 0
    for frag, canon in _FRAGS:
        f = frag.replace("_", " ")
        if h == f:
            s = 100 + len(f)
        elif h.startswith(f + " ") or h.startswith(f + "(") or h.startswith(f + "."):
            s = 60 + len(f)
        elif re.search(r"(?<![a-z])" + re.escape(f) + r"(?![a-z])", h):
            s = 30 + len(f)
        else:
            continue
        if s > score:
            best, score = canon, s
    return best, score


@dataclass
class Table:
    doc_id: str
    sheet: int
    sheet_name: str
    title: str
    headers: list
    cols: dict                      # canonical -> column index
    rows: list = field(default_factory=list)
    kind: str | None = None

    def get(self, row, canon):
        i = self.cols.get(canon)
        if i is None or i >= len(row):
            return None
        v = row[i]
        return v.strip() if isinstance(v, str) else v

    def snippet(self, row):
        return " | ".join("" if c is None else str(c)[:40] for c in row[:14])

    def header_of(self, canon):
        i = self.cols.get(canon)
        return self.headers[i] if i is not None else None


def _detect(doc_id, sheet, name, rows):
    title_lines = []
    for i, r in enumerate(rows[:15]):
        cells = ["" if c is None else str(c) for c in r]
        mapped = {}
        for j, c in enumerate(cells):
            canon, s = map_header(c)
            if canon and (canon not in mapped or s > mapped[canon][1]):
                mapped[canon] = (j, s)
        small_kv = {"field", "value"} <= set(mapped)  # two-column "field / value" sheets
        if (len(mapped) >= 3 or small_kv) and sum(1 for c in cells if c.strip()) >= 2:
            cols = {k: v[0] for k, v in mapped.items()}
            t = Table(doc_id, sheet, name, " / ".join(title_lines), cells, cols,
                      [list(x) for x in rows[i + 1:] if any(c not in (None, "") for c in x)])
            have = set(cols)
            for kind, must, any_of, none_of in TABLE_KINDS:
                if must <= have and (not any_of or any_of & have) and not (none_of & have):
                    t.kind = kind
                    break
            return t
        txt = " ".join(c for c in cells if c.strip())
        if txt:
            title_lines.append(txt[:120])
    return None


def read_tables(doc_id):
    p = file_path(doc_id)
    out = []
    if p.suffix.lower() == ".xlsx":
        wb = openpyxl.load_workbook(p, data_only=True)
        for i, ws in enumerate(wb, 1):
            t = _detect(doc_id, i, ws.title, [list(r) for r in ws.iter_rows(values_only=True)])
            if t:
                out.append(t)
    elif p.suffix.lower() == ".csv":
        text = p.read_text(errors="ignore")
        rows = [r for r in csv.reader(io.StringIO("\n".join(l for l in text.splitlines() if not l.startswith("#"))))]
        t = _detect(doc_id, 1, p.stem, rows)
        if t:
            out.append(t)
    return out


CODE = re.compile(r"^[A-Z0-9][A-Z0-9._/-]{2,30}$", re.I)


def looks_like_code(v) -> bool:
    """Part numbers: no spaces, at least one digit or dash, not a plain number or date."""
    if v is None:
        return False
    s = str(v).strip()
    return bool(CODE.match(s)) and bool(re.search(r"\d", s) or "-" in s) and not re.fullmatch(r"[\d.,]+", s) \
        and not re.fullmatch(r"\d{4}-\d\d-\d\d.*", s)


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,.-]", "", str(v)).replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None
