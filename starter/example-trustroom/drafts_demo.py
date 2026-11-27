"""Live comparison runner for drafts.py against Apertus (70B or 8B).

Loads starter/example-trustroom/.env (or falls back to ../../apertus.env if present),
runs both drafts once in German with Daniela Rüegg's demo facts, and prints JSON output
including elapsed_ms. Never prints credentials.
"""

import asyncio
import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

import drafts


def _load_env() -> None:
    here = Path(__file__).resolve().parent
    local_env = here / ".env"
    parent_env = here.parents[2] / "apertus.env"
    if local_env.is_file():
        load_dotenv(local_env, override=False)
    elif parent_env.is_file():
        load_dotenv(parent_env, override=False)


async def main() -> None:
    _load_env()
    bill = drafts.BillFacts(
        creditor="Zahnarztpraxis Neuwiesen",
        invoice_number="2026-0817",
        amount_chf=Decimal("440.00"),
        original_amount_chf=Decimal("420.00"),
        fee_chf=Decimal("20.00"),
        due_date=date(2026, 11, 30),
        iban="CH97 3088 8000 0123 4567 8",
        reminder_level=2,
        patient_name="Lina",
        payment_id="PAY-0244",
    )
    choice = drafts.InstalmentChoice(
        instalments=3,
        first_date=date(2026, 12, 23),
        interval_days=30,
        reason_text="Mein Gehalt kommt am 23.12., bis dahin wird es mit allen Rechnungen sehr knapp.",
        language="de",
        sender_name="Daniela Rüegg",
    )
    facts = drafts.CounsellingFacts(
        period_end=date(2026, 12, 23),
        current_balance_chf=Decimal("3075.16"),
        upcoming_bills=[
            {"date": "2026-11-27", "payee": "Wohnbaugenossenschaft Talgut", "amount_chf": "1640.00"},
            {"date": "2026-11-30", "payee": "Zahnarztpraxis Neuwiesen", "amount_chf": "440.00"},
            {"date": "2026-12-07", "payee": "Ratenwerk Finanz AG", "amount_chf": "77.80"},
            {"date": "2026-12-07", "payee": "Lebara Schweiz", "amount_chf": "19.90"},
            {"date": "2026-12-10", "payee": "Stadt Winterthur, Betreuung Schule", "amount_chf": "348.00"},
            {"date": "2026-12-15", "payee": "Sunrise GmbH", "amount_chf": "39.90"},
            {"date": "2026-12-21", "payee": "Steueramt Winterthur", "amount_chf": "95.00"},
            {"date": "2026-12-23", "payee": "Assura-Basis SA", "amount_chf": "289.60"},
        ],
        upcoming_total_chf=Decimal("2950.20"),
        remaining_chf=Decimal("124.96"),
        emergency_fund_chf=Decimal("284.25"),
        child_support_history=None,
    )

    instalment_draft = await drafts.draft_instalment_request(bill, choice)
    counselling_draft = await drafts.draft_counselling_summary(
        facts, {"balance", "upcoming_bills", "remaining"}, language="de"
    )
    print(
        json.dumps(
            {
                "model": os.environ.get("LLM_NAME", drafts.DEFAULT_MODEL),
                "instalment_request": instalment_draft,
                "counselling_summary": counselling_draft,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
