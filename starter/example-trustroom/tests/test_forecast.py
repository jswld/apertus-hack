"""Money calendar: calculation core, scenario changes and validation (offline, plain-data fixtures).

Demo figures (Daniela Rüegg, today 2026-11-27, ACC-PRIV) were checked independently against the
seed CSVs: balance 3075.16, 8 bills until 23.12 totalling 2950.20, remainder 124.96; card, ATM and
TWINT spending Aug to Oct 2026 = 5943.92 over 92 days = 64.60 per day.
"""

import importlib.util
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("forecast", Path(__file__).parents[1] / "forecast.py")
forecast = importlib.util.module_from_spec(spec)
spec.loader.exec_module(forecast)

TODAY = date(2026, 11, 27)
END = date(2026, 12, 23)
OPENING = "3075.16"
# Daniela's upcoming payments on ACC-PRIV from 27.11 to 23.12 (upcoming_payments.csv).
DEMO_BILLS = [
    ("SO-RENT", "Wohnbaugenossenschaft Talgut", "2026-11-27", "1640.00", "standing_order"),
    ("PAY-0244", "Zahnarztpraxis Neuwiesen", "2026-11-30", "440.00", "qr_bill"),
    ("PAY-0245", "Ratenwerk Finanz AG", "2026-12-07", "77.80", "direct_debit"),
    ("PAY-0247", "Lebara Schweiz", "2026-12-07", "19.90", "direct_debit"),
    ("PAY-0249", "Stadt Winterthur, Betreuung Schule", "2026-12-10", "348.00", "qr_bill"),
    ("PAY-0251", "Sunrise GmbH", "2026-12-15", "39.90", "ebill"),
    ("SO-STEUER", "Steueramt Winterthur", "2026-12-21", "95.00", "standing_order"),
    ("PAY-0253", "Assura-Basis SA", "2026-12-23", "289.60", "ebill"),
]


def bills():
    return [forecast.Bill(source_id=s, payee=p, due_date=date.fromisoformat(d), amount_chf=Decimal(a), type=t,
                          source_path="/standing-orders" if t == "standing_order" else "/payments?tab=pending")
            for s, p, d, a, t in DEMO_BILLS]


def run(changes=(), allowance_enabled=False, allowance="64.60", threshold="0", end=END):
    return forecast.compute_forecast(
        account_id="ACC-PRIV", today=TODAY, end=end, opening_balance=OPENING, bills=bills(),
        allowance={"estimate_chf_per_day": "64.60", "basis": {"from": "2026-08-01", "to": "2026-10-31"}},
        allowance_enabled=allowance_enabled, allowance_chf_per_day=allowance, threshold_chf=threshold,
        changes=list(changes))


def day(result, iso):
    return next(d for d in result["days"] if d["date"] == iso)


# --- Known line ---------------------------------------------------------------------------

def test_demo_without_allowance_matches_bank_remainder():
    result = run()
    assert result["opening_balance_chf"] == "3075.16"
    assert len(result["days"]) == 27  # 27.11 to 23.12 inclusive, day 1 = today
    assert result["summary"]["known_end_chf"] == "124.96"
    assert day(result, "2026-11-27")["known_balance_chf"] == "1435.16"  # after rent
    assert day(result, "2026-11-29")["known_balance_chf"] == "1435.16"  # no bill
    assert day(result, "2026-11-30")["known_balance_chf"] == "995.16"   # after the dentist
    assert day(result, "2026-12-07")["known_balance_chf"] == "897.46"   # two bills on one day
    assert day(result, "2026-12-10")["known_balance_chf"] == "549.46"
    assert result["summary"]["lowest_known"] == {"date": "2026-12-23", "chf": "124.96"}
    assert result["summary"]["first_tight_day_known"] is None


def test_without_changes_both_lines_are_identical():
    result = run(allowance_enabled=True)
    assert all(d["known_balance_chf"] == d["scenario_balance_chf"] for d in result["days"])
    assert result["summary"]["known_end_chf"] == result["summary"]["scenario_end_chf"]


def test_amounts_are_strings_with_two_decimals_and_dates_iso():
    result = run()
    assert result["start"] == "2026-11-27" and result["end"] == "2026-12-23"
    for d in result["days"]:
        for key in ("known_balance_chf", "scenario_balance_chf"):
            assert isinstance(d[key], str) and len(d[key].split(".")[1]) == 2


def test_bill_events_link_to_their_source():
    event = next(e for e in day(run(), "2026-11-30")["events"] if e["kind"] == "bill")
    assert event["source_id"] == "PAY-0244" and event["amount_chf"] == "-440.00"
    assert event["source_path"] == "/payments?tab=pending"
    assert event["in_known"] and event["in_scenario"]


# --- Allowance and tight days -------------------------------------------------------------

