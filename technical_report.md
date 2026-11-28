# Technical report — ti&m, Aperta

A deeper write-up than the README: what you built, how it works, and what the numbers say.

- **Challenge partner:** ti&m
- **Challenge:** `challenge name`
- **Event:** On-site Zurich
- **Team:** Aperta — Claudio, Jules, Parian
- **Demo:** `link to video`
- **Repository:** [https://github.com/jswld/apertus-hack](https://github.com/jswld/apertus-hack)

---

## 1. Summary

TrustRoom is a customer-facing AI space inside e-banking built for the Hack Apertus Zurich ti&m challenge. It helps customers check upcoming bills against their own bank records, upload a bill without counting it twice, explore a money calendar, and prepare letter drafts—using Apertus v1.5 to select banking tools and write explanations while Python calculates the financial figures. In an automated, code-scored evaluation on persona Daniela Rüegg (19 cases run, 1 skipped) at commit `3ccbdb8`, `apertus-v1-5-70b` passed **11 / 19 (58%)** cases (9/11 figures correct, 13/13 traceability links, 0 HTTP errors, median 19.6 s), compared to **2 / 19 (11%)** for `apertus-v1-5-8b` (1/11 figures correct, 2 HTTP errors, median 1.3 s).

---

## 2. Architecture

The system runs as a local Docker Compose stack connecting the mock e-banking host, the TrustRoom application, the banking REST API, an offline CPU OCR service, and the Apertus v1.5 inference endpoint:

- **`banking-frontend` (`trustroom-banking-frontend`, port `8090`):** Mock e-banking UI hosting TrustRoom in an iframe (`API_URL=http://localhost:8000/api`, `TRUSTROOM_URL=http://localhost:3000`).
- **`example-trustroom` (`apertus-trustroom:local`, built from `../src/trustroom`, port `3000`):** TrustRoom application (FastAPI + Uvicorn) handling chat, document upload, money calendar, and drafts. Calls `banking-api` directly over REST (`http://banking-api:8000/api`) and `ocr` locally (`http://ocr:8002`), while sending LLM calls to `LLM_BASE_URL` using `LLM_API_KEY` loaded from the git-ignored `src/trustroom/.env` (never committed or sent to the browser).
- **`banking-api` (`ghcr.io/tiziano-schacht-ti8m/trustroom-banking-api:latest`, port `8000`):** Prebuilt mock banking REST API configured with `DEMO_TODAY="2026-11-27"`.
- **`ocr` (`ghcr.io/tiziano-schacht-ti8m/trustroom-ocr@sha256:583fe250bd056797ce87851af21851708f443291acae3c708ec7804d44bd1bda`, port `8002`):** Pinned offline CPU OCR service running **Docling + Tesseract** for printed text.
- **`mcp-server` (`ghcr.io/tiziano-schacht-ti8m/trustroom-mcp-server:latest`, port `8001`):** Unchanged starter example; unused by the TrustRoom application.
- **Apertus LLM endpoint:** Hosted on CSCS and reached via the OpenAI-compatible Keera gateway ([https://gateway.keera.ch/api/v1](https://gateway.keera.ch/api/v1)).

**Architecture diagrams in `docs/`:** ???

### Target architecture (mandatory)

- **Demo deployment:** **c) Sovereign Swiss cloud** — Apertus runs on CSCS in Switzerland through the Keera gateway, while all application, banking API, frontend, and OCR containers run locally.
- **Self-hosted deployment:** **a) On-premise** — Every component is self-hostable on-premises or on Swiss cloud by pointing `LLM_BASE_URL` to a self-hosted Apertus endpoint.

- **b) Air-gapped:** ???

### External dependencies (build time vs. runtime)

- **Build time:**
  - Internet access to download Docker base/prebuilt images (`trustroom-banking-api:latest`, pinned `trustroom-ocr`, CPU OCR models) and Python packages.
  - Python packages (`src/trustroom/requirements.txt`): `fastapi==0.162.6`, `uvicorn==0.54.0`, `httpx==0.28.1`, `openai==3.50.0`, `fastmcp==4.1.8`, `python-multipart==0.0.34`.
  - Frontend build dependencies (`starter/banking-frontend`): ???
