"""Money calendar: a day-by-day balance projection for one account, with customer "what if" changes.

Python computes every amount with Decimal. Apertus may only propose structured changes, which
code validates exactly like changes made in the UI. Bank data comes only from the banking API
with the customer's bearer token. Nothing is paid, moved or changed at the bank.

Rules (each one has a test in tests/test_forecast.py):
- Opening balance = the account's current balance at today. Day 1 = today. The balance shown
  for a day is the balance at the end of that day.
- Order within a day: inflows first, then bills and hypothetical outflows, then the allowance.
- Known line: bills as scheduled, plus the daily allowance if enabled. Scenario line: the same
  plus the validated changes. Without changes both lines are identical.
- A day is tight when its end-of-day balance is below the threshold (default CHF 0).
- Emergency fund and Lina's savings are never included.
"""

import datetime as dt
import logging
import os
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

BANKING_API_URL = os.getenv("BANKING_API_URL", "http://localhost:8000/api").rstrip("/")
HERE = Path(__file__).resolve().parent
PAGE_SIZE = 1000
MAX_RECORDS = 20000
MAX_DAYS_AHEAD = 92
log = logging.getLogger("uvicorn.error")
router = APIRouter()

MAX_CHANGES = 20
MAX_FLOW_CHF = Decimal("100000")
MAX_ALLOWANCE_CHF = Decimal("500")
MAX_LABEL = 60
MOVE_HORIZON_DAYS = 60
MAX_SOURCE_PATH = 500
ALLOWANCE_TYPES = ("debit_card", "atm", "twint_p2p")
PROTECTED_NOTE = "Emergency fund and Lina's savings are not included."
INCOME_NOTE = "Salary, child support and other income are only included when you add them."
CHANGE_FIELDS = {
    "move_bill": {"source_id", "new_date"},
    "remove_bill": {"source_id"},
    "add_flow": {"date", "amount_chf", "direction", "label"},
    "set_allowance": {"allowance_chf_per_day"},
}
COMMON_FIELDS = {"kind", "id", "origin", "hypothetical"}
OPTIONAL_FIELDS = {"label"}


class Bill(BaseModel):
    """A known upcoming payment from the bank (GET /upcoming-payments)."""
    source_id: str
    payee: str
    description: str = ""
    due_date: dt.date
    amount_chf: Decimal
    type: str = ""
    provisional: bool = False
    source_path: str = ""


class Change(BaseModel):
    """One validated what-if change. Only the fields of its kind are set."""
    kind: str
    id: str
    origin: str = "customer_ui"
    source_id: str | None = None
    new_date: dt.date | None = None
    date: dt.date | None = None
    amount_chf: Decimal | None = None
    direction: str | None = None
    label: str | None = None
    allowance_chf_per_day: Decimal | None = None

    def public(self) -> dict:
        data = {"kind": self.kind, "id": self.id, "origin": self.origin}
        for key in sorted(CHANGE_FIELDS[self.kind]):
            value = getattr(self, key)
            if value is not None:
                data[key] = money(value) if isinstance(value, Decimal) else value.isoformat() if isinstance(value, dt.date) else value
        if self.kind == "add_flow":
            data["hypothetical"] = True
        return data


# --- Small helpers (copied from app.py to avoid importing it) ------------------------------

def money(value) -> str:
    return format(Decimal(str(value)).quantize(Decimal("0.01")), ".2f")


def booking_path(ids: list[str]) -> str:
    return "/movements?" + urlencode({"ids": ",".join(ids)})


def round_to_5_rappen(value: Decimal) -> Decimal:
    """Swiss cash rounding to the nearest CHF 0.05, halves rounded up."""
    return ((value / Decimal("0.05")).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * Decimal("0.05")).quantize(Decimal("0.01"))


def short_date(day: dt.date) -> str:
    return day.strftime("%d.%m")


