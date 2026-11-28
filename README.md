# TrustRoom | Hack Apertus Zurich, ti&m

TrustRoom helps customers check upcoming bills against their own bank records, upload a bill
without counting it twice, explore a money calendar and prepare letter drafts. Apertus v1.5
selects banking tools and writes explanations; Python calculates the financial figures.
Built from the official [Hack Apertus](https://hackapertus.ch/) ti&m template.

Submissions must use the v1.5 Apertus model family.
The submission must comply with the [HackApertus T&C](https://hackapertus.ch/terms-and-conditions) and the [model and challenge requirements](https://hackapertus.notion.site/zurich-challenges-model-requirements)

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
See [the application README](src/trustroom/README.md) for tools and verification.

## 🎯 The Challenge

"TrustRoom” – the customer’s own AI space in e-banking

## 🔧 Resources & Tools

Check our resources & tools page for detailed information:
[Resources & Tools](https://hackapertus.notion.site/zurich-resources-tools)

| Models           | URL                                      |
|------------------|------------------------------------------|
| Apertus v1.5 8B  | [huggingface.co/swiss-ai/Apertus-v1.5-8B](https://huggingface.co/swiss-ai/Apertus-v1.5-8B)  |
| Apertus v1.5 70B | [huggingface.co/swiss-ai/Apertus-v1.5-70B](https://huggingface.co/swiss-ai/Apertus-v1.5-70B) |

## The structure

Keep the files and directories as shown below; don't rename or move the required template files.

| Path | What it is |
| --- | --- |
| `README.md` | The challenge description and submission requirements |
| `technical_report.md` | The deeper write-up: architecture, evaluation, limitations |
| `challenge_description.md` | Complete Challenge description incl. deliverables 
| `LICENSE` | Apache-2.0 |
| `src/` | Your code |
| `src/trustroom/` | Current application: chat, upload, calendar and drafts |
| `starter/docker-compose.yml` | Runnable demo stack |

## Environment

- Include instructions for running the project in your technical report.
- Use the following environment variables:
```
LLM_NAME: name and version of the model
LLM_BASE_URL: endpoint base URL
LLM_API_KEY: your API key
```

## 📦 Submission Requirements & Deliverables

The submission must:
1. follow the template repo and include all prerequisite files and definitions
2. run end-to-end when judges try to run it

### Git repo (URL)
- Create your repo from this template (**Use this template**).
- Keep the layout as it is: don't rename or move its files.
- Set the repo to PUBLIC (Settings --> Collaborators --> Manage Visibility)
- Submit the URL of YOUR Git repo.

### Technical Report (pdf)
- Update [technical_report.md](technical_report.md) in this repository with all the details for your submission.
- Upload a pdf of your technical report to the root of the repo, named as `TeamName_Report.pdf`.
- Format: pdf, max. 6 pages w/o references
- Submit the pdf of the technical report.

### Demo video (URL)
- Max. 2 min demo video of your prototype
- Add the link to the **Demo** field at the top of [technical_report.md](technical_report.md)
- Submit the URL of the video.

### Pitch deck (pdf)
- Max. 10 slides

## License

All Hack Apertus projects are open-sourced. Please check our Terms & Conditions for specific licensing details (6. What you build is open source): https://hackapertus.ch/terms-and-conditions

## Support

### FAQ
💡 https://hackapertus.ch/faq

### Contact

💬 In case you have questions, join the conversation on Discord. Alternatively, send an email to “hello@hackapertus.ch”.
