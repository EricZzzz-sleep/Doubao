"""Multilingual vocabulary (EN / FR / ES). Nothing here is specific to one company.

Extend these lists to support another language or document style; no code changes needed.
"""
import re
import unicodedata


def fold(s: str) -> str:
    """lowercase, strip accents, collapse spaces: 'Numéro de lot' -> 'numero de lot'"""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.lower()).strip()


# ---------------------------------------------------------------- spreadsheet columns
# canonical name -> header fragments (folded). First match by longest fragment wins.
COLUMNS = {
    "parent": ["parent_item", "parent item", "parent", "assembly", "finished good", "produit fini", "ensamble"],
    "product": ["part no", "part number", "part", "product", "model", "no de piece", "numero de parte",
                "apw part", "our part", "item no", "sku"],
    "item": ["input p/n", "component_item", "component", "input / line", "input", "item", "code article",
             "article", "material no", "codigo", "componente", "raw material"],
    "description": ["description", "component_desc", "desc", "designation", "descripcion", "name", "nom",
                    "nombre", "title", "material"],
    "qty": ["qty_per", "qty per", "quantity", "qty", "quantite", "cantidad", "bom qty"],
    "uom": ["uom", "unit of measure", "unit", "unite", "unidad", "um"],
    "unit_cost": ["unit cost", "std_cost", "std cost", "unit price", "prix unitaire", "precio unitario",
                  "costo unitario", "unit cad", "unit usd"],
    "ext_cost": ["ext cost", "ext_std_cost", "extended cost", "line amount", "montant", "importe", "ext cad",
                 "extended"],
    "price": ["price cad", "selling price", "sale price", "2026 price cad", "price (native)", "price",
              "prix de vente", "precio de venta", "prix", "precio"],
    "unit_total_cost": ["unit cost cad", "std cost cad", "total cost", "cout de revient", "costo total"],
    "currency": ["price currency", "currency", "cur", "devise", "moneda"],
    "supplier": ["supplier", "vendor_name", "vendor name", "vendor", "fournisseur", "proveedor"],
    "customer": ["customer", "client", "cliente"],
    "code": ["vendor_code", "supplier code", "cust_code", "customer code", "vendor_id", "cust_id", "code"],
    "email": ["email", "e-mail", "courriel", "correo"],
    "customer_pn": ["customer p/n", "customer part", "brennick p/n", "client p/n", "no client"],
    "origin": ["country of origin", "origin", "coo", "pays d'origine", "pays de coulee", "pais de origen",
               "made in", "melt/pour", "steel melt", "smelt/cast", "melt & pour", "fusion"],
    "hs": ["hs code", "hs (", "hs", "hts", "tariff", "code sh", "fraccion", "harmonized"],
    "lot": ["heat / lot", "heat/lot", "heat no", "heat", "lot no", "numero de lot", "lot", "lote", "colada",
            "batch"],
    "date": ["date", "fecha", "received", "recu le", "entered"],
    "invoice": ["supplier doc", "invoice no", "invoice", "facture", "factura", "inv"],
    "po": ["po no", "po ref", "po", "purchase order", "bon de commande", "orden de compra"],
    "status": ["status", "statut", "estado"],
    "approval": ["basis of approval", "approved since", "approved by", "approval"],
    "cert_status": ["iso 9001 status", "certification status", "iso status"],
    "cert_expiry": ["cert expiry", "certificate expiry", "valid to", "expiry", "expiration"],
    "country": ["country", "pays", "pais"],
    "mass": ["mass (kg)", "net weight (kg)", "net weight", "mass", "weight", "masse", "peso"],
    "drawing": ["drawing / rev", "drawing no", "drawing", "dessin", "plano"],
    "note": ["comment", "notes", "note", "remarks", "remarques", "commentaire", "observaciones", "comments"],
    "field": ["field", "champ", "campo", "attribute", "data element"],
    "value": ["value", "valeur", "valor"],
    "line": ["line", "seq", "ligne", "linea", "#"],
    "erp_updated": ["erp bom updated"],
    "rev": ["parent_rev", "rev", "revision"],
}

# What makes a table a table of X: (kind, must have, at least one of, must not have)
TABLE_KINDS = [
    ("passport_draft", {"field", "value"}, set(), set()),
    ("receiving", {"date", "supplier", "item", "qty", "lot"}, set(), set()),
    ("purchases", {"po", "supplier", "item", "qty"}, set(), set()),
    ("bom", {"item", "qty"}, {"supplier", "unit_cost", "ext_cost", "parent", "product", "unit_total_cost"}, set()),
    ("origin_claims", {"item", "origin"}, set(), set()),
    ("supplier_list", {"supplier", "status"}, {"approval", "cert_status"}, set()),
    ("party_master", {"country"}, {"supplier", "customer", "description"}, {"product", "item"}),
    ("costing", {"product", "price"}, set(), set()),
    ("drawing_register", {"drawing", "product", "erp_updated"}, set(), set()),
    ("product_master", {"product", "description"}, {"customer", "mass", "drawing"}, set()),
]