def parse_amount(value, what: str = "amount") -> Decimal:
    """A finite CHF amount with at most two decimals, from a string or number (never a bool)."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Enter the {what} as a number, e.g. 1050 or 64.60.")
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation as error:
        raise ValueError(f"Enter the {what} as a number, e.g. 1050 or 64.60.") from error
    if not amount.is_finite():
        raise ValueError(f"Enter the {what} as a number, e.g. 1050 or 64.60.")
    if amount != amount.quantize(Decimal("0.01")):
        raise ValueError(f"The {what} can have at most two decimals.")
    return amount


def parse_date(value, what: str = "date") -> dt.date:
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as error:
        raise ValueError(f"Give the {what} as YYYY-MM-DD.") from error


# --- Validation -----------------------------------------------------------------------------

def validate_changes(raw_changes: list, bills: list[Bill], today: dt.date, end: dt.date) -> list[Change]:
    """Turn customer or Apertus input into validated changes, or raise ValueError with a readable message.

    - At most 20 changes; unknown kinds and unknown or unused fields are rejected.
    - move_bill: a listed bill, new date from today to end + 60 days.
    - remove_bill: a listed bill.
    - add_flow: 0 < amount <= CHF 100,000, date from today to end, direction in/out, label <= 60 chars.
    - set_allowance: CHF 0 to 500 per day.
    - A removed bill cannot be moved afterwards.
    """
    if not isinstance(raw_changes, list):
        raise ValueError("Changes must be a list.")
    if len(raw_changes) > MAX_CHANGES:
        raise ValueError(f"At most {MAX_CHANGES} what-if changes at a time. Remove one first.")
    known = {b.source_id: b for b in bills}
    removed: set[str] = set()
    changes = []
    for raw in raw_changes:
        if isinstance(raw, Change):
            raw = {**raw.public(), "id": raw.id, "origin": raw.origin}
        if not isinstance(raw, dict):
            raise ValueError("Each change must be an object.")
        kind = raw.get("kind")
        if kind not in CHANGE_FIELDS:
            raise ValueError("Unknown change. Use move_bill, remove_bill, add_flow or set_allowance.")
        allowed = CHANGE_FIELDS[kind] | COMMON_FIELDS
        all_fields = set().union(*CHANGE_FIELDS.values())
        for key, value in raw.items():
            if key in allowed:
                continue
            if key in all_fields:
                if value is None:
                    continue
                raise ValueError(f"The field {key} is not used when you {kind.replace('_', ' ')}.")
            raise ValueError(f"Unknown field: {key}.")
        origin = raw.get("origin") or "customer_ui"
        if origin not in ("customer_ui", "apertus"):
            raise ValueError("Unknown change origin.")
        missing = [k for k in CHANGE_FIELDS[kind] - OPTIONAL_FIELDS if raw.get(k) in (None, "")]
        if missing:
            raise ValueError(f"Missing {', '.join(sorted(missing))} for {kind.replace('_', ' ')}.")
        ident = str(raw.get("id") or uuid4().hex[:12])[:40]
        change = Change(kind=kind, id=ident, origin=origin)
        if kind in ("move_bill", "remove_bill"):
            source_id = str(raw["source_id"])
            if source_id not in known:
                raise ValueError("That payment is not one of the listed bills in this period.")
            if source_id in removed:
                raise ValueError(f"{known[source_id].payee} was already removed in this scenario.")
            change.source_id = source_id
            if kind == "remove_bill":
                removed.add(source_id)
            else:
                new_date = parse_date(raw["new_date"], "new date")
                latest = end + dt.timedelta(days=MOVE_HORIZON_DAYS)
                if not today <= new_date <= latest:
                    raise ValueError(f"Pick a new date between {short_date(today)} and {latest.strftime('%d.%m.%Y')}.")
                change.new_date = new_date
        elif kind == "add_flow":
            amount = parse_amount(raw["amount_chf"])
            if amount <= 0:
                raise ValueError("The amount must be greater than CHF 0.")
            if amount > MAX_FLOW_CHF:
                raise ValueError("The amount can be at most CHF 100,000.")
            day = parse_date(raw["date"])
            if not today <= day <= end:
                raise ValueError(f"Pick a date between {short_date(today)} and {short_date(end)}.")
            if raw["direction"] not in ("in", "out"):
                raise ValueError("Choose whether the money comes in or goes out (in or out).")
            label = str(raw.get("label") or "").strip()
            if len(label) > MAX_LABEL:
                raise ValueError(f"Keep the label to {MAX_LABEL} characters.")
            change.date, change.amount_chf, change.direction = day, amount, raw["direction"]
            change.label = label or ("Hypothetical inflow" if raw["direction"] == "in" else "Hypothetical outflow")
        else:  # set_allowance
            amount = parse_amount(raw["allowance_chf_per_day"], "daily allowance")
            if not Decimal(0) <= amount <= MAX_ALLOWANCE_CHF:
                raise ValueError("Set a daily allowance between CHF 0 and CHF 500.")
            change.allowance_chf_per_day = amount
        changes.append(change)
    return changes


# --- Allowance estimate ---------------------------------------------------------------------

def last_complete_months(today: dt.date, count: int = 3) -> tuple[dt.date, dt.date]:
    end = today.replace(day=1) - dt.timedelta(days=1)
    serial = today.year * 12 + today.month - 1 - count
    return dt.date(serial // 12, serial % 12 + 1, 1), end


def estimate_allowance(bookings: list[dict], today: dt.date, account_id: str) -> dict:
    """Everyday spending per day, estimated from the account's own history.

    Sum of the account's debits of type debit_card, atm and twint_p2p over the last 3 complete
    calendar months, divided by the number of days in those months, rounded to CHF 0.05.
    The basis (period, count, total, booking IDs and a source link) is returned with it.
    """
    start, end = last_complete_months(today)
    rows = [b for b in bookings if b["account_id"] == account_id and b["transaction_type"] in ALLOWANCE_TYPES
            and start.isoformat() <= b["booking_date"] <= end.isoformat() and Decimal(str(b["amount"])) < 0]
    if any(b.get("currency", "CHF") != "CHF" for b in rows):
        raise ValueError("Cannot estimate spending from bookings without CHF amounts.")
    rows.sort(key=lambda b: (b["booking_date"], b["booking_id"]))
    spent = sum((-Decimal(str(b["amount"])) for b in rows), Decimal(0))
    days = (end - start).days + 1
    ids = [b["booking_id"] for b in rows]
    path = booking_path(ids)
    if len(path) > MAX_SOURCE_PATH or not ids:
        path = "/movements?" + urlencode({"from": start.isoformat(), "to": end.isoformat(),
                                          "account": account_id, "direction": "debit"})
    return {"estimate_chf_per_day": money(round_to_5_rappen(spent / days)),
            "basis": {"from": start.isoformat(), "to": end.isoformat(), "days": days, "booking_count": len(rows),
                      "total_chf": money(spent), "types": list(ALLOWANCE_TYPES), "booking_ids": ids,
                      "source_path": path}}


# --- Projection -----------------------------------------------------------------------------

def compute_forecast(account_id: str, today: dt.date, end: dt.date, opening_balance, bills: list[Bill],
                     allowance: dict, allowance_enabled: bool, allowance_chf_per_day, threshold_chf,
                     changes: list) -> dict:
    """Project end-of-day balances from today to end for the known plan and the customer's scenario."""
    if end < today:
        raise ValueError("The end date must be today or later.")
    opening = parse_amount(opening_balance, "opening balance")
    threshold = parse_amount(threshold_chf if threshold_chf not in (None, "") else "0", "threshold")
    used = parse_amount(allowance_chf_per_day if allowance_chf_per_day not in (None, "")
                        else allowance.get("estimate_chf_per_day") or "0", "daily allowance")
    if not Decimal(0) <= used <= MAX_ALLOWANCE_CHF:
        raise ValueError("Set a daily allowance between CHF 0 and CHF 500.")
    in_window = [b for b in bills if today <= b.due_date <= end]
    if len({b.source_id for b in in_window}) != len(in_window):
        raise ValueError("Two bills share the same reference. Please retry.")
    validated = validate_changes(changes, in_window, today, end)

    known_allowance = used if allowance_enabled else Decimal(0)
    scenario_allowance = known_allowance
    scenario_dates = {b.source_id: b.due_date for b in in_window}
    flows: dict[dt.date, list[Change]] = {}
    notes = [PROTECTED_NOTE, INCOME_NOTE]
    for change in validated:
        if change.kind == "move_bill":
            scenario_dates[change.source_id] = change.new_date
        elif change.kind == "remove_bill":
            scenario_dates[change.source_id] = None
        elif change.kind == "add_flow":
            flows.setdefault(change.date, []).append(change)
        else:
            scenario_allowance = change.allowance_chf_per_day
    by_id = {b.source_id: b for b in in_window}
    for source_id, new_date in scenario_dates.items():
        if new_date and new_date > end:
            notes.append(f"{by_id[source_id].payee} moved after {short_date(end)} ({short_date(new_date)}): "
                         "not in this calendar.")

    days, known, scenario = [], opening, opening
    day = today
    while day <= end:
        events = []
        for change in (c for c in flows.get(day, []) if c.direction == "in"):
            scenario += change.amount_chf
            events.append({"kind": "inflow", "change_id": change.id, "label": change.label,
                           "amount_chf": money(change.amount_chf), "in_known": False, "in_scenario": True,
                           "hypothetical": True})
        for bill in sorted(in_window, key=lambda b: b.source_id):
            planned, moved_to = bill.due_date == day, scenario_dates[bill.source_id] == day
            if not (planned or moved_to):
                continue
            if planned:
                known -= bill.amount_chf
            if moved_to:
                scenario -= bill.amount_chf
            events.append({"kind": "bill", "source_id": bill.source_id, "payee": bill.payee,
                           "description": bill.description, "type": bill.type,
                           "amount_chf": money(-bill.amount_chf), "due_date": bill.due_date.isoformat(),
                           "provisional": bill.provisional, "source_path": bill.source_path,
                           "in_known": planned, "in_scenario": moved_to})
        for change in (c for c in flows.get(day, []) if c.direction == "out"):
            scenario -= change.amount_chf
            events.append({"kind": "outflow", "change_id": change.id, "label": change.label,
                           "amount_chf": money(-change.amount_chf), "in_known": False, "in_scenario": True,
                           "hypothetical": True})
        known -= known_allowance
        scenario -= scenario_allowance
        if known_allowance or scenario_allowance:
            events.append({"kind": "allowance", "label": "Everyday spending (estimate)",
                           "known_chf": money(-known_allowance), "scenario_chf": money(-scenario_allowance),
                           "in_known": bool(known_allowance), "in_scenario": bool(scenario_allowance)})
        days.append({"date": day.isoformat(), "known_balance_chf": money(known), "scenario_balance_chf": money(scenario),
                     "events": events, "below_threshold": known < threshold, "below_threshold_scenario": scenario < threshold})
        day += dt.timedelta(days=1)

    def first_tight(key: str):
        return next((d["date"] for d in days if d[key]), None)

    def lowest(key: str) -> dict:
        low = min(days, key=lambda d: Decimal(d[key]))  # min keeps the first of equal days
        return {"date": low["date"], "chf": low[key]}

    return {
        "account_id": account_id, "start": today.isoformat(), "end": end.isoformat(),
        "opening_balance_chf": money(opening), "threshold_chf": money(threshold),
        "allowance": {"estimate_chf_per_day": allowance.get("estimate_chf_per_day"), "used_chf_per_day": money(used),
                      "scenario_chf_per_day": money(scenario_allowance), "enabled": bool(allowance_enabled),
                      "basis": allowance.get("basis")},
        "bills": [{"source_id": b.source_id, "payee": b.payee, "description": b.description, "type": b.type,
                   "due_date": b.due_date.isoformat(), "amount_chf": money(b.amount_chf), "provisional": b.provisional,
                   "source_path": b.source_path,
                   "scenario_date": scenario_dates[b.source_id].isoformat() if scenario_dates[b.source_id] else None}
                  for b in sorted(in_window, key=lambda b: (b.due_date, b.source_id))],
        "days": days,
        "summary": {"known_end_chf": days[-1]["known_balance_chf"], "scenario_end_chf": days[-1]["scenario_balance_chf"],
                    "first_tight_day_known": first_tight("below_threshold"),
                    "first_tight_day_scenario": first_tight("below_threshold_scenario"),
                    "lowest_known": lowest("known_balance_chf"), "lowest_scenario": lowest("scenario_balance_chf")},
        "changes": [{**c.public(), **({"hypothetical": True} if c.kind == "add_flow" else {})} for c in validated],
        "notes": notes,
    }


