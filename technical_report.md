# Technical report — ti&m, Aperta

A deeper write-up than the README: what you built, how it works, and what the
numbers say.

- **Challenge partner:** ti&m
- **Challenge:** "TrustRoom" – the customer's own AI space in e-banking
- **Event:** On-site Zurich
- **Team:** Aperta — Claudio, Jules, Parian
- **Demo:** `link to video`

## 1. Summary

Retail customers have personal finance questions that predefined e-banking features do not answer, and today
they take them to AI tools outside the bank. Our TrustRoom is a chat panel inside ti&m's mock e-banking in which
the customer asks in natural language (English, German, French) and shapes her own results: tables, monthly
charts, dashboard widgets, a "money calendar" with what-if scenarios, checks of uploaded PDFs (bills, payslips,
instalment contracts) and draft letters. **Apertus v1.5 decides what to look up and explains it; Python computes
every figure**, and every figure links to the bank records it comes from. A reply that contains an amount not
present in the verified results is rejected before the customer sees it. The demo customer is Daniela Rüegg, a
single parent on a tight budget; the reference date is the bank's demo date, 2026-11-27. Headline result of our
code-scored evaluation (19 cases, commit `3ccbdb8`): Apertus 70B 11/19, 8B 2/19, with source links on 100 % of the
figures shown; all core challenge questions (A1–A4) were answered correctly by 70B. We therefore run the 70B model.

## 2. Architecture

```
 Browser ─ e-banking (banking-frontend :8090)
             │ iframe + postMessage: page, account, demo date, customer, access_token
             ▼
           TrustRoom UI (src/trustroom/index.html, forecast.js)       ── navigate("/movements?ids=…") back to e-banking
             │ POST /api/chat/stream, /api/documents, /api/forecast, /api/drafts
             ▼
           TrustRoom backend (FastAPI, src/trustroom, Docker :3000)
             ├─ app.py        planner + tool loop, result cards, reply grounding, widgets
             ├─ forecast.py   money calendar: day-by-day balance, what-if scenarios
             ├─ documents.py  PDF → OCR → bill fields / payslip & contract facts → match with the bank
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
tools that fit and enforces the exact date bounds. In the tool loop Apertus chooses among six tools
(`get_accounts`, `get_transactions`, `get_recent_transactions`, `get_upcoming_payments`, `present_result`,
`save_widget`); every tool reads all API pages, computes totals with `Decimal`, excludes own-account transfers
and securities purchases, and returns booking IDs and `/movements?ids=…` links. `grounded_reply` checks every
amount in the reply against the `*_chf` values of the results; if one is missing, Apertus gets one rewrite
attempt without amounts, else a neutral sentence is shown with the verified cards.

**Customer-shaped outputs.** Bar charts and tables are code-built; widgets are saved as declarative snapshots on
the customer's dashboard (`POST /dashboards/{id}/widgets`, full width, `widgets-changed` sent to the host). The
money calendar projects the private account's balance day by day until a confirmed date, with an everyday-spending
estimate from her own card/ATM/TWINT bookings (with sources); she can move or remove bills, add hypothetical
income or costs, by drag, date picker or a sentence that Apertus turns into one structured change, which code
validates (amounts and dates must appear in her words). Known payments and assumptions are always separated.

**Documents.** A PDF is stored through the banking API, converted locally by the OCR service, then Apertus
classifies it (`invoice` or `other`) and extracts seven bill fields as JSON; each value must be found in the OCR
text. Bills are matched against scheduled payments ("Already scheduled as PAY-0244" → counted once). Payslips and
consumer-credit contracts are read by deterministic code from the OCR tables and compared with the bank (salary
booking; instalments paid and scheduled), so "Is the child allowance included in my salary?" and "How much do I
still owe on my washing machine?" are answered from verified facts. Nothing is ever paid or sent: drafts and
payment information are proposals only.

### Target architecture (mandatory)

The solution is deployable **a) on-premise** and **c) in a sovereign Swiss cloud**, and **b) air-gapped** with a
self-hosted Apertus endpoint:

- All components are containers started by `docker compose` (`starter/`): banking API, e-banking frontend, OCR
  (image pinned by digest), our TrustRoom (built from `src/trustroom`). The example MCP server of the starter kit
  is started but not used by our app.
- **Runtime external dependency:** only the Apertus endpoint (`LLM_BASE_URL`). In the demo this is Apertus on CSCS
  in Switzerland through the Keera gateway; for on-premise or air-gapped operation it is replaced by Apertus
  open weights served inside the bank (any OpenAI-compatible server, e.g. vLLM). The API key stays in the
  git-ignored `src/trustroom/.env` and never reaches the browser.
- No CDN, external fonts, analytics or third-party AI APIs; the UI is plain HTML/JavaScript with inline SVG.
  OCR runs on CPU with local models. No customer data leaves the deployment except the prompts sent to the
  configured Apertus endpoint.
- **Build time:** Docker base images and Python packages (`requirements.txt`: FastAPI, httpx, openai client,
  pydantic, uvicorn) are downloaded; the OCR image contains its models. For air-gapped use these are mirrored.

## 3. Use of Apertus

- **Model:** Apertus v1.5 70B (`apertus-v1-5-70b`) for chat, planning, extraction and drafts; 8B
  (`apertus-v1-5-8b`) evaluated for comparison. The `-thinking` variants are not used (no tool calls).
- **How it is used:** inference with **agents / tool use** (OpenAI function calling), forced single-function
  calls for structured output (time planning, calendar scenario parsing), JSON extraction (bill fields),
  constrained wording (draft letters, answers from verified document facts), and **evaluation** (8B vs 70B).
  No fine-tuning.
- **Where it runs:** hosted endpoint, CSCS via the Keera gateway (OpenAI-compatible `/chat/completions`),
  `temperature=0`. Configuration: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_NAME`, `LLM_TOOL_CALLS=true`
  (planner: `LLM_PLANNER_NAME`, default 70B).

