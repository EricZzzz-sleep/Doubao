"""Generate a second, completely different fictitious manufacturer to prove the engine is not tied to one dataset.

    python examples/make_lakeshore.py          -> examples/lakeshore_fabrication/ (+ examples/website/lakeshore_fabrication/)
    python -m tradeready.pipeline --data examples/lakeshore_fabrication

Lakeshore Fabrication (Example) Ltd., Windsor, Ontario: electrical enclosures. Different file names, different
column headers (English and French), a Spanish supplier certificate, and its own planted problems:
  * hinges from a distributor that cannot certify origin, while our BOM says "Canada"
  * a Mexican gasket certificate that has already expired
  * stainless sheet melted in India while the website says "100% Canadian steel"
  * customer PO uses a different HS code than our certificate
  * passport draft mass does not match the product list
  * two suppliers not on the approved vendor list; a supplier ISO certificate expired but listed as valid
Everything here is invented.
"""
import csv
from pathlib import Path

import openpyxl
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

ROOT = Path(__file__).parent
D = ROOT / "lakeshore_fabrication"
W = ROOT / "website" / "lakeshore_fabrication"
SELF = ["Lakeshore Fabrication (Example) Ltd.", "1450 Riverside Drive East, Windsor, ON N8Y 1A1, Canada",
        "519-555-0188 · orders@lakeshore-fab.example"]


def pdf(path, head, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(path), pagesize=letter)
    y = 750
    for i, l in enumerate(head + [""] + lines):
        c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", 11 if i == 0 else 9)
        c.drawString(50, y, l)
        y -= 14
    c.save()


def xlsx(path, sheets):
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.save(path)


def eml(path, frm, to, date, subj, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"From: {frm}\nTo: {to}\nDate: {date}\nSubject: {subj}\nMIME-Version: 1.0\n"
                    f"Content-Type: text/plain; charset=\"utf-8\"\n\n{body}\n")