# --- Bank data (only through the banking API, with the customer's token) --------------------

async def bank_get(token: str, path: str, params: dict | None = None) -> dict:
    """GET from the banking API as the logged-in customer (same behaviour as app.py)."""
    if not token:
        raise HTTPException(401, "Log in to the banking interface first.")
    async with httpx.AsyncClient(timeout=20) as http:
        r = await http.get(BANKING_API_URL + path, params=params, headers={"Authorization": f"Bearer {token}"})
    if r.status_code in (401, 403):
        raise HTTPException(401, "Banking session expired. Log in again.")
    r.raise_for_status()
    return r.json()


def is_youth_account(account: dict) -> bool:
    """Lina's youth savings account is never available money."""
    return account["account_id"] == "ACC-KID" or "jugend" in (account.get("name") or "").casefold()


def select_account(accounts: list[dict], account_id: str, allow_savings: bool) -> dict:
    """The account must belong to the logged-in customer; youth savings always and other savings
    unless explicitly requested are rejected."""
    account = next((a for a in accounts if a["account_id"] == account_id), None)
    if account is None:
        raise ValueError("That account is not one of your accounts.")
    if is_youth_account(account):
        raise ValueError("Lina's savings account is never used as available money.")
    if account.get("type") == "savings" and not allow_savings:
        raise ValueError("Savings accounts are not included in the calendar. Choose your private account.")
    return account


