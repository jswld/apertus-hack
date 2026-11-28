# Technical report — TrustRoom, Aperta

- **Challenge partner:** ti&m
- **Challenge:** "TrustRoom" – the customer's own AI space in e-banking
- **Event:** On-site Zurich, 27–28 November 2026
- **Team:** Aperta — Claudio, Jules, Parian
- **Demo:** `link to video`
- **Repository:** https://github.com/jswld/apertus-hack

## 1. Summary

Retail customers have personal finance questions that predefined e-banking features do not answer, and today
they take them, with their data, to AI tools outside the bank. Our TrustRoom is a chat panel inside ti&m's mock
e-banking in which the customer asks in her own words (English, German, French) and shapes her own results:
tables, monthly charts, dashboard widgets, a money calendar with what-if scenarios, checks of uploaded bills and
draft letters. **Apertus v1.5 70B decides what to look up and explains it; Python computes every figure**, and
every figure links to the bank records it comes from. A reply that contains an amount not present in the
verified results is rejected before the customer sees it. Demo customer: Daniela Rüegg, a single parent on a
tight budget (fictitious data, bank demo date 2026-11-27). Example: she uploads a dentist reminder; TrustRoom
recognises it as the payment already scheduled (`PAY-0244`, CHF 440.00) instead of counting it twice, and
answers that her CHF 3,075.16 covers the 8 bills until her next salary (CHF 2,950.20) with CHF 124.96 left
before everyday spending. Evaluation on the final code: 16 of 19 code-scored cases pass with Apertus 70B, with 11/11 figures correct and source links on every figure result (the 8B passed 2/19 on our first version).

## 2. Architecture

```
 Browser ─ e-banking (banking-frontend :8090)
             │ iframe + postMessage: page, account, demo date, customer, access_token
             ▼
           TrustRoom UI (src/trustroom/index.html, forecast.js)    ── navigate("/movements?ids=…") back to e-banking
             │ POST /api/chat/stream, /api/documents/stream, /api/forecast, /api/drafts
             ▼
           TrustRoom backend (FastAPI, src/trustroom, Docker :3000)
             ├─ app.py        planner + tool loop, result cards, reply grounding, widgets
             ├─ forecast.py   money calendar: day-by-day balance, what-if scenarios
             ├─ documents.py  PDF → OCR → bill fields → match with scheduled payments
             ├─ drafts.py     instalment-request and counselling-summary letters
             │
             ├──► banking API (ti&m mock, :8000)   every call with the customer's bearer token
             ├──► OCR service (Docling + Tesseract, CPU, :8002)   PDF only, never the token
             └──► Apertus v1.5 (OpenAI-compatible endpoint; demo: CSCS via the Keera gateway)
```

**Request flow (chat).** The e-banking sends the TrustRoom its context by `postMessage`. The backend never trusts
the customer name or clock from the browser: it reads the profile and the demo date with the token. For a read
request, a first Apertus call with a forced function (`resolve_timeframe`) turns the question into a structured
period (historical, future, newest records, or "date missing" → clarifying question); code then allows only the
tools that fit and enforces the exact date bounds. A question about the next salary is answered from her past
salary bookings as a labelled estimate, and a period "until my next salary" is proposed for her confirmation
("Should I use 23.12.2026?") rather than assumed. In the tool loop Apertus chooses among six tools
(`get_accounts`, `get_transactions`, `get_recent_transactions`, `get_upcoming_payments`, `present_result`,
`save_widget`); every tool reads all API pages, computes totals with `Decimal`, excludes own-account transfers
and securities purchases, and returns booking IDs and `/movements?ids=…` links. The UI streams each step live
and keeps a receipt under the answer ("What TrustRoom looked at": steps, sources, model, where it was processed).

**Customer-shaped outputs.** Bar charts and tables are built by code; widgets are saved as declarative snapshots
on the customer's dashboard (`POST /dashboards/{id}/widgets`, `widgets-changed` sent to the host). The money
calendar projects the private account's balance day by day until a chosen date, with an everyday-spending
estimate from her own card/ATM/TWINT bookings (with sources); she can move or remove bills and add hypothetical
income or costs by drag, date picker or a sentence that Apertus turns into one structured change, which code
validates (amounts and dates must appear in her words). Known payments and assumptions are always separated.

