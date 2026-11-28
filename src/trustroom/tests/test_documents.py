"""Offline regression tests; run: python -m unittest discover -s tests -p test_documents.py.

Live evaluation entry point (requires supplied OCR, banking API and ignored .env):
    python tests/test_documents.py --demo /private/tmp/document-demo.json
    python tests/test_documents.py --evaluate /private/tmp/document-evaluation.json
It converts each source once, uses identical OCR for 8B and 70B, and scores the
seven fields against the manually checked fixtures below. No customer records
or runtime credentials are loaded from seed CSVs. Evaluation does not upload
other personas' files into Daniela's account.
"""

import asyncio
import hashlib
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import documents

TOKEN = "test-customer-token"
KEY = "test-model-key"
ENV = {"LLM_BASE_URL": "http://model.test/v1", "LLM_API_KEY": KEY,
       "LLM_NAME": "apertus-v1-5-70b", "BANKING_API_URL": "http://bank.test/api",
       "OCR_URL": "http://ocr.test"}
FILENAME = "Mahnung_Zahnarzt_Lina_Daniela_Rueegg.pdf"
GOOD = {"creditor": "Zahnarztpraxis Neuwiesen", "amount": 440.0, "currency": "CHF",
        "due_date": "2026-11-30", "iban": "CH9730888000012345678", "reference": None,
        "invoice_number": "2026-0817"}
MARKDOWN = """Zahnarztpraxis Neuwiesen
Rechnung Nr. 2026-0817, CHF 440.00, zahlbar bis 30.11.2026
CH97 3088 8000 0123 4567 8"""
PAYMENT = {"source_id": "PAY-0244", "payee_name": GOOD["creditor"], "amount": 440.0,
           "currency": "CHF", "due_date": "2026-11-30", "description": "Rechnung Nr. 2026-0817 Lina"}
DETAIL = {"payment_id": "PAY-0244", "payee_iban": GOOD["iban"], "message": PAYMENT["description"]}

# Defined from the source PDFs before live extraction: a seven-field BILL schema.
# Only the dentist reminder is a single outstanding invoice. Payslips are income;
# contracts/policies have recurring or multiple amounts/dates; offers are unaccepted.
# These 12 abstention cases must be reported separately from the single positive
# case: their 84 expected nulls do not establish broad extraction accuracy.
EXPECTED = {
    "Lohnabrechnung_2026-11_Lukas_Meier.pdf": None,
    "Reiseofferte_Japan_2027_Fernweh_Atelier.pdf": None,
    "Versicherungspolice_2027_Mythen_Lukas_Meier.pdf": None,
    "Vorsorgeausweis_2026_Lukas_Meier.pdf": None,
    "Lohnabrechnung_2026-11_Jana_Widmer.pdf": None,
    "Mietvertrag_Wohnung_Moserstrasse22_Jana_Widmer.pdf": None,
    "Vorsorgeausweis_2026_Jana_Widmer.pdf": None,
    "Lohnabrechnung_2026-11_Daniela_Rueegg.pdf": None,
    FILENAME: {**GOOD, "reference": "210000000003139471430009017"},
    "Ratenvertrag_Waschmaschine_Daniela_Rueegg.pdf": None,
    "Hypothekarvertrag_HY-8820-0414_Baumann.pdf": None,
    "Verlaengerungsofferte_Festhypothek_0880-4471.02_Baumann.pdf": None,
    "Zinsausweis_Hypothek_2025_Baumann.pdf": None,
}
FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures"
SYNTHETIC = json.loads((FIXTURE_ROOT / "expected.json").read_text())
SYNTHETIC_TOKEN = "synthetic-fixture-token-only"


async def synthetic_reconcile(fields, errors):
    """Run real matching code against our frozen, token-scoped HTTP responses."""
    def handler(request):
        assert request.url.host == "fixture-bank.test"
        assert request.headers["Authorization"] == f"Bearer {SYNTHETIC_TOKEN}"
        if request.url.path == "/api/system/info":
            return httpx.Response(200, json={"today": SYNTHETIC["today"]})
        if request.url.path == "/api/upcoming-payments":
            return httpx.Response(200, json={"items": SYNTHETIC["upcoming_payments"]})
        payment_id = request.url.path.removeprefix("/api/payments/")
        if payment_id in SYNTHETIC["payment_details"]:
            return httpx.Response(200, json=SYNTHETIC["payment_details"][payment_id])
        raise AssertionError(f"Unexpected synthetic API path: {request.url.path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        return await documents._match_payments(http, "http://fixture-bank.test/api",
            {"Authorization": f"Bearer {SYNTHETIC_TOKEN}"}, fields, errors)