# ---------------------------------------------------------------- countries (EN/FR/ES, folded)
COUNTRIES = {
    "CA": ["canada", "canadian", "quebec", "ontario", "canadien", "canadiense"],
    "US": ["united states", "usa", "u.s.a", "u.s.", "etats-unis", "estados unidos", "eeuu", "american"],
    "MX": ["mexico", "mexique", "mexicano", "mexicain"],
    "CN": ["china", "chine", "prc", "people's republic of china"],
    "TW": ["taiwan", "taiwan (roc)", "chinese taipei"],
    "KR": ["republic of korea", "south korea", "korea", "coree du sud", "coree", "corea del sur", "corea"],
    "JP": ["japan", "japon"],
    "IN": ["india", "inde"],
    "VN": ["vietnam", "viet nam"],
    "TH": ["thailand", "thailande", "tailandia"],
    "MY": ["malaysia", "malaisie", "malasia"],
    "ID": ["indonesia", "indonesie"],
    "TR": ["turkey", "turkiye", "turquie", "turquia"],
    "AE": ["united arab emirates", "emirats arabes unis", "emiratos arabes unidos", "uae", "u.a.e."],
    "SA": ["saudi arabia", "arabie saoudite"],
    "BR": ["brazil", "bresil", "brasil"],
    "AR": ["argentina", "argentine"],
    "RU": ["russia", "russie", "rusia"],
    "UA": ["ukraine", "ucrania"],
    "ZA": ["south africa", "afrique du sud", "sudafrica"],
    "AU": ["australia", "australie"],
    "GB": ["united kingdom", "uk", "royaume-uni", "reino unido", "england"],
    "DE": ["germany", "allemagne", "alemania", "deutschland"],
    "FR": ["france", "francia"],
    "IT": ["italy", "italie", "italia"],
    "ES": ["spain", "espagne", "espana"],
    "NL": ["netherlands", "pays-bas", "paises bajos"],
    "BE": ["belgium", "belgique", "belgica"],
    "PL": ["poland", "pologne", "polonia"],
    "SE": ["sweden", "suede", "suecia"],
    "AT": ["austria", "autriche"],
    "CZ": ["czechia", "czech republic", "tchequie"],
    "FI": ["finland", "finlande"],
    "DK": ["denmark", "danemark"],
    "PT": ["portugal"],
    "IE": ["ireland", "irlande"],
    "NO": ["norway", "norvege", "noruega"],
    "CH": ["switzerland", "suisse", "suiza"],
}
COUNTRY_NAMES = {"CA": "Canada", "US": "United States", "MX": "Mexico", "CN": "China", "TW": "Taiwan",
                 "KR": "Republic of Korea", "JP": "Japan", "IN": "India", "VN": "Vietnam", "TR": "Türkiye",
                 "AE": "United Arab Emirates", "GB": "United Kingdom", "DE": "Germany", "FR": "France",
                 "IT": "Italy", "ES": "Spain", "BR": "Brazil"}
EU = {"AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT",
      "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE"}
UNKNOWN_ORIGIN = ["unknown", "various", "inconnu", "divers", "desconocido", "varios", "multiple sources",
                  "not known", "n/a - distributor"]
CURRENCY = {"CA": "CAD", "US": "USD", "MX": "MXN", "DE": "EUR", "FR": "EUR"}

# Free trade agreements: which countries count as originating. Add more as needed.
AGREEMENTS = {"CUSMA": {"CA", "US", "MX"}}

_country_re = sorted(((fold(a), c) for c, al in COUNTRIES.items() for a in al), key=lambda x: -len(x[0]))


def country_code(text) -> str | None:
    t = fold(text)
    if not t or any(u in t for u in UNKNOWN_ORIGIN):
        return None
    if re.fullmatch(r"[a-z]{2}", t) and t.upper() in COUNTRIES:
        return t.upper()
    for alias, code in _country_re:
        if re.search(r"(?<![a-z])" + re.escape(alias) + r"(?![a-z])", t):
            return code
    return None


def is_unknown_origin(text) -> bool:
    t = fold(text)
    return any(u in t for u in UNKNOWN_ORIGIN)


# ---------------------------------------------------------------- labels inside documents
LABELS = {
    "origin": [r"country of origin", r"pays d'origine", r"pais de origen", r"made in", r"origin(?:e)?",
               r"melted and (?:poured|manufactured) in", r"melted in", r"country of melt",
               r"pays de coulee", r"billette coulee (?:aux?|en)", r"coulee (?:aux?|en)", r"pais de fusion",
               r"smelted (?:and cast )?in", r"cast in"],
    "lot": [r"heat (?:number|no\.?|#)", r"heat", r"numero de lot", r"lot (?:number|no\.?|#)", r"lote",
            r"colada", r"batch (?:no\.?|number)"],
    "valid_to": [r"valid to", r"valid until", r"expiration date", r"expiry date", r"date d'expiration",
                 r"valide jusqu'au", r"valido hasta", r"vigente hasta", r"blanket period to",
                 r"echu depuis le"],
    "valid_from": [r"valid from", r"blanket period from", r"valido desde", r"date d'entree en vigueur"],
    "recycled": [r"recycled content", r"contenu recycle", r"contenido reciclado"],
    "hs": [r"hs(?: code| tariff classification)?", r"hts", r"tariff classification", r"code sh",
           r"fraccion(?: arancelaria)?"],
    "mass": [r"mass", r"net weight", r"masse", r"peso neto", r"weight"],
}

