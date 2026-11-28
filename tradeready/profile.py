"""Who is who, learned from the folder itself.

- The company ("self"): config override, else the most common letterhead / email domain.
- Parties (suppliers, customers): vendor/customer masters, supplier lists, BOM supplier columns, letterheads.
- Each document's author, which decides whether its statements are evidence (third party) or claims (self).
"""
import re
from collections import Counter

from . import config
from .lexicon import COUNTRIES, country_code, fold

GENERIC_WORDS = {"the", "inc", "ltd", "llc", "co", "corp", "company", "industrial", "industries", "supply",
                 "supplies", "steel", "service", "services", "components", "example", "group", "limited", "de",
                 "s.a.", "c.v.", "sa", "cv", "gmbh", "ag", "sarl", "srl", "maquinados", "tecnicos", "fastener",
                 "precision", "works", "manufacturing", "metal", "metals", "distribution", "international",
                 "customer", "supplier", "vendor", "client", "misc", "welding", "certification", "authority",
                 "quality", "partners", "mutual", "insurance", "registrar", "registraire", "cartage", "metrology",
                 "brokerage", "customs", "fictitious", "sample", "global", "systems", "solutions", "products",
                 "machining", "fabrication", "engineering", "trading", "logistics", "transport", "material",
                 "materials", "handling", "equipment", "tools", "parts", "exemple"}
ORG_HINT = re.compile(r"\b(inc|ltd|llc|ltee|ltée|corp|co\.|gmbh|s\.a\.|sa de cv|limited|company|industries|"
                      r"registrar|authority)\b", re.I)


def letterhead(text: str) -> str | None:
    for line in text.splitlines()[:6]:
        line = re.sub(r"\s{2,}.*", "", line.strip())  # first column only
        if len(line) >= 4 and re.search(r"[A-Za-z]{3}", line) and not re.match(
                r"(from|to|date|subject|invoice|facture|page|##)\b", line, re.I) and not re.search(
                r"fictitious|fictive|sample document|confidential|page \d", line, re.I):
            return line[:80]
    return None


def email_domain(text: str) -> str | None:
    m = re.search(r"^From: .*?@([\w.-]+)", text, re.M)
    return m.group(1).lower() if m else None


GEO = {fold(a) for als in COUNTRIES.values() for a in als} | {
    "ontario", "quebec", "alberta", "manitoba", "michigan", "ohio", "texas", "california", "great", "lakes", "north",
    "south", "east", "west", "northern", "southern", "pacific", "atlantic", "shenzhen", "shanghai", "monterrey",
    "detroit", "toronto", "montreal", "hamilton", "windsor", "chicago", "acier", "aluminium", "aluminum", "inox",
    "plastics", "plastiques", "hardware", "laurentides", "rhone"}


def aliases_for(name: str, extra=()) -> list[str]:
    """Full name, email domains, and a short brand alias: the first distinctive word, or the first two words
    when the first one is geographic/generic ('Great Lakes', 'Ontario Hardware')."""
    out = {name}
    out.update(e for e in extra if e)
    words = re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'-]+", name)
    for i, w in enumerate(words):
        fw = fold(w)
        if len(w) >= 5 and fw not in GENERIC_WORDS and fw not in GEO:
            out.add(w)
            break
        if fw in GEO and i + 1 < len(words) and fold(words[i + 1]) not in {"inc", "ltd", "llc", "sa", "co"}:
            out.add(f"{w} {words[i + 1]}")
            break
    return sorted(out, key=len, reverse=True)


class Profile:
    def __init__(self, con):
        self.con = con
        rows = con.execute("SELECT * FROM parties").fetchall()
        self.parties = {r["name"]: dict(r) for r in rows}
        self.self_name = next((n for n, p in self.parties.items() if p["role"] == "self"), None)
        self._alias = []
        for n, p in self.parties.items():
            for a in (p["aliases"] or "").split("|"):
                if a:
                    self._alias.append((fold(a), n))
        self._alias.sort(key=lambda x: -len(x[0]))

    def match(self, text, roles=None) -> str | None:
        t = fold(text)
        for a, n in self._alias:
            if len(a) >= 4 and re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", t):
                if not roles or self.parties[n]["role"] in roles:
                    return n
        return None

    def role(self, name):
        return self.parties.get(name, {}).get("role")

    def country(self, name):
        return self.parties.get(name, {}).get("country")

    @property
    def self_country(self):
        return self.country(self.self_name) if self.self_name else None

    def short(self, name):
        p = self.parties.get(name)
        if not p:
            return name
        al = [a for a in (p["aliases"] or "").split("|") if a and a != name and "." not in a and "@" not in a]
        return min(al, key=len) if al else name