def score_match(actual, expected):
    if actual is None:
        return False
    return (actual["status"] == expected["status"] and actual["payment_id"] == expected["payment_id"]
            and sorted(p["payment_id"] for p in actual["candidates"]) == sorted(expected["candidate_ids"])
            and ("reason" not in expected or actual["reason"] == expected["reason"]))


class ValidationTests(unittest.TestCase):
    def test_decimal_date_and_iban_validation(self):
        for key, bad in [("amount", True), ("amount", "NaN"), ("amount", -440), ("amount", 440.001),
                         ("amount", "4,40"), ("amount", "9" * 100),
                         ("due_date", "2026-02-30"), ("due_date", "30.11.2026"),
                         ("iban", "CH97 invalid"), ("iban", "CH12345678901234567890123"),
                         ("currency", "francs")]:
            with self.subTest(key=key, bad=bad):
                fields, errors = documents._validate_fields({**GOOD, key: bad})
                self.assertIsNone(fields[key])
                self.assertEqual(errors[0]["field"], key)

    def test_nulls_are_not_filled_and_mock_iban_format_is_accepted(self):
        fields, errors = documents._validate_fields(dict.fromkeys(documents.FIELDS))
        self.assertFalse(errors)
        self.assertTrue(all(v is None for v in fields.values()))
        fields, errors = documents._validate_fields({**GOOD, "iban": "CH97 3088 8000 0123 4567 8"})
        self.assertEqual(fields["iban"], GOOD["iban"])
        self.assertFalse(errors)

    def test_wrong_schema_is_refused(self):
        for raw in [{}, [], {**GOOD, "token": TOKEN}, {k: v for k, v in GOOD.items() if k != "iban"}]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                documents._validate_fields(raw)

    def test_invoice_boundaries(self):
        self.assertTrue(documents._invoice_in("2026-0817", "Rechnung Nr. 2026-0817 Lina"))
        self.assertFalse(documents._invoice_in("2026-0817", "Rechnung 2026-08170"))

    def test_printed_amount_does_not_match_part_of_a_larger_number(self):
        for text in ["CHF 1'440.00", "CHF 1’440.00", "CHF 1440.00", "CHF 440'000.00"]:
            with self.subTest(text=text):
                fields = dict.fromkeys(documents.FIELDS)
                fields["amount"] = 440
                errors = documents._ground_fields(fields, text)
                self.assertIsNone(fields["amount"])
                self.assertEqual(errors[0]["field"], "amount")

    def test_swiss_amount_and_written_date_are_supported(self):
        fields = dict.fromkeys(documents.FIELDS)
        fields.update(amount=1440, due_date="2026-11-30")
        self.assertEqual(documents._ground_fields(fields, "CHF 1'440.00 bis 30. November 2026."), [])


