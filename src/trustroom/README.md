# TrustRoom banking tools

This extends the supplied example. Apertus selects read-only banking queries and explains
results; Python computes totals, monthly groups, upcoming-payment balances and widget content.
All tools are in `app.py`'s `LOCAL_TOOLS`. The backend forwards the logged-in customer's bearer
token to the fixed banking API. Neither names nor customer IDs select whose records are read.
The client-supplied name and clock are replaced with the authenticated API profile/reference date.
Account selectors resolve against that token’s accounts: exact ID/IBAN or an unambiguous account
type such as `current`. Unknown selectors and ambiguous savings selections are rejected.

## Run the demo

Prerequisites: Git, Docker with Docker Compose v2 and a running Docker daemon, about 8 GB of
memory available to Docker, internet for the initial image downloads/build and Apertus calls,
and a valid Keera gateway API key. Keep ports 3000, 8000, 8001, 8002 and 8090 free.
The first start downloads several GB, including the CPU OCR models.

```bash
git clone https://github.com/jswld/apertus-hack.git
cd apertus-hack/starter
cp ../src/trustroom/.env.example ../src/trustroom/.env
# In the editor: set LLM_API_KEY to your key, LLM_NAME=apertus-v1-5-70b,
# LLM_BASE_URL=https://gateway.keera.ch/api/v1 and LLM_TOOL_CALLS=true.
"${EDITOR:-nano}" ../src/trustroom/.env
docker compose up --build
```

The key stays in the git-ignored `src/trustroom/.env` and is never committed or
sent to the browser. Supported tool-capable model IDs are `apertus-v1-5-70b` and
`apertus-v1-5-8b`. Never use `-thinking` models: they do not support the required tool calls.
Compose sets `LLM_NAME=apertus-v1-5-70b` explicitly, overriding the template's 8B value;
the planner also defaults to 70B. Local development can select 8B in `.env`.

Wait for OCR to finish loading (about 20 seconds after startup). In another terminal,
`curl --fail http://localhost:8002/health` should return `{"status":"ok"}`.
Open [the banking UI](http://localhost:8090), log in with **daniela / daniela2026**, and open
**TrustRoom**. If it shows **"Example TrustRoom"**, force-reload
[http://localhost:3000](http://localhost:3000) once to clear the old browser cache, then reopen it.

Try **"Will my private account cover my bills until 23 December?"** The seeded data leaves
**CHF 124.96** after listed bills, before everyday spending. Attach
`starter/resources/Demodaten/Dokumente/P3_Daniela_Ruegg/Mahnung_Zahnarzt_Lina_Daniela_Rueegg.pdf`
from this repository: the upload should show **"Already scheduled, no need to pay again"** and
name the scheduled payment `PAY-0244`. The reminder is already in the bills, so it must not be
counted twice. Then click **"Money in & out"** and choose **"Last month"**: a money-flow chart for
October shows **CHF 5,252.12** in (including CHF 1,200.00 from savings), **CHF 4,636.02** out and
**CHF 616.10** kept, with every band linked to its bookings.

`docker compose up --build` builds our code as `apertus-trustroom:local` and starts it on
[port 3000](http://localhost:3000), with the supplied banking API, frontend and pinned OCR image.
No profile is needed. `mcp-server` is the unchanged starter example and is unused by our app,
which calls the banking REST API directly. `docker compose ps` lists running services;
`docker compose down` stops them and discards the mock bank's in-memory changes.

For this demo, Apertus runs on CSCS through the Keera gateway. Every component is self-hostable
on-premises or on Swiss cloud; use a self-hosted Apertus endpoint through `LLM_BASE_URL` for that
deployment. OCR uses **Docling + Tesseract**, runs on CPU and reads printed text offline.
It does **not decode QR codes**. Only open-weights models run in the solution.

## Develop locally

After the demo setup, from `starter/`, stop the container backend and run Python 3.12 locally:

```bash
docker compose stop example-trustroom
docker compose up -d banking-api banking-frontend ocr
cd ../src/trustroom
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
set -a
. ./.env
set +a
BANKING_API_URL=http://localhost:8000/api OCR_URL=http://localhost:8002 \
  .venv/bin/uvicorn app:app --host 127.0.0.1 --port 3000 --reload
```

Keep `LLM_TOOL_CALLS=true` and use a non-thinking Apertus model. Reload the banking UI to use
the host backend. Stop uvicorn before returning to `docker compose up --build` in `starter/`.
The sections below describe the banking tools and verification.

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

Test fixtures here use synthetic records; runtime queries never read the seed CSVs. Historical
“last N months” uses complete calendar months; next 30 dates includes today through today+29.
Event-based periods need a customer-confirmed or API-scheduled date. If a future event is not
scheduled, the app asks for its date rather than treating historical patterns as a confirmed date
or silently substituting 30 days.
October has no identifiable online-shop debits, but bookings do not record purchase channel.
Do not mistake a zero text match for proof that every purchase's channel is known.

```bash
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest tests -q
```

All supporting components must remain compatible with the challenge's deployment/model rules.

With the API and local chat running, run `.venv/bin/python tests/evaluate_live.py` for the four persona requests.
It creates a synthetic demo widget for A4 and writes timings/results to a temporary JSON file.