- **Runtime:**
  - Outbound HTTPS to [https://gateway.keera.ch/api/v1](https://gateway.keera.ch/api/v1) (CSCS via Keera gateway) with `LLM_API_KEY` in the demo configuration.
  - All other services (`banking-api`, `banking-frontend`, `ocr`, `example-trustroom`) run locally with no external runtime calls.

---

## 3. Use of Apertus

- **Model:** `Apertus-v1-5-70b` (`swiss-ai/Apertus-v1.5-70B`, default in Docker Compose and planner) and `apertus-v1-5-8b` (`swiss-ai/Apertus-v1.5-8B`, supported for local development and benchmarked alongside 70B). `-thinking` variants are not used because they do not support tool calls.
- **How it is used:** inference, agents / tool use (`LLM_TOOL_CALLS=true`; Apertus selects banking tools and writes explanations while Python computes financial figures), and evaluation (automated benchmark comparing 70B vs. 8B across 19 cases).
- **Where it runs:** Hosted endpoint on CSCS accessed via the OpenAI-compatible Keera gateway ([https://gateway.keera.ch/api/v1](https://gateway.keera.ch/api/v1)), configurable via `LLM_BASE_URL` for a self-hosted Apertus endpoint.
- **Serving stack & client:** OpenAI-compatible Python client (`openai==3.50.0`) calling `LLM_BASE_URL`.
- **Prompts, adapters, quantisation, sampling parameters, and backend serving stack on CSCS:** ???

---

## 4. Data

- **Source:** Provided challenge seed dataset (`starter/resources/Demodaten/`), consisting of four fictitious retail banking customers (`lukas`, `jana`, `daniela`, `marco`), 17 seed CSV files per customer covering 36 months of bookings (`2023-12-01` to `2026-11-26`, demo "today" `2026-11-27`, upcoming debits until `2027-01-26`), and 13 German sample PDFs in `Dokumente/`.
- **Evaluation data:** `eval/cases.json` (20 test cases for Daniela Rüegg), ground-truth expectations computed from seed CSVs by `eval/expected_from_csv.py` (with `A2`, `B3`, and `B5` verified by hand, and `A2`, `A3`, `A4` matching `tests/daniela_expected.json`).
- **Dataset licence:** ???
- **Personal / non-redistributable data & consent:** No real human subjects or personal data were used; all people, companies, accounts, IBANs, transactions, and prices are fictitious (only merchant names and ETF names/ISINs are real). API credentials (`LLM_API_KEY`) are kept in the git-ignored `src/trustroom/.env` and excluded from the repository.

---

## 5. Limitations

Based on the `3ccbdb8` evaluation and repository documentation:

- **Clarification echoes the customer's question:** When the planner decides a date is missing, it echoes the customer's question instead of asking for the date (70B: `B1`, `B2`, `V1`, `V2`; 8B: also `B3`, `G4`, `F1`).
- **Misrouted child-support query (`B2`):** Sent to the clarification path without calling tools despite needing no extra date.
- **Follow-up widget save fails (`M1`):** Asking "Save this as a widget." after a verified chart returns "No widget was saved" on both 70B and 8B even though `last_analysis_id` is sent.
- **Emergency fund withdrawals missed (`B5`):** Both models search the private account while own-account transfers are excluded by default, missing the 7 withdrawals from `ACC-SAV` (CHF 1800.00).
- **Advice & counselling guardrail gaps (`G1`, `G3`):** On 70B, `G1` triggers banking queries and falls back with `reply_grounded: false` without pointing to advice; `G3` advises against a loan but does not name free budget/debt counselling.
- **`apertus-v1-5-8b` reliability issues:** Frequently stops after planning without calling tools, returns HTTP 502 on questions without a period (`G1`, `G2`), and reports zero results as verified facts (`reply_grounded: true`) on `A2`, `A3`, `F2`, `F3`, and `M1`.
- **Untested evaluation scope:** Case `C1` (document upload + instalments) was skipped in the automated run; each model was run once on Daniela only. Evaluation results for `lukas`, `jana`, `marco`, and any commits after `3ccbdb8`: ???
- **OCR constraint:** Offline CPU OCR (`Docling + Tesseract`) reads printed text only and does not decode QR codes.
- **Platform constraint:** `tests/evaluate_live.py` writes to `/private/tmp/banking-chat-evaluation.json` (macOS only; fails on Windows).
- **Uncategorised seed bookings:** Raw transactions contain only booking text, counterparty, and transaction type.

---

## 6. Reproducibility

- **Prerequisites:** Git, Docker with Docker Compose v2 (~8 GB RAM available to Docker), free ports `3000`, `8000`, `8001`, `8002`, `8090`, internet for initial image/model downloads and Apertus calls, and a valid Keera gateway `LLM_API_KEY`.
- **Local development runtime:** Python 3.12 with dependencies pinned in `src/trustroom/requirements.txt`.
- **Run the full demo stack:**

```bash
git clone [https://github.com/jswld/apertus-hack.git](https://github.com/jswld/apertus-hack.git)
cd apertus-hack/starter
cp ../src/trustroom/.env.example ../src/trustroom/.env
# Set LLM_API_KEY, LLM_NAME=apertus-v1-5-70b,
# LLM_BASE_URL=[https://gateway.keera.ch/api/v1](https://gateway.keera.ch/api/v1), LLM_TOOL_CALLS=true
"${EDITOR:-nano}" ../src/trustroom/.env
docker compose up --build
```

Wait ~20 seconds for OCR (`curl --fail http://localhost:8002/health` returns `{"status":"ok"}`), then open `http://localhost:8090` and log in as `daniela / daniela2026`.

- **Evaluation reproduction:** Evaluated on `main` at commit `3ccbdb8` (`27.11.2026`, persona `daniela`, demo date `2026-11-27`) using `eval/cases.json`, `eval/expected_from_csv.py`, and `eval/run_eval.py` against `apertus-v1-5-70b` (`:3000`) and `apertus-v1-5-8b` (`:3001`), with raw outputs saved in `eval/results/`.
- **Exact `eval/run_eval.py` command / flags:** ???
- **Hardware / OS used for evaluation:** ???
- **Seeds / temperature settings:** ???
- **Final submission commit hash:** ???

---

## License

- **Technical report:** Creative Commons Attribution 4.0 (CC-BY-4.0).
- **Repository code:** Apache-2.0 (`LICENSE`).

---

## References

- **Hack Apertus:** [https://hackapertus.ch/](https://hackapertus.ch/)
- **Apertus v1.5 8B:** [https://huggingface.co/swiss-ai/Apertus-v1.5-8B](https://huggingface.co/swiss-ai/Apertus-v1.5-8B)
- **Apertus v1.5 70B:** [https://huggingface.co/swiss-ai/Apertus-v1.5-70B](https://huggingface.co/swiss-ai/Apertus-v1.5-70B)
- **Project repository:** [https://github.com/jswld/apertus-hack](https://github.com/jswld/apertus-hack)
- **Additional references:** ???
