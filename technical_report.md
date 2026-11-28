# Technical report — ti&m, Aperta

A deeper write-up than the README: what you built, how it works, and what the
numbers say.

- **Challenge partner:** ti&m
- **Challenge:** `challenge name`
- **Event:** On-site Zurich
- **Team:** Aperta — Claudio, Jules, Parian
- **Demo:** `link to video`
- **Repository:**[https://github.com/jswld/apertus-hack](https://github.com/jswld/apertus-hack)

## 1. Summary

TrustRoom is a customer-facing AI space inside e-banking built for the Hack Apertus Zurich ti&m challenge. It helps customers check upcoming bills against their own bank records, upload a bill without counting it twice, explore a money calendar, and prepare letter drafts—using Apertus v1.5 to select banking tools and write explanations while Python calculates the financial figures. In an automated, code-scored evaluation on persona Daniela Rüegg (19 cases run, 1 skipped) at commit 3ccbdb8, apertus-v1-5-70b passed 11 / 19 (58%) cases (9/11 figures correct, 13/13 traceability links, 0 HTTP errors, median 19.6 s), compared to 2 / 19 (11%) for apertus-v1-5-8b (1/11 figures correct, 2 HTTP errors, median 1.3 s).

## 2. Architecture

The system runs as a local Docker Compose stack connecting the mock e-banking host, the TrustRoom application, the banking REST API, an offline CPU OCR service, and the Apertus v1.5 inference endpoint:

banking-frontend (trustroom-banking-frontend, port 8090): Mock e-banking UI hosting TrustRoom in an iframe (API_URL=http://localhost:8000/api, TRUSTROOM_URL=http://localhost:3000).

example-trustroom (apertus-trustroom:local, built from ../src/trustroom, port 3000): TrustRoom application (FastAPI + Uvicorn) handling chat, document upload, money calendar, and drafts. Calls banking-api directly over REST (http://banking-api:8000/api) and ocr locally (http://ocr:8002), while sending LLM calls to LLM_BASE_URL using LLM_API_KEY loaded from the git-ignored src/trustroom/.env (never committed or sent to the browser).

banking-api (ghcr.io/tiziano-schacht-ti8m/trustroom-banking-api:latest, port 8000): Prebuilt mock banking REST API configured with DEMO_TODAY="2026-11-27".

ocr (ghcr.io/tiziano-schacht-ti8m/trustroom-ocr@sha256:583fe250bd056797ce87851af21851708f443291acae3c708ec7804d44bd1bda, port 8002): Pinned offline CPU OCR service running Docling + Tesseract for printed text.

mcp-server (ghcr.io/tiziano-schacht-ti8m/trustroom-mcp-server:latest, port 8001): Unchanged starter example; unused by the TrustRoom application.

Apertus LLM endpoint: Hosted on CSCS and reached via the OpenAI-compatible Keera gateway ([https://gateway.keera.ch/api/v1](https://gateway.keera.ch/api/v1)).
## 3. Use of Apertus

- **Model:** `e.g. swiss-ai/Apertus-v1.5-8B`
- **How it is used:** inference | fine-tuning | evaluation | red-teaming | agents / tool use
- **Where it runs:** `local weights, hosted endpoint, ...`

Prompts, adapters, quantisation, serving stack — whatever a reader needs to
rebuild your setup.

## 4. Data

What you used, where it came from, and its licence. Flag anything personal or
non-redistributable, and keep it out of the repository (see `.gitignore`).
If data comes from human subjects or contains personal information, describe
how consent was obtained.

## 5. Limitations

Where it breaks, what you did not test, and known failure modes.

## 6. Reproducibility

What a judge needs to get your numbers back: hardware, runtime, seeds, and the
exact commit.


## License

Creative Commons Attribution 4.0 (CC-BY-4.0). All HackApertus projects are open-sourced.

## References
