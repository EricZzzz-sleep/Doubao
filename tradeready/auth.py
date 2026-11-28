"""Login portals: admins (the manufacturer's team) and clients (their customers).

Users come from TR_USERS (JSON) or out/users.json; otherwise demo accounts are generated so judges can get in:
  admin@tradeready.demo / TR_ADMIN_PASSWORD (default "admin-demo")   -> full review UI, every company
  <customer>@client.demo / TR_CLIENT_PASSWORD (default "client-demo") -> only that customer's products

Passwords are stored as PBKDF2 hashes. Sessions are signed cookies (TR_SECRET).
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3

from . import config
from .lexicon import fold

ITER = 120_000


def hash_pw(pw: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    return f"{salt}${hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), ITER).hex()}"


def check_pw(pw: str, stored: str) -> bool:
    salt, _ = stored.split("$", 1)
    return secrets.compare_digest(hash_pw(pw, salt), stored)


def secret_key() -> str:
    if os.environ.get("TR_SECRET"):
        return os.environ["TR_SECRET"]
    if os.environ.get("VERCEL"):
        # Serverless instances don't share /tmp, so a random per-instance key would log users out at random.
        # Stable demo key (the demo passwords are public anyway). Set TR_SECRET for any real deployment.
        seed = os.environ.get("VERCEL_PROJECT_ID", "") + os.environ.get("TR_ADMIN_PASSWORD", "admin-demo")
        return hashlib.sha256(("tradeready-demo:" + seed).encode()).hexdigest()
    p = config.OUT_DIR / ".secret"
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text(secrets.token_hex(32))
    return p.read_text().strip()


# ---------------------------------------------------------------- companies built on this server

def companies() -> dict:
    """slug -> {data, name}: every company database available (companies.json + any *.sqlite in out/)."""
    p = config.OUT_DIR / "companies.json"
    c = json.loads(p.read_text()) if p.exists() else {}
    for dbf in sorted(config.OUT_DIR.glob("*.sqlite")):
        if dbf.stem in c:
            continue
        try:
            con = sqlite3.connect(dbf)
            row = con.execute("SELECT name FROM parties WHERE role='self'").fetchone()
            con.close()
        except sqlite3.Error:
            continue
        if row:
            c[dbf.stem] = {"data": f"data/{dbf.stem}", "name": row[0]}
    for v in c.values():
        if not os.path.isabs(v["data"]):
            v["data"] = str(config.ROOT / v["data"])
    return c


def register_company(slug, data_dir, name):
    p = config.OUT_DIR / "companies.json"
    c = companies()
    try:
        data_dir = os.path.relpath(data_dir, config.ROOT) if str(data_dir).startswith(str(config.ROOT)) else data_dir
    except ValueError:
        pass
    c[slug] = {"data": str(data_dir), "name": name}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(c, indent=2, ensure_ascii=False))


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", fold(s)).strip("-")[:30]


# ---------------------------------------------------------------- users

def users() -> dict:
    """email -> {role, company, customer, pw_hash}"""
    raw = os.environ.get("TR_USERS")
    p = config.OUT_DIR / "users.json"
    if raw:
        data = json.loads(raw)
    elif p.exists():
        data = json.loads(p.read_text())
    else:
        data = demo_users()
    out = {}
    for email, u in data.items():
        u = dict(u)
        if "password" in u:
            u["pw_hash"] = hash_pw(u.pop("password"))
        out[email.lower()] = u
    return out


_DEMO = None


def demo_users():
    global _DEMO
    if _DEMO is not None:
        return _DEMO
    admin_pw = os.environ.get("TR_ADMIN_PASSWORD", "admin-demo")
    client_pw = os.environ.get("TR_CLIENT_PASSWORD", "client-demo")
    out = {"admin@tradeready.demo": {"role": "admin", "company": None, "customer": None, "password": admin_pw,
                                     "label": "Manufacturer admin (all companies)", "short": "Manufacturer admin"}}
    for slug, c in companies().items():
        db = config.OUT_DIR / f"{slug}.sqlite"
        if not db.exists():
            continue
        con = sqlite3.connect(db)
        try:
            from .lexicon import AGREEMENTS, EU
            home = (con.execute("SELECT country FROM parties WHERE role='self'").fetchone() or [None])[0]
            export = (set().union(*AGREEMENTS.values()) | EU) - {home}
            rows = con.execute("SELECT DISTINCT customer, customer_country FROM products WHERE customer IS NOT NULL "
                               "AND pn IN (SELECT DISTINCT product FROM bom_lines)").fetchall()
            for cust, cc in rows:
                if cc not in export:
                    continue  # a client portal only makes sense for export customers
                email = f"{_slug(cust.split('(')[0]).split('-')[0]}@client.demo"
                out[email] = {"role": "client", "company": slug, "customer": cust, "password": client_pw,
                              "label": f"{cust} — customer of {c['name']}",
                              "short": f"Buyer · {cust.split()[0]} ({cc})"}
        finally:
            con.close()
    _DEMO = out
    return out


def demo_accounts_for_display():
    if os.environ.get("TR_USERS") or (config.OUT_DIR / "users.json").exists():
        return []
    d = demo_users()
    return [{"email": e, "password": u["password"], "role": u["role"], "label": u.get("label", ""),
             "short": u.get("short", e)} for e, u in d.items()]


def authenticate(email, pw):
    u = users().get((email or "").strip().lower())
    if u and check_pw(pw or "", u["pw_hash"]):
        return {"email": email.strip().lower(), "role": u["role"], "company": u.get("company"),
                "customer": u.get("customer")}
    return None