def bill_from_upcoming(row: dict) -> Bill:
    amount = row.get("amount_chf")
    if amount is None:
        if row.get("currency") != "CHF":
            raise ValueError("An upcoming payment is missing its CHF amount.")
        amount = row["amount"]
    source_path = "/standing-orders" if row["type"] in ("standing_order", "account_transfer") else "/payments?tab=pending"
    if row["type"] in ("loan_interest", "loan_amortisation"):
        source_path = "/loans"
    elif row["type"] == "card_statement":
        source_path = "/cards"
    return Bill(source_id=row["source_id"], payee=row.get("payee_name") or "", description=row.get("description") or "",
                due_date=dt.date.fromisoformat(row["due_date"]), amount_chf=Decimal(str(amount)), type=row["type"],
                provisional=bool(row.get("provisional")), source_path=source_path)


async def debit_bookings(token: str, account_id: str, start: dt.date, end: dt.date) -> list[dict]:
    """All debit bookings of one account in a period, reading every page (like get_transactions in app.py)."""
    params = {"from": start.isoformat(), "to": end.isoformat(), "account": account_id, "direction": "debit",
              "limit": PAGE_SIZE, "sort": "booking_date"}
    rows, offset = [], 0
    while True:
        page = await bank_get(token, "/bookings", {**params, "offset": offset})
        batch = page["items"]
        rows.extend(batch)
        offset += len(batch)
        if offset >= page["total"]:
            break
        if not batch or offset >= MAX_RECORDS:
            raise ValueError("Too many bookings to estimate everyday spending. No estimate was calculated.")
    if len({r["booking_id"] for r in rows}) != len(rows):
        raise ValueError("Repeated bookings while paging. Please retry.")
    return rows


class ForecastRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: dict
    account_id: str = Field(default="", max_length=40)
    end_date: str = Field(default="", max_length=10)
    allowance_enabled: bool = True
    allowance_chf_per_day: str | float | int | None = None
    threshold_chf: str | float | int | None = "0"
    allow_savings: bool = False
    changes: list = Field(default_factory=list, max_length=100)  # the readable limit of 20 is checked in code


async def build_forecast(request: ForecastRequest) -> dict:
    """Load the customer's data with their token and compute the calendar."""
    token = request.context.get("access_token", "")
    today = dt.date.fromisoformat((await bank_get(token, "/system/info"))["today"])
    if not request.end_date:
        raise ValueError("Pick an end date for the calendar, for example your next payday.")
    end = parse_date(request.end_date, "end date")
    if end < today:
        raise ValueError("The end date must be today or later.")
    if (end - today).days > MAX_DAYS_AHEAD:
        raise ValueError(f"The calendar can look at most {MAX_DAYS_AHEAD} days ahead.")
    if not request.account_id:
        raise ValueError("Choose an account, for example your private account.")
    account = select_account((await bank_get(token, "/accounts"))["items"], request.account_id, request.allow_savings)
    account_id = account["account_id"]
    upcoming = await bank_get(token, "/upcoming-payments", {"from": today.isoformat(), "to": end.isoformat(), "account": account_id})
    bills = [bill_from_upcoming(r) for r in upcoming["items"] if r.get("debit_account_id", account_id) == account_id]
    # A standing order repeats under the same source_id (rent every month): give repeats a dated id
    # so a what-if move always names exactly one payment.
    repeated = {b.source_id for b in bills if sum(o.source_id == b.source_id for o in bills) > 1}
    for bill in bills:
        if bill.source_id in repeated:
            bill.source_id = f"{bill.source_id}@{bill.due_date.isoformat()}"
    start, last = last_complete_months(today)
    allowance = estimate_allowance(await debit_bookings(token, account_id, start, last), today, account_id)
    result = compute_forecast(account_id=account_id, today=today, end=end,
                              opening_balance=account.get("current_balance_chf", account.get("current_balance")),
                              bills=bills, allowance=allowance, allowance_enabled=request.allowance_enabled,
                              allowance_chf_per_day=request.allowance_chf_per_day, threshold_chf=request.threshold_chf,
                              changes=request.changes)
    result["account_name"] = account.get("name") or account_id
    return result


def customer_error(error: Exception) -> HTTPException:
    """Readable 4xx/5xx errors that never echo the token or the request."""
    if isinstance(error, HTTPException):
        return error
    if isinstance(error, ValueError):
        return HTTPException(400, str(error))
    log.warning("forecast banking error: %s", type(error).__name__)
    return HTTPException(502, "Banking data is unavailable right now. Please retry.")


@router.post("/api/forecast")
async def forecast_endpoint(request: ForecastRequest) -> dict:
    try:
        return {**await build_forecast(request), "model": None}
    except (HTTPException, ValueError, httpx.HTTPError, KeyError) as error:
        raise customer_error(error) from error


@router.get("/forecast.js")
def forecast_js() -> FileResponse:
    return static_file("forecast.js", "text/javascript")


@router.get("/forecast-demo")
def forecast_demo() -> FileResponse:
    return static_file("forecast_demo.html", "text/html")


def static_file(name: str, media_type: str) -> FileResponse:
    path = HERE / name
    if not path.is_file():
        raise HTTPException(404, "Not available yet.")
    return FileResponse(path, media_type=media_type)