def add_party(con, name, role, country=None, aliases=(), source=""):
    name = name.strip()
    if not name:
        return
    for r in con.execute("SELECT name FROM parties").fetchall():  # same name, different accents/case
        if fold(r["name"]) == fold(name):
            name = r["name"]
            break
    row = con.execute("SELECT * FROM parties WHERE name=?", (name,)).fetchone()
    al = set(aliases_for(name, aliases))
    if row:
        al |= set((row["aliases"] or "").split("|")) - {""}
        role = row["role"] if row["role"] in ("self",) else (role or row["role"])
        country = row["country"] or country
    con.execute("INSERT OR REPLACE INTO parties VALUES (?,?,?,?,?)",
                (name, role, country, "|".join(sorted(al)), source))


def infer_self(con):
    """Most frequent letterhead across documents = the company whose folder this is."""
    forced = config.SETTINGS.get("company")
    heads, domains = Counter(), Counter()
    first_lines = {}
    for r in con.execute("SELECT doc_id, text FROM pages WHERE page=1"):
        h = letterhead(r["text"])
        if h and ORG_HINT.search(h):
            heads[h] += 1
            first_lines.setdefault(h, r["text"])
        d = email_domain(r["text"])
        if d:
            domains[d] += 1
    name = forced or (heads.most_common(1)[0][0] if heads else None)
    if not name:
        return None
    text = first_lines.get(name, "")
    country = config.SETTINGS.get("country") or _country_near(text, name)
    dom = domains.most_common(1)[0][0] if domains else None
    add_party(con, name, "self", country, [dom] if dom else [], "letterhead")
    return name


def _country_near(text, name):
    lines = text.splitlines()
    for i, l in enumerate(lines[:12]):
        cc = country_code(l)
        if cc:
            return cc
    m = re.search(r"\b[A-Z]\d[A-Z] ?\d[A-Z]\d\b", text)  # Canadian postal code
    if m:
        return "CA"
    if re.search(r"\b[A-Z]{2} \d{5}\b", text):
        return "US"
    return None


def learn_from_letterheads(con):
    """Unknown letterheads become parties (role decided later by context)."""
    for r in con.execute("SELECT doc_id, text FROM pages WHERE page=1"):
        h = letterhead(r["text"])
        if h and ORG_HINT.search(h) and not con.execute("SELECT 1 FROM parties WHERE name=?", (h,)).fetchone():
            prof = Profile(con)
            if not prof.match(h):
                add_party(con, h, "unknown", _country_near(r["text"], h), (), "letterhead")


def assign_authors(con):
    prof = Profile(con)
    domains = {}
    for n, p in prof.parties.items():
        for a in (p["aliases"] or "").split("|"):
            if "." in a and " " not in a:
                domains[a.lower()] = n
    for d in con.execute("SELECT id FROM documents").fetchall():
        page = con.execute("SELECT text FROM pages WHERE doc_id=? AND page=1", (d["id"],)).fetchone()
        text = page["text"] if page else ""
        author = None
        dom = email_domain(text)
        if dom:
            author = domains.get(dom) or prof.match(dom.split(".")[0])
        if not author:
            h = letterhead(text)
            author = prof.match(h) if h else None
        if d["id"].startswith("website/"):
            author = prof.self_name
        if not author and d["id"].lower().endswith((".xlsx", ".csv")):
            author = prof.self_name  # internal spreadsheets
        role = "self" if author and author == prof.self_name else (prof.role(author) if author else "unknown")
        con.execute("UPDATE documents SET author=?, author_role=? WHERE id=?", (author, role, d["id"]))


def summary(con):
    prof = Profile(con)
    by = Counter(p["role"] for p in prof.parties.values())
    return f"profile: company={prof.self_name!r} ({prof.self_country}), " + ", ".join(f"{k}={v}" for k, v in by.items())