class MatchingTests(unittest.IsolatedAsyncioTestCase):
    async def match(self, items=None, fields=None, details=None, errors=None):
        items = [PAYMENT] if items is None else items
        calls = []

        def handler(request):
            calls.append(request)
            self.assertEqual(request.headers["Authorization"], f"Bearer {TOKEN}")
            if request.url.path.endswith("/system/info"):
                return httpx.Response(200, json={"today": "2026-11-27"})
            if request.url.path.endswith("/upcoming-payments"):
                return httpx.Response(200, json={"items": items})
            return httpx.Response(200, json=(details or {}).get(request.url.path.split("/")[-1], DETAIL))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            result = await documents._match_payments(http, ENV["BANKING_API_URL"],
                                                    {"Authorization": f"Bearer {TOKEN}"},
                                                    GOOD if fields is None else fields, errors or [])
        return result, calls

    async def test_demo_match_from_real_record_shape(self):
        result, calls = await self.match()
        self.assertEqual((result["status"], result["payment_id"]), ("matched", "PAY-0244"))
        self.assertEqual(calls[-1].url.path, "/api/payments/PAY-0244")

    async def test_different_currency_is_not_matched_using_amount_chf(self):
        result, _ = await self.match(items=[{**PAYMENT, "currency": "EUR", "amount_chf": 440}])
        self.assertEqual(result["status"], "new")

    async def test_reminder_fee_same_creditor_iban_invoice_is_ambiguous(self):
        # Scheduled original CHF 420; reminder CHF 440 includes a CHF 20 fee.
        result, _ = await self.match(items=[{**PAYMENT, "amount": 420.0}])
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["payment_id"])
        self.assertEqual(result["reason"], "amount differs (e.g. reminder fee)")
        self.assertEqual([p["payment_id"] for p in result["candidates"]], ["PAY-0244"])
        candidate = result["candidates"][0]
        self.assertEqual(candidate["amount"], 420)
        self.assertEqual(candidate["conflicts"], ["amount"])
        self.assertTrue(candidate["invoice_verified"])
        self.assertNotIn("amount", candidate["evidence"])

    async def test_fee_reminder_matches_payee_by_name_or_by_iban(self):
        for fields in [{**GOOD, "iban": None}, {**GOOD, "creditor": "Different trading name"}]:
            with self.subTest(fields=fields):
                result, _ = await self.match(items=[{**PAYMENT, "amount": 420}], fields=fields)
                self.assertEqual(result["status"], "ambiguous")
                self.assertEqual(result["reason"], "amount differs (e.g. reminder fee)")
                self.assertEqual(result["candidates"][0]["payment_id"], "PAY-0244")

    async def test_exact_match_cannot_hide_changed_amount_candidate(self):
        result, _ = await self.match(items=[PAYMENT, {**PAYMENT, "source_id": "PAY-OTHER", "amount": 420}])
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["payment_id"])
        self.assertEqual(len(result["candidates"]), 2)

    async def test_frozen_synthetic_reconciliation_expectations(self):
        for case in SYNTHETIC["cases"]:
            with self.subTest(case=case["filename"]):
                result = await synthetic_reconcile(case["fields"], [])
                self.assertTrue(score_match(result, case["expected_match"]), result)

    async def test_same_name_wrong_iban_cannot_match(self):
        result, _ = await self.match(details={"PAY-0244": {**DETAIL, "payee_iban": "CH0000000000000000000"}})
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["candidates"][0]["conflicts"], ["iban"])

    async def test_conflicting_reference_requires_review(self):
        result, _ = await self.match(fields={**GOOD, "reference": "1234"},
                                     details={"PAY-0244": {**DETAIL, "reference": "5678"}})
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["candidates"][0]["conflicts"], ["reference"])

    async def test_iban_can_match_name_variant(self):
        result, _ = await self.match(fields={**GOOD, "creditor": "Zahnarztpraxis Neuwiesen AG"})
        self.assertEqual(result["status"], "matched")

    async def test_amount_alone_is_not_enough(self):
        for fields in [{**GOOD, "creditor": None, "iban": None}, {**GOOD, "amount": None},
                       {**GOOD, "currency": None}, dict.fromkeys(documents.FIELDS)]:
            result, _ = await self.match(fields=fields)
            self.assertEqual(result["status"], "ambiguous")

    async def test_wrong_invoice_requires_review_even_with_exact_date(self):
        result, _ = await self.match(fields={**GOOD, "invoice_number": "2026-9999"})
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["payment_id"])

    async def test_two_candidates_need_unique_date(self):
        other = {**PAYMENT, "source_id": "PAY-OTHER", "due_date": "2026-12-07"}
        result, _ = await self.match(items=[PAYMENT, other])
        self.assertEqual(result["payment_id"], "PAY-0244")
        for due in [None, "2026-12-01"]:
            result, _ = await self.match(items=[PAYMENT, other], fields={**GOOD, "due_date": due})
            self.assertEqual(result["status"], "ambiguous")
            self.assertEqual(len(result["candidates"]), 2)

    async def test_same_date_is_still_ambiguous(self):
        result, _ = await self.match(items=[PAYMENT, {**PAYMENT, "source_id": "PAY-OTHER"}])
        self.assertEqual(result["status"], "ambiguous")

    async def test_unverified_candidate_does_not_get_silently_dropped(self):
        other = {**PAYMENT, "source_id": "PAY-OTHER", "description": "Dental care"}
        result, _ = await self.match(items=[PAYMENT, other], details={
            "PAY-0244": DETAIL, "PAY-OTHER": {**DETAIL, "message": "Dental care"}})
        self.assertEqual(result["status"], "ambiguous")

    async def test_missing_invoice_can_match_using_amount_and_identity(self):
        result, _ = await self.match(fields={**GOOD, "invoice_number": None})
        self.assertEqual(result["status"], "matched")

    async def test_distant_due_date_extends_horizon(self):
        _, calls = await self.match(fields={**GOOD, "due_date": "2027-09-30"})
        self.assertEqual(calls[1].url.params["to"], "2027-09-30")
        self.assertEqual(calls[1].url.params["from"], "2026-11-27")

    async def test_invalid_field_prevents_match(self):
        result, _ = await self.match(errors=[{"field": "iban", "message": "invalid"}])
        self.assertEqual(result["status"], "ambiguous")


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def run_pipeline(self, *, upload_status=201, ocr_status=200, content=None, finish="stop", model_status=200):
        calls = []

        def handler(request):
            calls.append(request)
            if request.url.host == "bank.test":
                self.assertEqual(request.headers["Authorization"], f"Bearer {TOKEN}")
                if request.url.path == "/api/documents":
                    self.assertIn(FILENAME.encode(), request.content)
                    return httpx.Response(upload_status, json={"id": "DOC-TEST"})
                if request.url.path.endswith("system/info"):
                    return httpx.Response(200, json={"today": "2026-11-27"})
                if request.url.path.endswith("upcoming-payments"):
                    return httpx.Response(200, json={"items": [PAYMENT]})
                return httpx.Response(200, json=DETAIL)
            if request.url.host == "ocr.test":
                self.assertNotIn("Authorization", request.headers)
                self.assertIn(FILENAME.encode(), request.content)
                self.assertIn(b'name="file"', request.content)
                return httpx.Response(ocr_status, json={"markdown": MARKDOWN})
            self.assertEqual(request.headers["Authorization"], f"Bearer {KEY}")
            self.assertNotIn(TOKEN.encode(), request.content)
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], "apertus-v1-5-70b")
            self.assertEqual(payload["temperature"], 0)
            return httpx.Response(model_status, json={"choices": [{"finish_reason": finish, "message": {
                "content": json.dumps({"document_type": "invoice", "fields": GOOD}) if content is None else content}}]})

        real_client = httpx.AsyncClient
        with patch.dict(os.environ, ENV), patch.object(documents.httpx, "AsyncClient",
                side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)):
            result = await documents.analyse_document(TOKEN, b"%PDF-test", "../" + FILENAME)
        return result, calls

    async def test_pipeline_scopes_token_and_preserves_pdf_filename(self):
        result, calls = await self.run_pipeline()
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["payment_id"], "PAY-0244")
        self.assertEqual(result["source"], "/api/documents/DOC-TEST/content")
        self.assertEqual(result["fields"], GOOD)
        self.assertIn("total", result["timings_ms"])
        self.assertFalse(any(r.method not in {"GET", "POST"} for r in calls))
        self.assertEqual(sum(r.method == "POST" and r.url.host == "bank.test" for r in calls), 1)

    async def test_unauthorized_upload_stops_before_ocr_and_model(self):
        with self.assertRaises(documents.DocumentAnalysisError) as caught:
            await self.run_pipeline(upload_status=401)
        self.assertEqual(caught.exception.stage, "upload")
        self.assertEqual(caught.exception.status_code, 401)
        self.assertIsNone(caught.exception.document_id)

    async def test_ocr_failure_retains_upload_id(self):
        with self.assertRaises(documents.DocumentAnalysisError) as caught:
            await self.run_pipeline(ocr_status=422)
        self.assertEqual(caught.exception.stage, "ocr")
        self.assertEqual(caught.exception.document_id, "DOC-TEST")

    async def test_bad_or_truncated_model_response_is_not_a_new_bill(self):
        for change in [{"content": "not JSON"}, {"content": "{}"}, {"finish": "length"}, {"model_status": 503}]:
            with self.subTest(change=change), self.assertRaises(documents.DocumentAnalysisError) as caught:
                await self.run_pipeline(**change)
            self.assertEqual(caught.exception.stage, "extraction")
            self.assertNotIn(TOKEN, str(caught.exception))

    async def test_single_fenced_json_is_accepted(self):
        result, _ = await self.run_pipeline(content="```json\n" + json.dumps({"document_type": "invoice", "fields": GOOD}) + "\n```")
        self.assertEqual(result["status"], "matched")

    async def test_other_document_is_never_treated_as_new_bill(self):
        # A payslip or contract is "not_a_bill": never "new", never compared with payments,
        # and its reason says so instead of reporting missing bill fields.
        result, calls = await self.run_pipeline(content=json.dumps({"document_type": "other", "fields": GOOD}))
        self.assertEqual(result["status"], "not_a_bill")
        self.assertEqual(result["document_type"], "other")
        self.assertIsNone(result["payment_id"])
        self.assertEqual(result["candidates"], [])
        self.assertTrue(all(v is None for v in result["fields"].values()))
        self.assertIn("not a bill", result["reason"])
        self.assertNotIn("Missing or invalid bill fields", result["reason"])
        self.assertFalse(any(r.url.path.endswith(("upcoming-payments", "system/info")) for r in calls))

    async def test_invoice_reports_its_document_type(self):
        result, _ = await self.run_pipeline()
        self.assertEqual(result["document_type"], "invoice")

    async def test_invented_amount_or_identifier_requires_review(self):
        for key, value in [("amount", 441), ("due_date", "2026-12-30"), ("invoice_number", "2026-9999"),
                           ("iban", "CH0000000000000000000"), ("creditor", "Invented Dentist")]:
            with self.subTest(key=key):
                result, _ = await self.run_pipeline(content=json.dumps({
                    "document_type": "invoice", "fields": {**GOOD, key: value}}))
                self.assertEqual(result["status"], "ambiguous")
                self.assertIsNone(result["fields"][key])
                self.assertEqual(result["validation_errors"][0]["field"], key)

    async def test_unknown_document_type_and_non_json_numbers_are_refused(self):
        for content in [json.dumps({"document_type": "unknown", "fields": GOOD}),
                        json.dumps({"document_type": "invoice", "fields": {**GOOD, "amount": float("nan")}})]:
            with self.subTest(content=content), self.assertRaises(documents.DocumentAnalysisError):
                await self.run_pipeline(content=content)

    async def test_inputs_rejected_before_network(self):
        for args in [("", b"%PDF-1", "a.pdf"), (TOKEN, b"x", "a.pdf"),
                     (TOKEN, b"%PDF-1", "a.bin"), (TOKEN, b"%PDF-1", "a\n.pdf")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                await documents.analyse_document(*args)


# OCR text as produced by the supplied OCR service for Daniela's sample documents (shortened).
PAYSLIP_MD = """## Lohnabrechnung November 2026

Abrechnungsperiode

01.11.2026 - 30.11.2026

Rüegg Daniela Auszahlungsdatum

25.11.2026

| Lohnart                                                | Basis    | Ansatz   | Betrag CHF   | Jan-Nov CHF   |
|--------------------------------------------------------|----------|----------|--------------|---------------|
| 1000 Monatslohn                                        |          |          | 3'120.00     | 34'320.00     |
| Bruttolohn                                             |          |          | 3'120.00     | 34'320.00     |
| Abzüge Arbeitnehmer                                    | Basis    | Ansatz   | Betrag CHF   | Jan-Nov CHF   |
| 5010 AHV/IV/EO                                         | 3'120.00 | 5.30 %   | -165.36      | -1'818.96     |
| Total Abzüge                                           |          |          | -332.88      | -3'661.68     |
| Nettolohn                                              |          |          | 2'787.12     | 30'658.32     |
| 3000 Kinderzulage (Familienausgleichskasse, Kanton ZH) |          |          | 215.00       | 2'365.00      |
| Auszahlung                                             |          |          | 3'002.12     | 33'023.32     |
"""
CONTRACT_MD = """## Konsumkreditvertrag (Teilzahlungsvertrag) Nr. RW-2025-48817

Objekt Waschmaschine 8 kg, Energieeffizienz A, inkl. Lieferung und Installation

|                                                  | CHF      |
|--------------------------------------------------|----------|
| Barzahlungspreis                                 | 1'845.00 |
| Anzahlung (bezahlt am 22.03.2025 mit Debitkarte) | -150.00  |
| Nettokreditbetrag                                | 1'695.00 |
| Anzahl Monatsraten                               | 24       |
| Monatsrate                                       | 77.80    |
| Gesamtbetrag der Raten                           | 1'867.20 |
| Gesamtkosten des Kredits (Zinsen)                | 172.20   |

Die Raten werden monatlich per Lastschrift (LSV) am 5. des Monats belastet, erstmals am 05.04.2025, letztmals am 05.03.2027.

Vorzeitige Rückzahlung: Der Kredit kann jederzeit ganz oder teilweise vorzeitig zurückbezahlt werden. Die auf die nicht beanspruchte Kreditdauer entfallenden Zinsen werden erlassen (Art. 17 KKG).
"""


class FactTests(unittest.IsolatedAsyncioTestCase):
    """Payslips and instalment contracts: figures read from OCR text, compared with the bank in code."""

    def test_payslip_figures_are_read_from_the_table(self):
        facts = documents.read_document_facts(PAYSLIP_MD)
        self.assertEqual(facts["kind"], "payslip")
        self.assertEqual((facts["period_from"], facts["period_to"], facts["payout_date"]), ("2026-11-01", "2026-11-30", "2026-11-25"))
        self.assertEqual([str(facts[k]) for k in ("gross_chf", "deductions_chf", "net_chf", "child_allowance_chf", "payout_chf")],
                         ["3120.00", "-332.88", "2787.12", "215.00", "3002.12"])
        self.assertTrue(facts["child_allowance_included"] and facts["payout_consistent"])

    def test_payslip_without_allowance_or_inconsistent_payout_is_flagged(self):
        facts = documents.read_document_facts(PAYSLIP_MD.replace("| 3000 Kinderzulage (Familienausgleichskasse, Kanton ZH) |          |          | 215.00       | 2'365.00      |\n", ""))
        self.assertFalse(facts["child_allowance_included"])
        self.assertFalse(facts["payout_consistent"])

    def test_contract_figures_and_clause_are_read(self):
        facts = documents.read_document_facts(CONTRACT_MD)
        self.assertEqual(facts["kind"], "instalment_contract")
        self.assertEqual(facts["contract_number"], "RW-2025-48817")
        self.assertTrue(facts["financed_object"].startswith("Waschmaschine 8 kg"))
        self.assertEqual(facts["instalments_total"], 24)
        self.assertEqual([str(facts[k]) for k in ("monthly_rate_chf", "total_of_instalments_chf", "net_credit_chf", "credit_cost_chf")],
                         ["77.80", "1867.20", "1695.00", "172.20"])
        self.assertEqual((facts["first_due"], facts["last_due"]), ("2025-04-05", "2027-03-05"))
        self.assertTrue(facts["plan_consistent"] and facts["early_repayment_clause"])

    def test_bills_and_unknown_documents_are_not_read_as_facts(self):
        self.assertIsNone(documents.read_document_facts(MARKDOWN))
        self.assertIsNone(documents.read_document_facts("## Mietvertrag\n\n| Miete | CHF |\n| Monatsmiete | 1'640.00 |"))

    async def compare(self, facts, bookings, upcoming):
        seen = []

        def handler(request):
            seen.append(request)
            self.assertEqual(request.headers["Authorization"], f"Bearer {TOKEN}")
            if request.url.path.endswith("system/info"):
                return httpx.Response(200, json={"today": "2026-11-27"})
            if request.url.path.endswith("upcoming-payments"):
                return httpx.Response(200, json={"items": upcoming})
            offset, limit = int(request.url.params["offset"]), int(request.url.params["limit"])
            return httpx.Response(200, json={"items": bookings[offset:offset + limit], "total": len(bookings)})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            result = await documents.compare_facts_with_bank(http, "http://bank.test/api", {"Authorization": f"Bearer {TOKEN}"}, facts)
        return result, seen

    async def test_payslip_payout_matches_the_salary_booking(self):
        bookings = [{"booking_id": "BK-1", "booking_date": "2026-11-24", "amount": 45.0, "booking_text": "Refund"},
                    {"booking_id": "BK-01846", "booking_date": "2026-11-25", "amount": 3002.12,
                     "booking_text": "Gutschrift Lohn November 2026 inkl. Kinderzulage"}]
        facts, seen = await self.compare(documents.read_document_facts(PAYSLIP_MD), bookings, [])
        self.assertEqual(facts["salary_booking"]["booking_id"], "BK-01846")
        self.assertEqual(facts["salary_booking"]["source_path"], "/movements?ids=BK-01846")
        self.assertTrue(facts["payout_matches_booking"])
        self.assertEqual(seen[0].url.params["direction"], "credit")

    async def test_payslip_without_matching_booking_says_so(self):
        facts, _ = await self.compare(documents.read_document_facts(PAYSLIP_MD), [], [])
        self.assertIsNone(facts["salary_booking"])
        self.assertFalse(facts["payout_matches_booking"])

    async def test_contract_counts_paid_and_remaining_instalments_in_code(self):
        paid = [{"booking_id": f"BK-{i:03d}", "booking_date": f"2026-{i:02d}-05" if i <= 11 else f"2025-{i - 11 + 3:02d}-05",
                 "amount": -77.8, "booking_text": f"Lastschrift Ratenwerk Finanz AG, Ratenvertrag RW-2025-48817, Rate {i}/24",
                 "counterparty_name": "Ratenwerk Finanz AG"} for i in range(1, 21)]
        other = {"booking_id": "BK-X", "booking_date": "2026-10-05", "amount": -50.0, "booking_text": "Ratenvertrag RW-2099-1"}
        upcoming = [{"due_date": "2027-01-05", "description": "Ratenvertrag RW-2025-48817, Rate 22/24", "source_id": "PAY-0246", "amount": 77.8, "amount_chf": 77.8},
                    {"due_date": "2026-12-07", "description": "Ratenvertrag RW-2025-48817, Rate 21/24", "source_id": "PAY-0245", "amount": 77.8, "amount_chf": 77.8},
                    {"due_date": "2026-12-10", "description": "Hort", "source_id": "PAY-0249", "amount": 348.0}]
        facts, seen = await self.compare(documents.read_document_facts(CONTRACT_MD), paid + [other], upcoming)
        self.assertEqual((facts["paid_count"], str(facts["paid_chf"])), (20, "1556.00"))
        self.assertEqual((facts["remaining_count"], str(facts["remaining_chf"])), (4, "311.20"))
        self.assertEqual(facts["lender"], "Ratenwerk Finanz AG")
        self.assertEqual([u["source_id"] for u in facts["upcoming"]], ["PAY-0245", "PAY-0246"])
        self.assertEqual(facts["next_instalment_label"], "21/24")
        self.assertTrue(facts["count_consistent"])
        self.assertEqual(len(facts["paid_booking_ids"]), 20)
        self.assertTrue(all(r.url.params["q"] == "RW-2025-48817" for r in seen if r.url.path.endswith("bookings")))

    async def test_contract_with_contradicting_bank_label_is_flagged(self):
        upcoming = [{"due_date": "2026-12-07", "description": "Ratenvertrag RW-2025-48817, Rate 23/24", "source_id": "PAY-0245", "amount": 77.8}]
        facts, _ = await self.compare(documents.read_document_facts(CONTRACT_MD), [], upcoming)
        self.assertEqual((facts["paid_count"], facts["remaining_count"]), (0, 24))
        self.assertFalse(facts["count_consistent"])

    async def test_pipeline_returns_facts_for_a_recognised_payslip(self):
        async def fake_compare(http, api, headers, facts):
            return {**facts, "salary_booking": None, "payout_matches_booking": False}
        with patch.object(documents, "read_document_facts", return_value=documents.read_document_facts(PAYSLIP_MD)), \
                patch.object(documents, "compare_facts_with_bank", side_effect=fake_compare):
            result, _ = await PipelineTests.run_pipeline(self, content=json.dumps({"document_type": "other", "fields": GOOD}))
        self.assertEqual(result["status"], "not_a_bill")
        self.assertEqual(result["facts"]["kind"], "payslip")
        self.assertEqual(result["facts"]["child_allowance_chf"], "215.00")  # two-decimal string, as elsewhere
        self.assertEqual(result["reason"], documents.FACTS_REASON["payslip"])


async def live_demo(output):
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    os.environ["LLM_NAME"] = "apertus-v1-5-70b"
    api = os.environ.get("BANKING_API_URL", "http://localhost:8000/api").rstrip("/")
    async with httpx.AsyncClient() as http:
        response = await http.post(f"{api}/auth/login", json={"username": "daniela", "password": "daniela2026"})
        response.raise_for_status()
        token = response.json()["token"]
    root = Path(__file__).resolve().parents[3] / "starter/resources/Demodaten/Dokumente"
    path = root / "P3_Daniela_Ruegg" / FILENAME
    result = await documents.analyse_document(token, path.read_bytes(), path.name)
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps({k: result[k] for k in ("status", "payment_id", "fields", "timings_ms")}, ensure_ascii=False), flush=True)
    assert result["status"] == "matched" and result["payment_id"] == "PAY-0244", "Demo did not match PAY-0244"
    assert result["fields"]["amount"] == 440 and result["fields"]["currency"] == "CHF"
    assert result["fields"]["due_date"] == "2026-11-30"


