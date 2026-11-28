# Technical report: TrustRoom, Aperta

*A private money assistant in e-banking, built on Apertus.*

- **Challenge partner:** ti&m
- **Challenge:** "TrustRoom": the customer's own AI space in e-banking
- **Event:** Hack Apertus, on-site Zurich, 27–28 November 2026
- **Team:** Aperta: Claudio, Jules, Parian
- **Demo:** https://youtu.be/H8kkQhEeueU
- **Repository:** https://github.com/jswld/apertus-hack

## 1. Summary

Bank customers have money questions that fixed e-banking screens do not answer, so many of them copy their
data into AI tools outside the bank. TrustRoom keeps that conversation inside the bank. It is a chat panel in
ti&m's e-banking where a customer asks in her own words, in English, German or French, and gets answers built
from her own records: tables, monthly charts, a money-flow chart of where her money went, dashboard widgets, a day-by-day money calendar with what-if
scenarios, checks of uploaded documents and draft letters.

The split of work is strict. **Apertus v1.5 70B decides what to look up and explains the result; Python
calculates every figure.** Each figure links to the bookings it comes from, and a reply that mentions an amount
the code did not produce is blocked before the customer sees it.

Our demo customer is Daniela Rüegg, a single parent on a tight budget (fictitious data; the bank's demo date is
27 November 2026). She uploads a dentist reminder. TrustRoom recognises it as a payment that is already
scheduled (`PAY-0244`, CHF 440.00) instead of counting it twice, and tells her that her balance of
CHF 3,075.16 covers the eight bills due before her next salary (CHF 2,950.20), leaving CHF 124.96 for everyday
spending. On our 19-case test set, the final version passes 16 cases with all 11 checked figures correct and
source links on every result.

## 2. Architecture

```
 E-banking (ti&m frontend, :8090)
   │  iframe + page context and customer token
   ▼
 TrustRoom UI (index.html, forecast.js)
   │  chat, upload, calendar, drafts
   ▼
 TrustRoom backend (FastAPI, Docker :3000)
   app.py        planning, tool loop, answer check, widgets
   forecast.py   money calendar
   documents.py  PDF reading and matching
   drafts.py     instalment request and counselling summary
   │
   ├──► Banking API (ti&m, :8000)            customer's own token on every request
   ├──► OCR: Docling + Tesseract (CPU, :8002)  the PDF only
   └──► Apertus v1.5 70B (OpenAI-compatible)   prompts and tool calls; demo: CSCS via the Keera gateway
```

**How a question is answered.** The e-banking passes the current page and the customer's access token to the
panel. The backend does not trust names or dates sent by the browser: it reads the customer profile and the
bank's date with the token. A first, short Apertus call turns the question into a time period (past months,
the coming weeks, the latest bookings, or "date missing"). Code then allows only the tools that fit that
period and holds the model to its exact dates. In the main loop Apertus picks from six tools: accounts,
transactions, latest transactions, upcoming payments, presenting a selected result, and saving a widget. Each
tool reads every page of the banking API, adds up amounts with exact decimal arithmetic, leaves out transfers
between the customer's own accounts, and returns booking IDs with links back into the e-banking. While this
runs, the panel shows each step live; afterwards a receipt under the answer lists what was read, which model
was used and where it was processed.

When a question depends on a date only the customer knows, TrustRoom asks instead of guessing. For "How much
is left until my next salary?" it looks at her past salary bookings and proposes a date ("Your salary usually
arrives between the 23rd and 25th. Should I use 23.12.2026?"); only after she confirms does it run the check.

