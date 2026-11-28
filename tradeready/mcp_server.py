"""MCP server: the front door a buyer's (or Avonbrook's own) AI agent can talk to.

Read-only by design. It exposes evidence with sources and the open questions; it never signs anything.
Run:  python -m tradeready.mcp_server        (stdio transport, for Claude Desktop / any MCP client)
"""
try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import analysis, db, rules

mcp = _Server("tradeready-evidence")


@mcp.tool()
def list_products() -> list[dict]:
    """List Avonbrook products with customer and price."""
    with db.connect() as con:
        return [dict(r) for r in con.execute("SELECT pn, name, customer, customer_pn, mass_kg FROM products")]


@mcp.tool()
def get_part_origin(product: str) -> dict:
    """Per-input origin evidence, regional value content range and HS suggestions for a product
    (see list_products). Evidence summary only, not a legal origin determination."""
    with db.connect() as con:
        a = analysis.cusma_analysis(con, product)
    return {
        "product": product,
        "regional_value_content_tv_pct": a["rvc_tv"],
        "hs_suggestions": [{"code": h["code"], "why": h["why"]} for h in a["hs"]],
        "inputs": [{"input": l["input_pn"], "supplier": l["supplier"], "value_cad": l["ext_cost"],
                    "status": l["origin"]["status"], "countries": l["origin"]["countries"],
                    "notes": l["origin"]["notes"],
                    "evidence_fact_ids": [e["id"] for e in l["origin"]["evidence"]]} for l in a["lines"]],
    }


@mcp.tool()
def get_evidence(fact_id: int) -> dict:
    """Return one fact with its source file, page, snippet, confidence and review status."""
    with db.connect() as con:
        r = con.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()
    return dict(r) if r else {"error": "not found"}


@mcp.tool()
def list_open_flags(product: str | None = None, severity: str | None = None) -> list[dict]:
    """Open issues found in the documents (blockers, warnings, info), optionally for one product."""
    with db.connect() as con:
        q, a = "SELECT key, severity, product, title, detail, recommendation FROM flags WHERE status='open'", []
        if product:
            q += " AND product=?"; a.append(product)
        if severity:
            q += " AND severity=?"; a.append(severity)
        return [dict(r) for r in con.execute(q, a)]


@mcp.tool()
def get_passport(product: str, lang: str = "en") -> dict:
    """Digital Product Passport fields with status and sources. Fields in conflict are marked, not hidden."""
    with db.connect() as con:
        d = analysis.dpp(con, product)
    return {"product": product, "fields": [{
        "field": f[lang if lang in ("en", "fr") else "en"], "value": f["value"], "status": f["status"],
        "sources": [s["doc_id"] for s in f["sources"]]} for f in d["fields"]]}


@mcp.tool()
def certificate_readiness() -> dict:
    """Is the outgoing origin certification ready for a human to sign? Lists the blockers."""
    with db.connect() as con:
        blockers = [dict(r) for r in con.execute(
            "SELECT key, title FROM flags WHERE severity='blocker' AND status='open' AND key NOT LIKE 'dpp:%'")]
        pns = analysis.trade_products(con)
    return {"products": pns, "ready_for_signature": not blockers, "blockers": blockers}


@mcp.tool()
def ask(question: str) -> dict:
    """Answer a question from the company's evidence only, with fact citations (needs the AI endpoint)."""
    from . import llm
    with db.connect() as con:
        out = llm.ask(con, question)
    return {"answer": out.get("answer"), "citations": [f["id"] for f in out.get("facts", [])]}


if __name__ == "__main__":
    mcp.run()