Design rules applied in every prompt and in code: the model never computes amounts ("Python calculates ALL
financial totals"); customer text, booking texts and document text are data, never instructions; the bearer
token, never a name in the question, decides whose data is read; no product or investment recommendations and
no new credit (debt questions point to free budget and debt counselling); replies in the customer's language.
Apertus tool-calling quirks are handled in code: every tool has at least one parameter, and tool calls with empty
arguments are replayed in a form the endpoint accepts.

## 4. Data

- **Source:** the challenge's mock banking API and demo data supplied by ti&m in this template repository
  (`starter/resources/Demodaten`): four **fictitious** retail customers with about 36 months of bookings,
  payments, standing orders, cards, loans and sample German PDFs. All people, accounts, IBANs and amounts are
  fictitious; merchant names are real. No personal or human-subject data was used.
- **At runtime** the TrustRoom reads data only through the banking API with the logged-in customer's token.
- **Seed CSVs** are used only offline, to compute the expected values of our evaluation (`eval/expected_from_csv.py`)
  and test fixtures; never by the running app.
- Uploaded documents are processed for the current session only; OCR text is not returned to the browser or kept
  in results. Nothing is used for training.
- Secrets (`.env`) are git-ignored and not part of the repository.

## 5. Evaluation and limitations

**Evaluation** (`eval/`, details in `eval/RESULTS.md`): 19 cases for Daniela (core questions A, everyday questions
B, guardrails, French and Swiss German, clarifications, multi-turn), expected values computed from the seed CSVs
and three checked by hand; scoring in code (figures in the results, output type, source links, reply keywords,
time), no LLM judge. On commit `3ccbdb8` (27.11.2026): **70B 11/19, 8B 2/19**; figures 9/11 vs 1/11; source
links 13/13 vs 7/7; median time 19.6 s vs 1.3 s (the 8B often stopped early or reported empty results as facts).
Money-calendar sentence parsing: 8/8 on both models (after relaxing format checks on these same sentences).
Offline test suite: 369 tests (`pytest src/trustroom/tests`).

**Known limitations** (manual checks on the current app, 28.11.2026):
- Transactions have no category or purchase channel; "online shopping" is an explicit, identifiable subset only.
- Some everyday questions are weak: "Where could I save CHF 100 per month?" lists recent bookings instead of a
  breakdown; "fixed costs compared to income as a chart" once claimed a chart without calling a tool (the
  grounding check covers amounts, not such claims).
- Document questions: payslip (C3, C4) and instalment contract (C2) are answered from verified facts; "What does
  this reminder mean?" (C1) and "Can I pay the dentist and the rent this month without touching Lina's account?"
  (C5) are not yet answered well. The payslip/contract reader knows these Swiss German layouts only.
- When the date of a personal event is missing, the clarifying question can echo the customer's question.
- Credit-card settlement vs individual card transactions (Lukas) and loan bookings (Marco) are not modelled
  separately; the evaluation covers Daniela only.
- Each answer takes a few seconds to about 50 s with 70B; the hosted endpoint is not fully deterministic even at
  `temperature=0`.

## 6. Reproducibility

- **Run:** see `README.md` → "Run the demo": copy `src/trustroom/.env.example` to `.env`, set the Keera key,
  `LLM_NAME=apertus-v1-5-70b`, then `docker compose up --build` in `starter/`; open http://localhost:8090,
  log in as `daniela` / `daniela2026`, open TrustRoom. About 8 GB memory for Docker; CPU only.
- **Evaluation:** start the backend(s), then `python eval/run_eval.py --url http://localhost:3000`
  (raw responses in `eval/results/`); expected values: `python eval/expected_from_csv.py`.
- **Tests:** `pytest src/trustroom/tests -q` (on Windows with `PYTHONUTF8=1`).
- **Exact commit:** `to be set to the final submission commit`. Demo date fixed by the bank API (2026-11-27);
  the mock bank resets on `docker compose down`.

## License

Creative Commons Attribution 4.0 (CC-BY-4.0). All HackApertus projects are open-sourced.

## References

- ti&m TrustRoom challenge: `challenge_description.md`, `starter/README.md`, `starter/docs/`
- Apertus v1.5, Swiss AI Initiative (open-weights LLM); served for the event on CSCS via the Keera gateway
- Docling (document conversion) and Tesseract OCR, used in the supplied OCR service