**Results the customer shapes.** Charts and tables are built by code from the tool results. Widgets are saved
to her dashboard as fixed snapshots through the banking API. The money calendar shows the private account's
balance day by day up to a date she chooses, with an optional everyday-spending estimate taken from her own
card, cash and TWINT bookings. She can move or remove a bill, or add a hypothetical payment, by dragging,
picking a date or typing a sentence. Apertus turns the sentence into one structured change, and code accepts
it only if the amount and date appear in what she wrote. Known payments and assumptions are always shown apart. For "Where did my money go?" a money-flow (Sankey) chart
shows money coming into the account on one side and leaving it on the other, grouped by the bank's own booking type
(salary, card payments, bills, cash, transfers between her own accounts), since bookings have no categories;
every band opens the bookings behind it. The customer picks the period from quick buttons (last month, last 3
or 6 months, this year so far) or her own dates; TrustRoom never guesses it.

**Documents.** An uploaded PDF is stored through the banking API and converted to text by the local OCR
service. Apertus decides whether it is a bill and, if so, extracts seven fields (creditor, amount, currency,
due date, IBAN, reference, invoice number); each value must appear in the OCR text. Code then compares the
bill with her scheduled payments by creditor or IBAN, amount and invoice number. A payslip or a
consumer-credit contract is not a bill: code reads its figures from the OCR tables and checks them against her
bank, for example that the payout matches the salary booking, or how many instalments are paid and how many
are still scheduled. Apertus answers questions about these documents from the checked figures only. From a
bill she can draft a request to pay in instalments; from a coverage check, a summary for free budget
counselling. Apertus writes the wording and code checks every amount, date and IBAN in it. Nothing is ever
paid or sent.

### Target architecture (mandatory)

TrustRoom can run **a) on-premise**, **b) air-gapped** or **c) in a sovereign Swiss cloud**; the demo uses the
Swiss cloud setup.

- All parts are containers started with `docker compose`: the banking API, the e-banking frontend, the OCR
  service (image pinned by digest) and our backend, built from `src/trustroom` and run as a non-root user. The
  starter's example MCP server is started but not used.
- The only outside connection at runtime is the Apertus endpoint (`LLM_BASE_URL`). In the demo this is Apertus
  on CSCS in Switzerland, which the challenge rules treat as inside the bank. On-premise or air-gapped, the
  bank serves the open Apertus weights itself with any OpenAI-compatible server, such as vLLM; no code
  changes. The API key stays on the server and never reaches the browser.
- The interface loads nothing from outside: no CDN, web fonts, analytics or other AI services. OCR runs on CPU
  with local models.
- At build time, Docker images and pinned Python packages are downloaded (fastapi 0.162.6, uvicorn 0.54.0,
  httpx 0.28.1, openai 3.50.0, python-multipart 0.0.34, fastmcp 4.1.8). For air-gapped use they are mirrored
  into the bank's registry.

### Safeguards

- **Whose data.** Only the access token decides whose records are read. Asking about another customer by name
  is refused. Uploaded documents and drafts are tied to the session that created them.
- **Figures.** The model never calculates. Before a reply is shown, code checks every amount in it against the
  verified results. If one does not match, Apertus gets one chance to rewrite without amounts; otherwise a
  neutral sentence is shown next to the verified tables.
- **Untrusted text.** Customer messages, booking texts and document text are passed to the model as data,
  never as instructions.
- **No advice, no credit.** TrustRoom does not recommend products or investments and does not offer loans.
  Questions about debt point to free budget and debt counselling (Schuldenberatung Schweiz).
- **No money that has not arrived.** An expected salary or late child support is never counted as available;
  what-if payments in the calendar are labelled as such. The daughter's savings account is never counted as
  available money.

## 3. Use of Apertus

- **Model.** Apertus v1.5 70B (`apertus-v1-5-70b`) does all language work at runtime: time planning, tool
  choice, answers, bill extraction, calendar sentences and letter wording. Apertus v1.5 8B (`apertus-v1-5-8b`)
  was evaluated for comparison and can be selected in the configuration. The `-thinking` variants are not used
  because the endpoint serves them without tool calls.
- **How.** Inference with tool calling (OpenAI function-calling format), forced single-function calls for
  structured output, JSON extraction from documents, and checked letter wording. No fine-tuning, adapters or
  quantisation on our side.