DOC_SIGNALS = {
    "origin_certification": [r"certification of origin", r"certificate of origin", r"certificat d'origine",
                             r"certificacion de origen", r"certificado de origen"],
    "supplier_declaration": [r"supplier'?s? declaration", r"declaration (?:of|d') ?origine?",
                             r"declaracion del proveedor", r"does not certify"],
    "mill_certificate": [r"mill test report", r"mill certificate", r"certificat d'usine", r"certificado de calidad",
                         r"material test report", r"inspection certificate 3\.1", r"heat (?:number|no)"],
    "quality_certificate": [r"certificate of registration", r"certificat d'enregistrement", r"certificado de registro",
                            r"iso 9001", r"iso 14001", r"certificate of company certification"],
    "distributor": [r"does not certify", r"distributor", r"distribut(?:eur|or) stock", r"multiple sources"],
}

# Standards a company or supplier can be certified to (extend freely)
STANDARDS = [r"ISO 9001(?::2015)?", r"ISO 14001", r"ISO 45001", r"IATF 16949", r"AS9100", r"CSA W47\.1",
             r"CSA W59", r"AWS D1\.1", r"EN 1090", r"ISO 3834"]

# ---------------------------------------------------------------- materials -> HS suggestion
MATERIALS = [
    # (key, keywords (folded), HS "other articles of" suggestion, label)
    ("stainless", ["stainless", "inox", "inoxydable", "304", "316"], "7326.90", "Other articles of iron or steel"),
    ("steel", ["steel", "acier", "acero", "44w", "a500", "a36", "4140", "1018", "g40.21"], "7326.90",
     "Other articles of iron or steel"),
    ("aluminium", ["aluminium", "aluminum", "6061", "6063", "5052", "alu "], "7616.99",
     "Other articles of aluminium"),
    ("copper", ["copper", "cuivre", "cobre", "brass", "laiton"], "7419.80", "Other articles of copper"),
    ("plastic", ["plastic", "plastique", "plastico", "nylon", "hdpe", "pom", "abs", "polypropylene", "uhmw"],
     "3926.90", "Other articles of plastics"),
    ("rubber", ["rubber", "caoutchouc", "caucho", "elastomer", "neoprene"], "4016.99",
     "Other articles of vulcanised rubber"),
    ("wood", ["wood", "bois", "madera", "plywood"], "4421.99", "Other articles of wood"),
]


def material_of(text) -> str | None:
    t = " " + fold(text) + " "
    for key, kws, *_ in MATERIALS:
        if any(k in t for k in kws):
            return key
    return None


CONSUMABLE = ["consumable", "wire", "rod", "powder coat", "paint", "gas", "consommable", "consumible", "filler"]

# ---------------------------------------------------------------- claims and risky statements
REGIONS = {
    "north american": {"CA", "US", "MX"}, "canadian": {"CA"}, "canada": {"CA"}, "quebec": {"CA"},
    "ontario": {"CA"}, "domestic": None, "local": None, "american": {"US"}, "usa": {"US"},
    "mexican": {"MX"}, "nord-americain": {"CA", "US", "MX"}, "quebecois": {"CA"},
}
CLAIM_PATTERNS = [
    # (kind, regex on folded text)
    ("supply_chain", r"100 ?% (north american|canadian|domestic|local|nord-americain|quebecois|american)"
                     r"(?: supply chain| content| sourced| sourcing)?"),
    ("supply_chain", r"made in (canada|usa|mexico|quebec|ontario)"),
    ("material_origin", r"(?:low[- ]carbon )?(north american|canadian|quebec|quebecois|ontario|american|domestic)"
                        r" (aluminium|aluminum|steel)"),
    ("recycled", r"(\d+) ?% recycled"),
]
RISK_PHRASES = [
    (r"exempt from (?:the )?(?:new )?\d*%? ?tariffs?", "warning",
     "Someone thinks the certificate makes all tariffs go away. It only removes the duty it covers; other duties can still apply."),
    (r"just a form", "blocker", "Someone is treating the certificate as just a form. Whoever signs it is legally responsible for it."),
    (r"fill (?:in|out) the certificate myself", "warning", "The certificate was filled in without checking the proof."),
    (r"which is right\?+", "warning", "A question in your files was never answered."),
    (r"copy (?:of )?last year'?s", "warning", "Someone plans to copy last year's certificate without checking again."),
]
SUBSTITUTE = r"(substitut|equiv|instead of|in place of|alternate|alternative|late - |remplacement|sustitut)"