def main():
    # ---- master data
    xlsx(D / "Sales" / "Product list 2026.xlsx", {"Models": [
        ["Lakeshore Fabrication - product list 2026"],
        ["Model", "Title", "Client", "Client P/N", "Weight (kg)", "Selling price CAD", "Total cost CAD"],
        ["LKE-400", "Galvanized steel enclosure with window", "Detroit Controls (Example) LLC", "DC-88120", 6.3, 214.0, 141.0],
        ["LKE-410", "Stainless washdown enclosure", "Électro Rhône (Exemple) SAS", "ER-4410", 4.2, 289.0, 176.0]]})
    xlsx(D / "Sales" / "Clients.xlsx", {"Clients": [
        ["Client", "Pays", "Courriel"],
        ["Detroit Controls (Example) LLC", "United States", "buyer@detroit-controls.example"],
        ["Électro Rhône (Exemple) SAS", "France", "achats@electro-rhone.example"]]})
    with open(D / "Purchasing" / "vendors.csv", "w", newline="") if (D / "Purchasing").mkdir(parents=True, exist_ok=True) is None else None as f:
        w = csv.writer(f)
        w.writerow(["Supplier", "Country", "Email"])
        w.writerow(["Great Lakes Steel Service (Example) Inc.", "Canada", "sales@greatlakes-steel.example"])
        w.writerow(["Shenzhen Clearview Plastics (Example) Co., Ltd.", "China", "export@clearview-plastics.example"])
        w.writerow(["Monterrey Sellos (Example) S.A. de C.V.", "Mexico", "ventas@monterrey-sellos.example"])
        w.writerow(["Ontario Hardware Supply (Example) Ltd.", "Canada", "counter@ontario-hardware.example"])
        w.writerow(["Acier Inox Laurentides (Example) inc.", "Canada", "ventes@inox-laurentides.example"])
    xlsx(D / "Quality" / "Approved vendors.xlsx", {"AVL": [
        ["Approved vendor list - rev 2026-01"],
        ["Supplier", "Status", "ISO status", "Approved since"],
        ["Great Lakes Steel Service (Example) Inc.", "Approved", "ISO 9001 valid", "2019-05-01"],
        ["Shenzhen Clearview Plastics (Example) Co., Ltd.", "Approved", "n/a", "2024-02-11"],
        ["Monterrey Sellos (Example) S.A. de C.V.", "Approved", "ISO 9001 valid", "2023-08-30"]]})

    # ---- BOMs: one CSV in English, one French workbook
    with open(D / "Engineering" / "LKE-400 bill of materials.csv", "w", newline="") if (D / "Engineering").mkdir(
            parents=True, exist_ok=True) is None else None as f:
        w = csv.writer(f)
        w.writerow(["Assembly", "Component", "Designation", "Quantity", "Unit", "Unit price", "Vendor",
                    "Country of origin", "HS code"])
        w.writerow(["LKE-400", "SH-GALV-16", "Galvanized steel sheet 16 ga", 5.1, "kg", 2.10, "Great Lakes Steel Service", "Canada", "7210.49"])
        w.writerow(["LKE-400", "WIN-PC-300", "Polycarbonate window 300x200", 1, "ea", 18.40, "Shenzhen Clearview Plastics", "China", "3920.61"])
        w.writerow(["LKE-400", "GSK-EPDM-1", "EPDM door gasket", 1, "ea", 6.20, "Monterrey Sellos", "Mexico", "4016.93"])
        w.writerow(["LKE-400", "HNG-SS-02", "Stainless hinge pair", 2, "ea", 9.75, "Ontario Hardware Supply", "Canada", "8302.10"])
        w.writerow(["LKE-400", "PWD-GRY", "Powder coat grey (consumable)", 0.2, "kg", 12.0, "Great Lakes Steel Service", "Canada", "3208.20"])
    xlsx(D / "Engineering" / "Nomenclatures inox.xlsx", {"LKE-410": [
        ["Nomenclature LKE-410 - boîtier inox"],
        ["Article", "Désignation", "Quantité", "Unité", "Prix unitaire", "Fournisseur", "Pays d'origine"],
        ["SH-SS304-14", "Tôle inox 304 calibre 14", 3.9, "kg", 6.80, "Acier Inox Laurentides", "Canada"],
        ["GSK-EPDM-1", "Joint de porte EPDM", 1, "ea", 6.20, "Monterrey Sellos", "Mexique"],
        ["HNG-SS-02", "Paire de charnières inox", 2, "ea", 9.75, "Ontario Hardware Supply", "Canada"]]})

    # ---- receiving log (French headers)
    xlsx(D / "Quality" / "Réception 2026.xlsx", {"Réception": [
        ["Registre de réception 2026"],
        ["Date reçu", "Fournisseur", "Article", "Quantité", "Lot", "Remarques"],
        ["2026-02-10", "Great Lakes Steel Service", "SH-GALV-16", 2000, "7H2201", "MTR reçu"],
        ["2026-06-02", "Great Lakes Steel Service", "SH-GALV-16", 2000, "7H2290", "MTR à suivre"],
        ["2026-03-15", "Acier Inox Laurentides", "SH-SS304-14", 800, "L-5521", "certificat d'usine reçu"],
        ["2026-04-01", "Ontario Hardware Supply", "HNG-SS-02", 1000, "", ""],
        ["2026-05-20", "Monterrey Sellos", "GSK-EPDM-1", 1500, "", ""],
        ["2026-03-01", "Shenzhen Clearview Plastics", "WIN-PC-300", 1200, "", ""]]})

    # ---- supplier documents
    pdf(D / "Purchasing" / "Great Lakes" / "MTR 7H2201.pdf",
        ["Great Lakes Steel Service (Example) Inc.", "88 Burlington Street, Hamilton, ON L8L 4H1, Canada"],
        ["MILL TEST REPORT", "Heat Number: 7H2201", "Material: ASTM A653 G90 galvanized sheet 16 ga (SH-GALV-16)",
         "Melted and poured in: Canada", "Yield 310 MPa  Tensile 380 MPa"])
    pdf(D / "Purchasing" / "Great Lakes" / "ISO cert.pdf",
        ["Northern Registrar (Example) Corp.", "Toronto, ON, Canada"],
        ["Certificate of Registration - ISO 9001:2015", "This is to certify that the quality management system of",
         "Great Lakes Steel Service (Example) Inc. has been assessed and registered.",
         "Valid from: 2023-06-01   Valid to: 2026-05-31"])
    pdf(D / "Purchasing" / "Clearview" / "CI-2026-0311.pdf",
        ["Shenzhen Clearview Plastics (Example) Co., Ltd.", "Bao'an District, Shenzhen, China"],
        ["COMMERCIAL INVOICE CI-2026-0311", "Buyer: Lakeshore Fabrication (Example) Ltd.",
         "WIN-PC-300 Polycarbonate window 300x200  qty 1200  USD 13.30", "Country of Origin: China",
         "Incoterms: FOB Shenzhen"])
    pdf(D / "Purchasing" / "Monterrey" / "Certificacion T-MEC 2025.pdf",
        ["Monterrey Sellos (Example) S.A. de C.V.", "Av. Industrial 300, Monterrey, N.L., México"],
        ["CERTIFICACIÓN DE ORIGEN T-MEC / USMCA / CUSMA", "Exportador y productor: Monterrey Sellos (Example) S.A. de C.V.",
         "Importador: Lakeshore Fabrication (Example) Ltd., Windsor, ON, Canada",
         "Periodo: Válido desde 2025-11-01  Válido hasta 2026-10-31",
         "Bienes: Joint EPDM door gasket GSK-EPDM-1   4016.93   B   México",
         "Firma: Ing. Laura Garza, Gerente de Exportación"])
    pdf(D / "Purchasing" / "Ontario Hardware" / "origin statement.pdf",
        ["Ontario Hardware Supply (Example) Ltd.", "12 Industrial Rd, London, ON N6E 2S8, Canada"],
        ["Supplier Declaration of Origin", "We are a distributor and do not certify the origin of goods we resell.",
         "HNG-SS-02 Stainless hinge pair - Origin: various / unknown (multiple sources)"])
    pdf(D / "Purchasing" / "Inox Laurentides" / "Certificat L-5521.pdf",
        ["Acier Inox Laurentides (Example) inc.", "200 boul. Industriel, Boisbriand (Québec) J7H 1B1"],
        ["CERTIFICAT D'USINE", "Numéro de lot : L-5521", "Produit : tôle inox 304 calibre 14 (SH-SS304-14)",
         "Pays de coulée : Inde", "Contenu recyclé : 60 %", "Empreinte : 3,4 kg CO2e/kg"])

    # ---- customers
    pdf(D / "Sales" / "Detroit Controls PO 7781.pdf",
        ["Detroit Controls (Example) LLC", "4000 Example Ave, Detroit, MI 48201, USA"],
        ["PURCHASE ORDER 7781", "Vendor: Lakeshore Fabrication (Example) Ltd.",
         "LKE-400 Enclosure DC-88120  HTS 8538.90  qty 900  USD 155.00",
         "Supplier shall provide a USMCA certification of origin."])
    eml(D / "Sales" / "Electro Rhone passport request.eml", "Claire Martin <achats@electro-rhone.example>",
        "orders@lakeshore-fab.example", "Tue, 06 Oct 2026 09:00:00 +0200", "Passeport produit LKE-410",
        "Bonjour,\nPour le LKE-410 nous avons besoin des valeurs pour les specific lots utilisés (contenu recyclé, "
        "pays de coulée) avec le certificat du fournisseur.\nCordialement, Claire")

    # ---- our own documents
    pdf(D / "Trade" / "USMCA certification Detroit Controls.pdf", SELF,
        ["Blanket Certification of Origin (USMCA / CUSMA)", "Certifier: Exporter and producer. Dan Kowalski, Shipping lead",
         "Exporter: Lakeshore Fabrication (Example) Ltd.", "Importer: Detroit Controls (Example) LLC, Detroit, MI",
         "Blanket period: from 2026-07-01 to 2027-06-30",
         "LKE-400  Galvanized steel enclosure with window  7326.90  B"])
    xlsx(D / "Trade" / "Passeport LKE-410 brouillon.xlsx", {"Champs": [
        ["Passeport produit LKE-410 - brouillon"],
        ["Champ", "Valeur", "Source"],
        ["Masse nette (kg)", 4.8, "estimation"],
        ["Contenu recyclé", "25 %", "valeur typique"],
        ["Origine de l'acier", "Canada", "fournisseur québécois"]]})
    eml(D / "Admin" / "RE cert renewal.eml", "Dan Kowalski <dan@lakeshore-fab.example>",
        "orders@lakeshore-fab.example", "Mon, 29 Jun 2026 08:00:00 -0400", "RE: USMCA cert renewal",
        "Just copy last year's certificate and change the dates, nothing has changed.\nDan")
    eml(D / "Admin" / "Bowling night.eml", "hr@lakeshore-fab.example", "all@lakeshore-fab.example",
        "Fri, 04 Sep 2026 10:00:00 -0400", "Bowling night!", "Team bowling night Friday, lanes booked.")
    xlsx(D / "Admin" / "payroll_DO_NOT_SHARE.xlsx", {"Payroll": [["Employee", "SIN", "Salary"], ["J. Doe", "000-000-000", 1]]})
    pdf(D / "Marketing" / "Lakeshore brochure.pdf", SELF,
        ["Lakeshore enclosures: built tough in Windsor.", "100% Canadian steel in every enclosure.",
         "Made in Canada since 1998."])
    W.mkdir(parents=True, exist_ok=True)
    (W / "index.html").write_text("<html><body><h1>Lakeshore Fabrication (Example) Ltd.</h1>"
                                  "<p>100% Canadian steel. Made in Canada.</p></body></html>")
    print("written", D)


if __name__ == "__main__":
    main()