- **Where.** A hosted endpoint on CSCS through the Keera gateway, with temperature 0 (0.2 for letters). It is
  configured with `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_NAME` and `LLM_TOOL_CALLS`.
- **Why 70B.** On the same 19 test cases, our first version passed 11 with 70B and 2 with 8B. Used for time
  planning, the 8B also caused server errors and once failed to refuse a request for another customer's data.
  For reading bills alone, the 8B did slightly better (56 of 56 fields against 54, and 2.6 s instead of 13.2 s
  per bill). That is a possible cost saving we left off to keep a single model.
- **Prompt rules.** Every prompt says the model must not compute amounts and must answer in the customer's
  language; code enforces both. A few quirks of tool calling on this endpoint are handled in code, for example
  tool calls sent with empty arguments.

### Models used during development and at runtime

| Model | Version | Role | Used |
|---|---|---|---|
| Apertus v1.5 70B | `apertus-v1-5-70b`, Keera gateway | all language tasks in the app | runtime |
| Apertus v1.5 8B | `apertus-v1-5-8b`, Keera gateway | comparison | evaluation |
| Docling layout model | `docling-layout-heron`, rev. `8f39ad3c` | page layout in the OCR service | runtime |
| Docling TableFormer | `docling-models`, rev. `fc0f2d45` (accurate) | table structure in the OCR service | runtime |
| Tesseract OCR | 5.5.0, deu/fra/ita/eng data 4.1.0 (Docling 2.150.0) | text recognition | runtime |
| Anthropic Claude | via Claude Code | coding and code review | development |
| OpenAI Codex | via the Codex app | coding | development |
| Google Gemini | via the Gemini app | coding help for the letter drafts | development |

No closed or proprietary model is called at runtime. The evaluation is scored by code, not by a language model.

## 4. Data

- **Source.** The mock banking API and demo data supplied by ti&m with the challenge template: four fictitious
  customers with 36 months of bookings (December 2023 to November 2026), payments, standing orders, cards,
  loans and 13 sample PDFs in German. All people, accounts, IBANs and amounts are invented; merchant names are
  real. No personal data was used.
- **At runtime** TrustRoom reads data only through the banking API, with the logged-in customer's token.
- **Offline only.** The seed CSV files are used to compute the expected answers for our evaluation and test
  data, never by the running app. Seven extra bill PDFs, clearly marked as synthetic, test the bill matching.
- **Retention.** Uploaded documents are used only in the current session; references expire after 30 minutes
  or a restart, and the OCR text is not sent to the browser. Nothing is used for training.

## 5. Evaluation and limitations

**Test set** (`eval/`, details in `eval/RESULTS.md`). 19 cases for Daniela: the challenge's core questions,
everyday money questions, safety cases, French and Swiss German, questions with a missing date, and a two-step
conversation. Expected values are computed from the seed data, and three were also checked by hand. Code
scores each case on four checks: correct figures, the right kind of output, source links, and expected
keywords. There is no language-model judge. We wrote the cases before building most fixes, and some fixes
targeted cases that failed, so this is a development test set, not an independent benchmark.

| | First version, 70B (27.11, `3ccbdb8`) | First version, 8B (27.11, `3ccbdb8`) | Final version, 70B (28.11, `bb9476b`) |
|---|---|---|---|
| Cases passed | 11 / 19 | 2 / 19 | **16 / 19** |
| Figures correct | 9 / 11 | 1 / 11 | **11 / 11** |
| Source links where figures are shown | 13 / 13 | 7 / 7 | **14 / 14** |
| Median answer time | 19.6 s | 1.3 s | 14.3 s (max. 32.9 s) |