def test_allowance_first_tight_day_and_lowest_day():
    result = run(allowance_enabled=True)
    assert day(result, "2026-11-27")["known_balance_chf"] == "1370.56"  # 3075.16 - 1640 - 64.60
    assert result["summary"]["first_tight_day_known"] == "2026-12-10"
    assert result["summary"]["known_end_chf"] == "-1619.24"  # 124.96 - 27 * 64.60
    assert result["summary"]["lowest_known"] == {"date": "2026-12-23", "chf": "-1619.24"}
    assert day(result, "2026-12-09")["below_threshold"] is False
    assert day(result, "2026-12-10")["below_threshold"] is True
    assert result["allowance"]["used_chf_per_day"] == "64.60" and result["allowance"]["enabled"] is True


def test_threshold_is_respected():
    assert run(allowance_enabled=True, threshold="500")["summary"]["first_tight_day_known"] == "2026-12-04"


def test_allowance_disabled_ignores_the_amount():
    assert run(allowance_enabled=False, allowance="64.60")["summary"]["known_end_chf"] == "124.96"


def test_order_within_a_day_inflows_then_bills_then_allowance():
    result = forecast.compute_forecast(
        account_id="ACC-PRIV", today=TODAY, end=TODAY, opening_balance="100.00",
        bills=[forecast.Bill(source_id="B1", payee="Big bill", due_date=TODAY, amount_chf=Decimal("150"))],
        allowance={"estimate_chf_per_day": "10.00"}, allowance_enabled=True, allowance_chf_per_day="10.00",
        threshold_chf="0", changes=[{"kind": "add_flow", "date": "2026-11-27", "amount_chf": "100", "direction": "in"}])
    only = result["days"][0]
    assert only["scenario_balance_chf"] == "40.00"  # 100 + 100 - 150 - 10, end of day
    assert only["below_threshold_scenario"] is False
    kinds = [e["kind"] for e in only["events"]]
    assert kinds.index("inflow") < kinds.index("bill") < kinds.index("allowance")


# --- Scenario changes ---------------------------------------------------------------------

def test_move_dentist_to_23_12_keeps_end_and_raises_balance_in_between():
    result = run([{"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2026-12-23"}])
    assert result["summary"]["scenario_end_chf"] == result["summary"]["known_end_chf"] == "124.96"
    assert day(result, "2026-11-30")["known_balance_chf"] == "995.16"
    assert day(result, "2026-11-30")["scenario_balance_chf"] == "1435.16"
    assert day(result, "2026-12-22")["scenario_balance_chf"] == "854.56"  # dentist not paid yet
    moved = [e for e in day(result, "2026-12-23")["events"] if e.get("source_id") == "PAY-0244"]
    assert moved and moved[0]["in_scenario"] and not moved[0]["in_known"]
    original = [e for e in day(result, "2026-11-30")["events"] if e.get("source_id") == "PAY-0244"]
    assert original[0]["in_known"] and not original[0]["in_scenario"]
    assert result["changes"][0]["origin"] == "customer_ui" and result["changes"][0]["id"]


def test_add_child_support_inflow_on_5_12():
    result = run([{"kind": "add_flow", "date": "2026-12-05", "amount_chf": "1050", "direction": "in",
                   "label": "Child support"}])
    assert result["summary"]["known_end_chf"] == "124.96"
    assert result["summary"]["scenario_end_chf"] == "1174.96"
    assert day(result, "2026-12-04")["scenario_balance_chf"] == day(result, "2026-12-04")["known_balance_chf"]
    assert day(result, "2026-12-05")["scenario_balance_chf"] == "2045.16"
    assert all(d["known_balance_chf"] == day(run(), d["date"])["known_balance_chf"] for d in result["days"])
    assert result["changes"][0]["hypothetical"] is True


def test_hypothetical_outflow_lowers_scenario_only():
    result = run([{"kind": "add_flow", "date": "2026-12-01", "amount_chf": "200", "direction": "out", "label": "Shoes"}])
    assert result["summary"]["scenario_end_chf"] == "-75.04"
    assert result["summary"]["first_tight_day_scenario"] == "2026-12-23"
    assert result["summary"]["first_tight_day_known"] is None


def test_move_bill_after_end_drops_out_and_is_noted():
    result = run([{"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2027-01-10"}])
    assert result["summary"]["scenario_end_chf"] == "564.96"  # 124.96 + 440
    assert any("moved after 23.12" in n for n in result["notes"])


def test_remove_bill_and_set_allowance():
    result = run([{"kind": "remove_bill", "source_id": "PAY-0251"},
                  {"kind": "set_allowance", "allowance_chf_per_day": "10"}])
    assert result["summary"]["known_end_chf"] == "124.96"  # allowance off in the known line
    assert result["summary"]["scenario_end_chf"] == "-105.14"  # 124.96 + 39.90 - 27 * 10


def test_protected_accounts_note_is_always_present():
    assert "Emergency fund and Lina's savings are not included." in run()["notes"]


# --- Validation ---------------------------------------------------------------------------