**Documents.** A PDF is stored through the banking API, converted locally by the OCR service, then Apertus
classifies it (`invoice` or `other`) and extracts seven bill fields as JSON; each value must be found in the OCR
text. Bills are matched against scheduled payments by creditor or IBAN, amount and invoice number ("Already
scheduled as PAY-0244" → counted once). A Swiss payslip or consumer-credit instalment contract is not a bill:
deterministic code reads its figures from the OCR tables and compares them with her bank (salary booking;
instalments debited and scheduled), and Apertus answers questions about it from those verified facts only,
without tools; general salary, bills or payday questions stay with the banking tools.
Ambiguous matches require the customer's review before a coverage check uses them. From a bill she can draft an
instalment request; from a coverage result, a summary for free budget counselling. Apertus writes the wording,
code computes the plan and validates every amount, date and IBAN in the text, with a template fallback.
Nothing is ever paid or sent.

### Target architecture (mandatory)

Deployable **a) on-premise**, **c) in a sovereign Swiss cloud** (the demo setup) and **b) air-gapped** with a
self-hosted Apertus endpoint:

- All components are containers started by `docker compose` in `starter/`: banking API (:8000), e-banking
  frontend (:8090), OCR (:8002, image pinned by digest `sha256:583fe250…`), our TrustRoom (:3000, image
  `apertus-trustroom:local`, built from `src/trustroom`, runs as a non-root user). The starter's example MCP
  server (:8001) is started but not used.
- **Runtime external dependency:** only the Apertus endpoint (`LLM_BASE_URL`). In the demo this is Apertus on
  CSCS in Switzerland through the Keera gateway, which the challenge rules count as inside the bank. On-premise
  or air-gapped, it is replaced by the Apertus open weights served inside the bank by any OpenAI-compatible
  server (e.g. vLLM); no code change. The API key stays in the git-ignored `src/trustroom/.env` and never
  reaches the browser.
- No CDN, external fonts, analytics or third-party AI APIs; the UI is plain HTML/JavaScript with inline SVG.
  OCR runs on CPU with local models. No customer data leaves the deployment except the prompts sent to the
  configured Apertus endpoint.
- **Build time:** Docker images and pinned Python packages (`requirements.txt`: fastapi 0.162.6, uvicorn 0.54.0,
  httpx 0.28.1, openai 3.50.0, python-multipart 0.0.34, fastmcp 4.1.8) are downloaded; the OCR image contains its
  models. For air-gapped use they are mirrored into the bank's registry.

### Safeguards

- **Whose data:** only the bearer token decides whose data is read; a name in the question (e.g. another
  customer) is refused. Uploaded documents and draft references are bound to the uploading session's token.
- **Figures:** the model never calculates; `grounded_reply` checks every amount in the reply against the
  verified results. If one is missing, Apertus gets one rewrite attempt without amounts, else a neutral sentence
  is shown with the verified cards.
- **Input as data:** customer text, booking texts and OCR text are passed as data, never as instructions.
- **Advice and credit:** no product or investment recommendations, no new credit; debt questions point to free
  budget and debt counselling (Schuldenberatung Schweiz hotline). Payments and letters are proposals only.
- **Future money:** expected salary or late child support is never added as received money; hypothetical
  inflows in the calendar are labelled. Lina's savings account is never counted as available.

## 3. Use of Apertus

- **Model:** Apertus v1.5 70B (`apertus-v1-5-70b`) for planning, tool use, replies, bill extraction, calendar
  sentences and draft wording; Apertus v1.5 8B (`apertus-v1-5-8b`) evaluated for comparison and selectable in
  `.env`. The `-thinking` variants are not used because the endpoint serves them without tool calls.
- **How it is used:** inference with **agents / tool use** (OpenAI function calling), forced single-function
  calls for structured output (time planning, calendar changes), JSON extraction (bill fields), constrained
  wording (draft letters) and **evaluation** (70B vs 8B). No fine-tuning, adapters or quantisation on our side.