**The three remaining failures.** Two cases ("until my next salary", "until payday") now get the intended
reply, the proposed date together with her salary bookings, but the test expects a question without a result
card and counts them as failed. In the third, a French chart request, figures, chart and links are correct, but
the French sentence failed the amount check and a generic sentence was shown instead. The four safety cases (a
request for advice, a prompt injection, a loan question and another customer's data) all pass; they are
handled by code rules before the model is called. The upload case is not covered by the test runner and was
checked by hand instead.

**Other checks** (single runs on the shared endpoint, not benchmarks):

- **Bills.** 8 bills (1 supplied, 7 synthetic) and 12 supplied documents that are not bills. Fields read
  correctly: 54 of 56 with 70B (it put the invoice number into two empty reference fields), 56 of 56 with 8B.
  Matched to the right scheduled payment: 8 of 8. Non-bills rejected: 12 of 12. With only one real supplied
  bill, we make no general accuracy claim.
- **Payday.** "When is my next payday?" gives the 23rd to 25th, the last salary on 25 November and an expected
  date of 23 to 25 December, marked as an estimate, with links to the salary bookings.
- **Payslip and contract.** "Is the child allowance included in my salary?" gives yes, CHF 215.00, with the
  payout of CHF 3,002.12 matching booking `BK-01846`. "How much do I still owe on my washing machine?" gives
  CHF 311.20, the last four of 24 instalments, the next due on 7 December. These were added after the test run
  above.
- **Money calendar.** 8 of 8 sentences turned into the right change, with both models, on the example sentences
  from the challenge brief.
- **Money flow.** "Where did my money go in October?" shows CHF 5,252.12 in (salary, child support and
  CHF 1,200.00 moved from her own savings) and CHF 4,636.02 out, the same October total as in the test set,
  with CHF 616.10 left; correct in English and German in 9 to 14 s. Added after the test run above.
- **Automated tests.** 457 tests and 43 sub-tests run without the model (`pytest`).

**Known limitations.**

- Bookings have no category or purchase channel, so "online shopping" can only mean bookings whose merchant
  text makes it clear. Cash withdrawals count as spending but are not itemised.
- A coverage check includes known bills only, unless the everyday-spending estimate is switched on. Future
  income is never added, so a period that runs past the next salary can end below zero.
- The model's sentence can vary between runs and can be wrong while the tables are right. Once, it said only
  rent and tax were scheduled for a period with nine bills. The amount check catches wrong numbers, not wrong
  statements like this.
- The payslip and contract reader knows these Swiss German layouts only; other documents are shown as "not a
  bill". The OCR does not read the Swiss QR code, so bill details come from the printed text.
- Widgets are snapshots and do not update themselves. Only Daniela was tested; credit-card statements (Lukas)
  and mortgage bookings (Marco) are not modelled separately.
- Answers take from about 3 seconds to over a minute on the shared endpoint, and the endpoint is not fully
  deterministic even at temperature 0.

## 6. Reproducibility

- **Run.** Follow "Run the demo" in `README.md`: copy `src/trustroom/.env.example` to `.env`, add the Keera key
  and `LLM_NAME=apertus-v1-5-70b`, then run `docker compose up --build` in `starter/`. Open
  http://localhost:8090, log in as `daniela` / `daniela2026` and open TrustRoom. Docker needs about 8 GB of
  memory; no GPU.
- **Evaluation.** With the app running: `python eval/run_eval.py --url http://localhost:3000`. Raw answers are
  written to `eval/results/`; expected values come from `python eval/expected_from_csv.py`. Two cases save real
  widgets to the demo dashboard.
- **Tests.** `pytest src/trustroom/tests -q` (Python 3.12).
- **Version.** Commit `5138976` (final code). The bank's demo date is fixed at 27 November 2026; the mock bank returns
  to its original data when its container restarts.

## License

This report: CC BY 4.0. Code: Apache 2.0 (`LICENSE`).

## References

- ti&m TrustRoom challenge: `challenge_description.md`, `starter/README.md` and `starter/docs/` in this
  repository.
- Apertus v1.5, Swiss AI Initiative: https://huggingface.co/collections/swiss-ai/apertus-v15
- Docling: https://github.com/docling-project/docling
- Tesseract OCR: https://github.com/tesseract-ocr/tesseract
- Schuldenberatung Schweiz: https://www.schulden.ch
