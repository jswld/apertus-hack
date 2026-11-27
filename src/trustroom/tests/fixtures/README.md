# Our synthetic bill fixtures

Created 2026-11-27 [chatgpt] for the team's document matcher. **These are our test
data, not ti&m data.** All creditors, people, invoices, account details and
references are fictional. Do not pay them. The intentionally fake IBANs and RF
references test printed-field extraction and structural validation, not bank or
checksum validity. No PDF contains a QR code.

`expected.json` was committed before PDF generation or model evaluation. It
defines seven extraction fields and expected reconciliation outcomes against a
small synthetic upcoming-payment list. `generate.py` independently authors the
invoice content and does not read the expected results. Run it with Python and
`reportlab` to regenerate the seven one-page digital PDFs deterministically.

| PDF | Expected reconciliation |
|---|---|
| `synthetic_01_new_unscheduled.pdf` | `new` |
| `synthetic_02_reminder_with_fee.pdf` | `ambiguous`, candidate `PAY-SYN-002`: CHF 420 scheduled, CHF 440 reminded |
| `synthetic_03_missing_iban.pdf` | `matched`, `PAY-SYN-003`, using creditor name and invoice |
| `synthetic_04_different_creditor_same_amount.pdf` | `new`, although another creditor has CHF 440 scheduled |
| `synthetic_05_exact_duplicate.pdf` | `matched`, `PAY-SYN-005` |
| `synthetic_06_iban_only_amount_differs.pdf` | `ambiguous`, candidate `PAY-SYN-006`: name changed, same IBAN, amount differs |
| `synthetic_07_date_tiebreaker.pdf` | `matched`, `PAY-SYN-007B`, unique exact due date among two candidates |

Offline tests check these cases from the frozen fields. The live evaluator sends
the PDFs only to the supplied OCR and Apertus, then reconciles extracted fields
against an in-memory HTTP mock with a synthetic token. It never installs these
payments in the live banking API or uploads these files into a demo customer's
account. The original Daniela reminder still has its separate real-API demo.

Report the eight bills (seven ours, one supplied) separately from the 12 supplied
non-bills. Count present-field accuracy and correct nulls separately within the
bill group. This small digital-PDF set covers matching conditions, not realistic
scan noise, general creditor-name variation or model robustness.
