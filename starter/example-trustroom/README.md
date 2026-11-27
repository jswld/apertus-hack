# TrustRoom banking tools

This extends the supplied example. Apertus selects read-only banking queries and explains
results; Python computes totals, monthly groups, upcoming-payment balances and widget content.
All tools are in `app.py`'s `LOCAL_TOOLS`. The backend forwards the logged-in customer's bearer
token to the fixed banking API. Neither names nor customer IDs select whose records are read.
The client-supplied name and clock are replaced with the authenticated API profile/reference date.
Account selectors resolve against that token’s accounts: exact ID/IBAN or an unambiguous account
type such as `current`. Unknown selectors and ambiguous savings selections are rejected.

## Run locally while developing

The Docker image does not contain worktree edits. Keep the banking API/frontend running,
stop only the example backend, and run the worktree's app on the host:

```bash
# From the main repository's starter directory:
docker compose stop example-trustroom

# From THIS worktree's starter/example-trustroom directory:
uv venv --python 3.12 .venv
uv pip install -p .venv -r requirements.txt
# Copy .env.example to ignored .env and set the key privately.
# Development configuration: LLM_NAME=apertus-v1-5-70b, LLM_TOOL_CALLS=true.
set -a
. ./.env
set +a
BANKING_API_URL=http://localhost:8000/api .venv/bin/uvicorn app:app --host 127.0.0.1 --port 3000 --reload
```

Keep `TRUSTROOM_URL=http://localhost:3000` on the banking frontend. Refresh
<http://localhost:8090> and open TrustRoom. The key is backend-only and must never be committed.
Model selection remains in `.env`; the non-thinking 8B model can be substituted later.
No MCP changes or tools are required for these banking queries.

## Request planning

For read requests, the configured Apertus model first resolves a small structured time constraint:
historical period, future period, newest records, or mixed/other. An unspecified personal event
date produces an Apertus-written clarification before analysis. Period plans select appropriate
read tools and their exact date bounds are enforced server-side. Mixed requests retain the full
read workflow. Widget consent detection is unchanged and separate from this step.
Upcoming results include a code-calculated `listed_bills_covered` flag; it concerns listed bills
only, never unmodelled living costs. This planning call is included in the displayed response time.

## Tools and outputs

- `get_accounts`: account purposes and current balances; current-account total is computed in code.
- `get_recent_transactions`: newest booked records without guessing a date window; includes
  internal transfers and same-day ties because booking timestamps are unavailable. This simple
  lookup supplies a code-generated factual summary as evidence. Apertus writes the final
  explanation and can continue querying if this lookup does not satisfy the request.
- `get_transactions`: inclusive period, account, text/merchant query, direction, booking IDs,
  monthly grouping, table/bar display. Reads every API page before calculating Decimal totals.
  Own-account transfers and securities purchases are excluded by default. Gross expenses and
  credits/refunds are separate. Cash withdrawals are outflows, not itemised purchases.
- `present_result`: Apertus explicitly selects all retrieved records or an identifiable subset.
  Python recomputes totals and chart data from that selection; it cannot add unverified booking IDs.
  Retrieval and selection never end the tool loop automatically: Apertus can inspect records,
  continue the analysis and then write its explanation. The Apertus plan marks whether an inferred
  category subset is needed. For broad analyses, an omitted `present_result` defaults to `selection=all`
  in code. Requests that skipped early period planning reuse the planner to decide whether a subset
  is needed. Unselected category candidates remain hidden and cannot be auto-saved.
- `get_upcoming_payments`: inclusive period and one selected account. Computes a dated balance
  after each bill and a remainder. Everyday spending and future income are explicitly excluded.
- `save_widget`: saves a code-built snapshot from a short-lived analysis reference owned by the
  same bearer token. The browser carries its reference across turns, so “Save this as a widget”
  can save the previous verified snapshot; Apertus may still re-query its period. References expire after 30 minutes
  and are cleared when the customer session changes. All dashboard reads/writes use that token too.
  No payment actions exist.

The interface renders deterministic result cards, source buttons and monthly bar charts;
financial arithmetic never depends on model-generated calculations. Financial amounts in the
reply are checked against tool results. If unsupported monetary figures appear, Apertus gets one
rewrite attempt without monetary amounts, preserving clarifying questions and limitations. This is
a fresh two-message request containing one instruction, the current question, a compact verified
summary and the rejected draft, with no tool-message history. The guard logs only the rejected
amount, never authentication context or draft text. Empty-result fallbacks do not refer to cards below. The
rewritten reply is checked again; an unsafe or failed rewrite retains the neutral fallback and
verified cards. Widget saves require an explicit customer request, and the server confirms that the
write succeeded before reporting a save. Exact model interpretation remains an evaluation concern.
For booked records, `/movements?ids=<booking_id>` is a supported frontend filter with expandable
booking details. Upcoming items have no booking ID yet, so link to the relevant source list and
show the payment/standing-order ID instead. The interface sends host navigation messages.
A widget request must call `save_widget`; returning a sentence alone does not fulfil it.

`elapsed_ms` records end-to-end backend response time, including tool/API/model round trips,
and is displayed in the UI and logged with model ID and tool names. It is not time to first token.

## Verification

Expected Daniela A1–A4 answers were recorded in the private Hack Plan before testing. Test
fixtures here use synthetic records; runtime queries never read the seed CSVs. Historical
“last N months” uses complete calendar months; next 30 dates includes today through today+29.
Event-based periods need a customer-confirmed or API-scheduled date. If a future event is not
scheduled, the app asks for its date rather than treating historical patterns as a confirmed date
or silently substituting 30 days.
October has no identifiable online-shop debits, but bookings do not record purchase channel.
Do not mistake a zero text match for proof that every purchase's channel is known.

```bash
uv pip install -p .venv pytest
.venv/bin/python -m pytest tests -q
```

All supporting components must remain compatible with the challenge's deployment/model rules.
No changes are merged to main by this task.

With the API and local chat running, run `python tests/evaluate_live.py` for the four persona requests.
It creates a synthetic demo widget for A4 and writes timings/results to `/private/tmp/banking-chat-evaluation.json`.
