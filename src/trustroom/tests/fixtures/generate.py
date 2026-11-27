"""Generate our own deterministic digital test invoices, independently of expected.json.

Development-only dependency: reportlab. Does not read or mutate ti&m documents
or banking data. Regeneration: python tests/fixtures/generate.py.
"""

from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas


# Independently authored document content. No expected classifications, match
# results or scheduled-payment IDs are printed on the PDFs or sent to Apertus.
BILLS = [
    {
        "file": "synthetic_01_new_unscheduled.pdf", "creditor": "Feldweg Veloservice AG",
        "title": "Rechnung", "invoice": "SYN-VELO-2026-001", "date": "10.12.2026",
        "items": [("Veloservice und Ersatzteile", "185.50")], "total": "185.50",
        "iban": "CH00 0000 0000 0000 0000 1", "reference": "RF00SYNTHETIC001",
    },
    {
        "file": "synthetic_02_reminder_with_fee.pdf", "creditor": "Suedtor Dental AG",
        "title": "2. Mahnung", "invoice": "SYN-DENT-2026-002", "date": "30.11.2026",
        "items": [("Offener Rechnungsbetrag", "420.00"), ("Mahngebuehr", "20.00")],
        "total": "440.00", "iban": "CH00 0000 0000 0000 0000 2", "reference": "RF00SYNTHETIC002",
    },
    {
        "file": "synthetic_03_missing_iban.pdf", "creditor": "Bach Textilpflege AG",
        "title": "Rechnung", "invoice": "SYN-TEXT-2026-003", "date": "05.12.2026",
        "items": [("Textilreinigung", "129.90")], "total": "129.90", "iban": None, "reference": None,
    },
    {
        "file": "synthetic_04_different_creditor_same_amount.pdf", "creditor": "Bergblick Optik AG",
        "title": "Rechnung", "invoice": "SYN-OPT-2026-004", "date": "08.12.2026",
        "items": [("Brillenglaeser und Anpassung", "440.00")], "total": "440.00",
        "iban": "CH00 0000 0000 0000 0000 8", "reference": None,
    },
    {
        "file": "synthetic_05_exact_duplicate.pdf", "creditor": "Linden IT Service AG",
        "title": "Rechnung", "invoice": "SYN-IT-2026-005", "date": "12.12.2026",
        "items": [("Computerwartung und Datensicherung", "240.00")], "total": "240.00",
        "iban": "CH00 0000 0000 0000 0000 5", "reference": "RF00SYNTHETIC005",
    },
    {
        "file": "synthetic_06_iban_only_amount_differs.pdf", "creditor": "Nordlicht Energiedienste AG",
        "title": "Zahlungserinnerung", "invoice": "SYN-EN-2026-006", "date": "15. Dezember 2026",
        "items": [("Offener Rechnungsbetrag", "96.75"), ("Mahngebuehr", "7.50")],
        "total": "104.25", "iban": "CH00 0000 0000 0000 0000 6", "reference": "RF00SYNTHETIC006",
    },
    {
        "file": "synthetic_07_date_tiebreaker.pdf", "creditor": "Papierwerk Beispiel AG",
        "title": "Rechnung", "invoice": "SYN-PW-2026-007", "date": "25.12.2026",
        "items": [("Buero- und Verbrauchsmaterial", "68.40")], "total": "68.40",
        "iban": "CH00 0000 0000 0000 0000 7", "reference": None,
    },
]


def generate():
    output = Path(__file__).resolve().parent
    for bill in BILLS:
        path = output / bill["file"]
        pdf = Canvas(str(path), pagesize=A4, invariant=1, pageCompression=1)
        pdf.setTitle(f"OUR SYNTHETIC TEST BILL - {bill['invoice']}")
        pdf.setAuthor("Hack Apertus team / Codex - not ti&m")
        pdf.setSubject("Fictional test fixture. No real payment instructions.")
        pdf.setFillColor(HexColor("#9A3412"))
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(48, 800, "OUR SYNTHETIC TEST DATA - NOT ti&m DATA")
        pdf.setStrokeColor(HexColor("#FDBA74"))
        pdf.line(48, 788, 547, 788)
        pdf.setFillColor(HexColor("#172554"))
        pdf.setFont("Helvetica-Bold", 19)
        pdf.drawString(48, 746, bill["creditor"])
        pdf.setFillColor(HexColor("#334155"))
        pdf.setFont("Helvetica", 10)
        pdf.drawString(48, 725, "Teststrasse 8, 8000 Musterstadt (fiktiv)")
        pdf.drawString(48, 682, "An: Mia Beispiel, Musterweg 12, 8000 Musterstadt")
        pdf.drawRightString(547, 660, "Ausgestellt am 27.11.2026")
        pdf.setFillColor(HexColor("#172554"))
        pdf.setFont("Helvetica-Bold", 22)
        pdf.drawString(48, 610, bill["title"])
        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(48, 584, "Rechnung Nr. " + bill["invoice"])
        pdf.setFont("Helvetica", 11)
        pdf.setFillColor(HexColor("#334155"))
        pdf.drawString(48, 553, "Bitte begleichen Sie den unten ausgewiesenen offenen Betrag.")
        pdf.setFillColor(HexColor("#E2E8F0"))
        pdf.rect(48, 504, 499, 25, fill=1, stroke=0)
        pdf.setFillColor(HexColor("#172554"))
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(60, 513, "Leistung")
        pdf.drawRightString(535, 513, "Betrag CHF")
        y = 481
        pdf.setFont("Helvetica", 11)
        for label, amount in bill["items"]:
            pdf.drawString(60, y, label)
            pdf.drawRightString(535, y, amount)
            y -= 27
        pdf.setStrokeColor(HexColor("#94A3B8"))
        pdf.line(48, y + 10, 547, y + 10)
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawString(60, y - 13, "Total offen CHF")
        pdf.drawRightString(535, y - 13, bill["total"])
        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(48, y - 53, "Zahlbar bis " + bill["date"])
        pdf.setFont("Helvetica", 11)
        y -= 101
        pdf.drawString(48, y, "Zahlbar an: " + bill["creditor"])
        y -= 24
        if bill["iban"]:
            pdf.drawString(48, y, "IBAN: " + bill["iban"])
        else:
            pdf.drawString(48, y, "Bankverbindung nicht angegeben.")
        if bill["reference"]:
            y -= 24
            pdf.drawString(48, y, "Zahlungsreferenz: " + bill["reference"])
        pdf.setStrokeColor(HexColor("#FDBA74"))
        pdf.line(48, 80, 547, 80)
        pdf.setFillColor(HexColor("#9A3412"))
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(48, 61, "Fiktive Daten unserer Testsuite. Nicht bezahlen. Kein QR-Code.")
        pdf.setFont("Helvetica", 8)
        pdf.drawString(48, 45, "Created 2026-11-27 [chatgpt]. All people, creditors and account details are invented.")
        pdf.showPage()
        pdf.save()
        print(path.name)


if __name__ == "__main__":
    generate()
