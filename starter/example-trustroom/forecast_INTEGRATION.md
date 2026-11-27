# Money calendar: integration notes

The calendar is self-contained in `forecast.py` (calculation, validation, Apertus parsing, FastAPI router) and
`forecast.js` (UI component). No existing file was changed. These are the steps to wire it into the TrustRoom,
for whoever integrates it after the other work in `app.py` and `index.html` is merged.

## 1. `app.py`: one line (plus the import)

```python
import forecast
app.include_router(forecast.router)   # after app = FastAPI(...)
```

This adds `POST /api/forecast`, `POST /api/forecast/interpret`, `GET /forecast.js` and `GET /forecast-demo`.
`forecast.py` reads the same environment variables as `app.py` (`BANKING_API_URL`, `LLM_BASE_URL`, `LLM_API_KEY`,
`LLM_NAME`) and needs no new dependency. It never imports `app.py`.

`/forecast-demo` is a development page that logs in as Daniela by itself. If it should not be reachable in the
TrustRoom container, leave `forecast_demo.html` out of the image (step 4): the route then answers 404.

## 2. How the chat offers the calendar

Simplest: an **"Open money calendar"** button on the bill-coverage card (`result.kind === "upcoming"` in
`render()` of `index.html`). The card already has the account and the end date the planner resolved.
The end date must be one the customer confirmed (her payday); the calendar never guesses it, and the
current component has no end-date picker of its own.

Alternative, later: a `show_calendar` tool in `app.py` that only returns `{"kind": "calendar", "account_id", "end_date"}`
after the existing period planning, rendered by the same code below.

## 3. `index.html`

Load the component once:

```html
<script src="/forecast.js"></script>
```

Inside `render(result)`, in the `result.kind==="upcoming"` branch (uses the existing `node`, `send` and `context`):

```javascript
const open = node("button", "Open money calendar", card); open.type = "button";
open.onclick = () => {
  const box = node("div", undefined, card);
  let state = { account_id: result.account_id, end_date: result.to_date, allowance_enabled: true,
                allowance_chf_per_day: null, threshold_chf: "0", changes: [] };
  let current = null, message = null, busy = false;
  const post = async (path, body) => {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
                                  body: JSON.stringify({ context, ...body }) });
    const data = await r.json(); if (!r.ok) throw new Error(data.detail); return data;
  };
  const draw = () => current && renderForecast(box, current, { busy, message,
    onSource: (path) => { if (/^\/(movements|payments|standing-orders)(?:[/?]|$)/.test(path)) send("navigate", { path }); },
    onChange: (action) => load(next(action)),
    onInterpret: async (text) => { busy = true; draw();
      try { const r = await post("/api/forecast/interpret", { forecast_request: state, text });
            if (r.change) state = { ...state, changes: [...state.changes, r.change] };
            current = r.forecast; message = { tone: "info", text: r.change ? "Added to your scenario." : r.clarification };
      } catch (e) { message = { tone: "error", text: e.message }; } finally { busy = false; draw(); } } });
  const load = async (candidate) => { busy = true; draw();
    try { current = await post("/api/forecast", candidate); state = candidate; message = null; }
    catch (e) { message = { tone: "error", text: e.message }; } finally { busy = false; draw(); } };
  // next(action): copy nextState() from forecast_demo.html (move, remove, add_flow, settings, undo, reset).
  load(state);
};
```

`renderForecast` builds everything with `textContent` and scoped `.fc` styles, so it does not touch the chat's
CSS. It fits the 360 px panel.

## 4. Dockerfile

The image copies files explicitly, so add the two runtime files:

```dockerfile
COPY app.py index.html forecast.py forecast.js ./
```

(`forecast_dev.py`, `forecast_demo.html` and `forecast_INTEGRATION.md` are for development only.)

## 5. Checks after integrating

- `pytest starter/example-trustroom/tests -q` (the calendar tests are offline: `tests/test_forecast.py`).
- In the e-banking as Daniela: ask for bills until 23.12, open the calendar, check "Known: CHF 124.96 left on 23.12"
  with everyday spending off, first tight day 10.12 with it on (CHF 64.60/day).
- Live sentence check: `python eval/forecast_interpret_live.py --url http://localhost:3000`.

## Known limits

- Every change reloads the bank data (about 1 to 2 s). Fine for the demo; caching per token is a next step.
- No end-date picker in the component (the chat supplies the confirmed date).
- Saving the calendar as a dashboard widget is out of scope (next step).
- The sentence parsing was checked on the brief's 8 sentences (8/8 on 70B and 8B); a fresh set of sentences
  would be a fairer measure.