@pytest.mark.parametrize("change, message", [
    ({"kind": "move_bill", "source_id": "PAY-9999", "new_date": "2026-12-01"}, "not one of the listed bills"),
    ({"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2026-11-26"}, "between"),
    ({"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2027-02-22"}, "between"),
    ({"kind": "add_flow", "date": "2026-12-05", "amount_chf": "-5", "direction": "in"}, "greater than"),
    ({"kind": "add_flow", "date": "2026-12-05", "amount_chf": "100000.01", "direction": "in"}, "100,000"),
    ({"kind": "add_flow", "date": "2026-12-05", "amount_chf": "10.001", "direction": "in"}, "two decimals"),
    ({"kind": "add_flow", "date": "2026-11-20", "amount_chf": "50", "direction": "in"}, "between"),
    ({"kind": "add_flow", "date": "2026-12-24", "amount_chf": "50", "direction": "in"}, "between"),
    ({"kind": "add_flow", "date": "2026-12-05", "amount_chf": "50", "direction": "sideways"}, "in or out"),
    ({"kind": "add_flow", "date": "2026-12-05", "amount_chf": "50", "direction": "in", "label": "x" * 61}, "60"),
    ({"kind": "set_allowance", "allowance_chf_per_day": "500.05"}, "500"),
    ({"kind": "set_allowance", "allowance_chf_per_day": "-1"}, "500"),
    ({"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2026-12-01", "amount_chf": "1"}, "not used"),
    ({"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2026-12-01", "secret": "x"}, "Unknown field"),
    ({"kind": "pay_now", "source_id": "PAY-0244"}, "Unknown change"),
    ({"kind": "add_flow", "date": "5.12.2026", "amount_chf": "50", "direction": "in"}, "date"),
    ({"kind": "add_flow", "date": "2026-12-05", "amount_chf": "abc", "direction": "in"}, "amount"),
])
def test_validation_rejects_with_readable_message(change, message):
    with pytest.raises(ValueError, match=message):
        run([change])


def test_validation_rejects_too_many_changes():
    changes = [{"kind": "add_flow", "date": "2026-12-05", "amount_chf": "1", "direction": "in"}] * 21
    with pytest.raises(ValueError, match="20"):
        run(changes)


def test_moving_a_removed_bill_is_rejected():
    with pytest.raises(ValueError, match="removed"):
        run([{"kind": "remove_bill", "source_id": "PAY-0244"},
             {"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2026-12-01"}])


# --- Allowance estimate -------------------------------------------------------------------

def booking(ident, amount, kind="debit_card", day="2026-10-01", account="ACC-PRIV"):
    return {"booking_id": ident, "amount": amount, "transaction_type": kind, "booking_date": day,
            "account_id": account, "currency": "CHF"}


def test_allowance_estimate_sum_days_rounding_and_basis():
    rows = [booking("B1", "-100.00", day="2026-08-03"), booking("B2", "-50.00", "atm", "2026-09-15"),
            booking("B3", "-20.35", "twint_p2p", "2026-10-31"),
            booking("X1", "-1640.00", "standing_order", "2026-10-28"),   # bill, not everyday spending
            booking("X2", "500.00", "twint_p2p", "2026-10-02"),          # money received
            booking("X3", "-80.00", day="2026-10-05", account="ACC-SAV"),  # other account
            booking("X4", "-70.00", day="2026-07-31"),                   # before the 3 months
            booking("X5", "-60.00", day="2026-11-02")]                   # current month
    estimate = forecast.estimate_allowance(rows, today=TODAY, account_id="ACC-PRIV")
    assert estimate["estimate_chf_per_day"] == "1.85"  # 170.35 / 92 = 1.8516 → nearest 0.05
    assert estimate["basis"]["from"] == "2026-08-01" and estimate["basis"]["to"] == "2026-10-31"
    assert estimate["basis"]["booking_count"] == 3 and estimate["basis"]["total_chf"] == "170.35"
    assert estimate["basis"]["days"] == 92
    assert estimate["basis"]["source_path"] == "/movements?ids=B1%2CB2%2CB3"
    assert estimate["basis"]["booking_ids"] == ["B1", "B2", "B3"]


def test_allowance_estimate_rounds_to_five_rappen_and_links_period_when_long():
    rows = [booking(f"BK-{i:05d}", "-64.60", day=f"2026-{8 + i % 3:02d}-{1 + i % 28:02d}") for i in range(92)]
    estimate = forecast.estimate_allowance(rows, today=TODAY, account_id="ACC-PRIV")
    assert estimate["estimate_chf_per_day"] == "64.60"
    assert estimate["basis"]["source_path"].startswith("/movements?from=2026-08-01&to=2026-10-31")


def test_rounding_helper():
    assert forecast.round_to_5_rappen(Decimal("64.6078")) == Decimal("64.60")
    assert forecast.round_to_5_rappen(Decimal("1.875")) == Decimal("1.90")
    assert forecast.round_to_5_rappen(Decimal("1.8249")) == Decimal("1.80")