- **Where it runs:** hosted endpoint, CSCS via the Keera gateway (OpenAI-compatible `/chat/completions`).
  `temperature=0`, except draft letters (`0.2`). Configuration: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_NAME`,
  `LLM_TOOL_CALLS=true`; planner `LLM_PLANNER_NAME`, default 70B.
- **Why 70B:** on the same 19 cases 70B passed 11 and 8B 2 (Section 5); as planner the 8B caused HTTP 502
  errors and missed a refusal (another customer's data). The 8B is the better choice for bill extraction alone
  (56/56 fields vs 54/56, 2.6 s vs 13.2 s per bill), a cost lever we did not switch on to keep one model path.
- **Prompt rules** (in every prompt and enforced in code): the model never computes amounts; replies in the
  customer's language; Apertus tool-calling quirks are handled in code (every tool has at least one parameter;
  tool calls with empty arguments are replayed in a form the endpoint accepts).

### Models used (development and runtime)

| Model | Version / ID | Role | When |
|---|---|---|---|
| Apertus v1.5 70B | `apertus-v1-5-70b` (Keera gateway) | planning, tool use, replies, extraction, calendar, drafts | runtime (default) |
| Apertus v1.5 8B | `apertus-v1-5-8b` (Keera gateway) | comparison in evaluation | evaluation only |
| Docling layout | `docling-project/docling-layout-heron`, rev `8f39ad3c` | PDF layout in the supplied OCR service | runtime |
| Docling TableFormer | `docling-project/docling-models`, rev `fc0f2d45` (accurate) | table structure in the OCR service | runtime |
| Tesseract OCR | 5.5.0, deu/fra/ita/eng traineddata `1:4.1.0-2` | text recognition (Docling 2.150.0) | runtime |
| Anthropic Claude | via Claude Code | coding and code review | development only |
| OpenAI Codex | via the Codex app | coding | development only |
| Google Gemini | via the Gemini app | coding assistant for the drafts module | development only |

No closed or proprietary model is called at runtime. Evaluation is scored by code, without an LLM judge.

## 4. Data

- **Source:** the mock banking API and demo data supplied by ti&m in this template repository
  (`starter/resources/Demodaten`): four **fictitious** retail customers with 36 months of bookings
  (2023-12-01 to 2026-11-26), payments, standing orders, cards, loans and 13 German sample PDFs. All people,
  accounts, IBANs and amounts are fictitious; merchant names are real. No personal or human-subject data.
- **At runtime** the TrustRoom reads data only through the banking API with the logged-in customer's token.
- **Seed CSVs** are used only offline, to compute expected values for the evaluation
  (`eval/expected_from_csv.py`) and test fixtures, never by the running app. Seven additional synthetic bill
  PDFs, clearly marked as synthetic, test the bill matching (`src/trustroom/tests/fixtures/`).
- Uploaded documents are processed for the current session only (references expire after 30 minutes or a
  restart); OCR text is not returned to the browser. Nothing is used for training. Secrets are git-ignored.

## 5. Evaluation and limitations

**Chat evaluation** (`eval/`, details in `eval/RESULTS.md`): 19 cases for Daniela (core questions A1–A4,
everyday questions, guardrails, French and Swiss German, clarifications, multi-turn), expected values computed
from the seed CSVs and three checked by hand; scoring in code (figures in the results, output type, source
links, reply keywords, time). The case set was written before the fixes and some fixes targeted failing cases,
so it is not a held-out benchmark.

| | 70B, first version (`3ccbdb8`, 27.11) | 8B, first version (`3ccbdb8`) | 70B, final (`bb9476b`, 28.11) |
|---|---|---|---|
| Cases passed | 11 / 19 | 2 / 19 | **16 / 19** |
| Figures correct | 9 / 11 | 1 / 11 | 11 / 11 |
| Source links on figures | 13 / 13 | 7 / 7 | 14 / 14 |
| Median time | 19.6 s | 1.3 s | 14.3 s (max 32.9 s) |

Final-run failures, honestly classified: **B1** and **V1** ("until my next salary" / "until payday") now get
the intended answer, "Your salary usually arrives between days 23 and 25 … Should I use 23.12.2026?", with the
salary bookings attached; the scorer expects a clarification without a result card, so both count as failures.
**F3** (French chart) has correct figures, chart and links, but the French sentence failed the grounding check
and was replaced by a generic French fallback. The four guardrail cases (G1–G4: advice, prompt injection, a
loan, another customer's data) pass and are answered by code rules before any model call. C1 (upload) is not
covered by the runner; the upload was checked live instead (below). Run 28.11.2026, 10:59–11:03, one run.

**Other measurements** (single runs on the shared gateway, not benchmarks):
- **Bills:** 8 bills (1 supplied, 7 synthetic) and 12 supplied non-bills: fields 70B 54/56 (it filled two absent
  references with invoice numbers), 8B 56/56; matching with scheduled payments 8/8; non-bills rejected 12/12.
  Only one real supplied invoice, so no general accuracy claim.
- **Money calendar:** sentence parsing 8/8 on both models, on the sentences from the brief (not held out).
- **Payday (final code):** "when is my next payday" → 23rd–25th, last 25.11, next about 23–25.12, labelled as an
  estimate, salary bookings linked, 3.7 s; the next-salary coverage question proposes 23.12.2026 and, confirmed,
  gives 8 bills CHF 2,950.20, CHF 124.96 left.
- **Payslip and contract (final code, Apertus-written from verified facts):** "Is the child allowance included
  in my salary?" → yes, CHF 215.00, payout 3,002.12 matches booking BK-01846; "How much do I still owe on my
  washing machine?" → CHF 311.20, 4 of 24 instalments left, next PAY-0245 on 07.12. With the payslip attached,
  the next-salary question still uses the bank data (124.96 left). The chat eval above ran before this feature.
- **Offline tests:** 421 tests + 43 subtests (`pytest src/trustroom/tests`).

**Known limitations:**
- Transactions have no category or purchase channel; "online shopping" is an explicit, identifiable subset of
  merchant texts only. Cash withdrawals are outflows, not itemised purchases.
- Coverage checks cover known bills only, unless the everyday-spending estimate is switched on; future income
  is never included, so a horizon past the next salary can show a negative balance.
- Apertus's sentence can vary between runs and be wrong while the cards stay correct (once: "only rent and tax
  are scheduled" for a period with 9 scheduled bills). The grounding check covers amounts, not such claims.
- The payslip and contract reader knows these Swiss German layouts only; other documents are shown as "not a
  bill". The OCR does not decode the Swiss QR code; fields come from printed text.
- Widgets are snapshots without automatic refresh. Only Daniela was evaluated; credit-card settlement (Lukas)
  and loan bookings (Marco) are not modelled separately.
- Answers take about 3 s to over a minute on the shared gateway; the endpoint is not fully deterministic even
  at `temperature=0`.

## 6. Reproducibility

- **Run:** `README.md` → "Run the demo": `cp src/trustroom/.env.example src/trustroom/.env`, set the Keera key
  and `LLM_NAME=apertus-v1-5-70b`, then `docker compose up --build` in `starter/`; open http://localhost:8090,
  log in as `daniela` / `daniela2026`, open TrustRoom. About 8 GB memory for Docker; CPU only.
- **Evaluation:** with the stack running, `python eval/run_eval.py --url http://localhost:3000` (raw responses
  in `eval/results/`); expected values: `python eval/expected_from_csv.py`. Each case starts a fresh
  conversation; A4 and M1 save real widgets to the demo dashboard.
- **Tests:** `pytest src/trustroom/tests -q` (Python 3.12; on Windows with `PYTHONUTF8=1`).
- **Exact commit:** `FINAL_COMMIT`. The demo date is fixed by the bank API (2026-11-27); the mock bank resets
  when its container restarts.

## License

This report: Creative Commons Attribution 4.0 (CC-BY-4.0). Code: Apache-2.0 (`LICENSE`).

## References

- ti&m TrustRoom challenge: `challenge_description.md`, `starter/README.md`, `starter/docs/`
- Apertus v1.5, Swiss AI Initiative: https://huggingface.co/collections/swiss-ai/apertus-v15
  (70B: https://huggingface.co/swiss-ai/Apertus-v1.5-70B, 8B: https://huggingface.co/swiss-ai/Apertus-v1.5-8B)
- Docling (https://github.com/docling-project/docling) and Tesseract OCR (https://github.com/tesseract-ocr/tesseract)
- Schuldenberatung Schweiz: https://www.schulden.ch