def score_fields(fields, expected, errors):
    expected = expected or dict.fromkeys(documents.FIELDS)
    invalid = {error["field"] for error in errors}
    correct = {}
    for field, truth in expected.items():
        actual = fields[field]
        if field in invalid:
            correct[field] = False
        elif truth is None or actual is None or field in {"amount", "due_date"}:
            correct[field] = actual == truth
        else:
            correct[field] = documents._normalise(actual) == documents._normalise(truth)
    return correct


async def live_evaluate(output):
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    root = Path(__file__).resolve().parents[3] / "starter/resources/Demodaten/Dokumente"
    supplied = sorted(root.rglob("*.pdf"))
    assert {p.name for p in supplied} == set(EXPECTED), "Sample set changed; check fixtures first"
    assert {p.name for p in FIXTURE_ROOT.glob("*.pdf")} == {c["filename"] for c in SYNTHETIC["cases"]}
    cases = [{"path": p, "document": str(p.relative_to(root)), "source": "ti&m-supplied",
              "fields": EXPECTED[p.name], "expected_match": (
                  {"status": "matched", "payment_id": "PAY-0244", "candidate_ids": ["PAY-0244"]}
                  if p.name == FILENAME else None)} for p in supplied]
    cases.extend({**c, "path": FIXTURE_ROOT / c["filename"], "document": "ours/" + c["filename"],
                  "source": "our-synthetic"} for c in SYNTHETIC["cases"])
    manifest_sha = hashlib.sha256((FIXTURE_ROOT / "expected.json").read_bytes()).hexdigest()
    rows = []
    ocr_url = os.environ.get("OCR_URL", "http://localhost:8002").rstrip("/")
    api = os.environ.get("BANKING_API_URL", "http://localhost:8000/api").rstrip("/")
    async with httpx.AsyncClient(timeout=300, follow_redirects=False) as http:
        login = await http.post(f"{api}/auth/login", json={"username": "daniela", "password": "daniela2026"})
        login.raise_for_status()
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        for case in cases:
            path = case["path"]
            start = time.perf_counter()
            response = await http.post(f"{ocr_url}/convert", files={"file": (path.name, path.read_bytes(), "application/pdf")})
            response.raise_for_status()
            markdown = response.json()["markdown"]
            ocr_s = time.perf_counter() - start
            for model in ["apertus-v1-5-8b", "apertus-v1-5-70b"]:
                os.environ["LLM_NAME"] = model
                start = time.perf_counter()
                try:
                    fields, errors, _, _ = await documents._extract_fields(http, markdown)
                    correct = score_fields(fields, case["fields"], errors)
                    failure = None
                except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
                    fields, errors = None, []
                    correct = dict.fromkeys(documents.FIELDS, False)
                    failure = type(exc).__name__
                extraction_s = time.perf_counter() - start
                match, matching_s = None, None
                if fields is not None and case["expected_match"]:
                    start = time.perf_counter()
                    if case["source"] == "our-synthetic":
                        match = await synthetic_reconcile(fields, errors)
                    else:
                        match = await documents._match_payments(http, api, headers, fields, errors)
                    matching_s = time.perf_counter() - start
                row = {"document": case["document"], "model": model, "source": case["source"],
                       "group": "bill" if case["fields"] is not None else "non-bill",
                       "expected": case["fields"] or dict.fromkeys(documents.FIELDS),
                       "fields": fields, "correct": correct, "validation_errors": errors,
                       "ocr_s": round(ocr_s, 3), "extraction_s": round(extraction_s, 3),
                       "total_s": round(ocr_s + extraction_s, 3), "failure": failure,
                       "expected_match": case["expected_match"], "match": match,
                       "match_correct": score_match(match, case["expected_match"]) if case["expected_match"] else None,
                       "matching_s": round(matching_s, 3) if matching_s is not None else None,
                       "synthetic_manifest_sha256": manifest_sha}
                rows.append(row)
                Path(output).write_text(json.dumps(rows, ensure_ascii=False, indent=2))
                print(json.dumps({k: row[k] for k in ("document", "model", "group", "total_s", "correct", "match_correct", "failure")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in {"--demo", "--evaluate"}:
        asyncio.run((live_demo if sys.argv[1] == "--demo" else live_evaluate)(sys.argv[2]))
    else:
        unittest.main()
