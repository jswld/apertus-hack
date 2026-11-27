/* Money calendar UI component. Vanilla JS, no libraries, inline SVG, no innerHTML with data.

   renderForecast(container, forecast, {onChange, onInterpret, onSource, sourceBase, busy, message})

   forecast     the JSON returned by POST /api/forecast (Python computes every amount)
   onChange     called with one action:
                  {kind: "move_bill", source_id, new_date} | {kind: "remove_bill", source_id}
                  {kind: "add_flow", date, amount_chf, direction, label}
                  {kind: "remove_change", id} | {kind: "reset"}
                  {kind: "settings", allowance_enabled, allowance_chf_per_day, threshold_chf}
   onInterpret  called with the customer's sentence (Apertus turns it into a change)
   onSource     optional, called with a relative e-banking path (e.g. TrustRoom "navigate");
                without it, source links open sourceBase + path in a new tab
   busy         disables the controls while a request runs
   message      optional {text, tone: "info" | "error"} shown under the ask box
*/
(function () {
  "use strict";
  const SVG = "http://www.w3.org/2000/svg";
  const COLORS = { known: "#2e6b66", scenario: "#b38124", ink: "#0b1e2a", muted: "#5d6a70", line: "#d6e1df", tight: "#fdecea", danger: "#a12622" };
  const STYLE_ID = "forecast-style";
  const CSS = `
.fc{font:14px/1.5 system-ui,sans-serif;color:#0b1e2a;display:flex;flex-direction:column;gap:12px;max-width:1100px}
.fc *{box-sizing:border-box}
.fc h2{font-size:15px;margin:0}
.fc .fc-card{border:1px solid #d6e1df;border-radius:8px;padding:12px;background:#f0f4f3}
.fc .fc-summary{display:flex;flex-direction:column;gap:2px}
.fc .fc-big{font-size:15px}
.fc .fc-known{color:#2e6b66;font-weight:600}.fc .fc-scen{color:#8a6212;font-weight:600}
.fc .fc-tight{color:#a12622}
.fc .fc-muted,.fc small{color:#5d6a70;font-size:12px}
.fc svg{display:block;width:100%;height:auto;touch-action:none;user-select:none}
.fc .fc-legend{display:flex;flex-wrap:wrap;gap:12px;font-size:12px;color:#5d6a70}
.fc .fc-swatch{display:inline-block;width:18px;height:0;border-top:2px solid;vertical-align:middle;margin-right:4px}
.fc .fc-info{min-height:20px;font-size:12px}
.fc .fc-marker{cursor:grab;outline:none}.fc .fc-marker:focus circle.fc-dot{stroke:#0b1e2a;stroke-width:3}
.fc .fc-marker.fc-dragging{cursor:grabbing}
.fc .fc-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.fc input,.fc select,.fc button{font:inherit}
.fc input[type=number],.fc input[type=text],.fc input[type=date],.fc select{padding:6px 8px;border:1px solid #8ba6a3;border-radius:6px;background:white;min-width:0}
.fc input[type=number]{width:90px}
.fc button{cursor:pointer;border:1px solid #b7cac7;border-radius:5px;background:white;color:#22534f;padding:5px 9px}
.fc button:hover{background:#e2eeeb}.fc button:disabled,.fc input:disabled{opacity:.55;cursor:default}
.fc .fc-chips{display:flex;flex-wrap:wrap;gap:6px}
.fc .fc-chip{display:inline-flex;align-items:center;gap:6px;border:1px dashed #b38124;background:#fbf6ea;border-radius:14px;padding:2px 4px 2px 10px;font-size:12px}
.fc .fc-chip button{border:0;background:transparent;padding:0 6px;font-size:15px;line-height:1;color:#8a6212}
.fc .fc-notice{border-left:3px solid #b38124;padding-left:8px;font-size:12px}
.fc .fc-error{border-left-color:#a12622;color:#a12622}
.fc table{width:100%;border-collapse:collapse;font-size:12px}
.fc th,.fc td{text-align:left;padding:6px 4px;border-bottom:1px solid #d6e1df;vertical-align:top}
.fc .fc-num{text-align:right;white-space:nowrap}
.fc .fc-moved{color:#8a6212}
.fc .fc-billtools{margin-top:4px;gap:6px 10px}.fc .fc-billtools input[type=date]{padding:3px 6px;font-size:12px}
.fc a{color:#22534f}
@media (max-width:480px){.fc .fc-hide-narrow{display:none}.fc td,.fc th{padding:5px 2px}}
`;

  // --- helpers --------------------------------------------------------------------------
  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    setAttrs(node, attrs);
    for (const child of [].concat(children || [])) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }
  function svg(tag, attrs, children) {
    const node = document.createElementNS(SVG, tag);
    setAttrs(node, attrs);
    for (const child of [].concat(children || [])) if (child) node.append(child);
    return node;
  }
  function setAttrs(node, attrs) {
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    }
  }
  function chf(value, signed) {
    const n = Number(value);
    const s = Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return (n < 0 ? "\u2212" : signed && n > 0 ? "+" : "") + "CHF " + s;
  }
  function parseISO(iso) { const [y, m, d] = iso.split("-").map(Number); return Date.UTC(y, m - 1, d); }
  function iso(ms) { return new Date(ms).toISOString().slice(0, 10); }
  function addDays(isoDate, n) { return iso(parseISO(isoDate) + n * 86400000); }
  function dayIndex(start, isoDate) { return Math.round((parseISO(isoDate) - parseISO(start)) / 86400000); }
  function dm(isoDate) { return isoDate ? isoDate.slice(8, 10) + "." + isoDate.slice(5, 7) : ""; }
  function monthName(isoDate) { return new Date(parseISO(isoDate)).toLocaleString("en-GB", { month: "short", timeZone: "UTC" }); }

  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    document.head.append(el("style", { id: STYLE_ID, text: CSS }));
  }

  // --- component ------------------------------------------------------------------------
  function renderForecast(container, forecast, options) {
    options = options || {};
    ensureStyle();
    const onChange = options.onChange || function () {};
    const busy = Boolean(options.busy);
    const bills = forecast.bills || [];
    const billById = Object.fromEntries(bills.map((b) => [b.source_id, b]));
    const sourceLink = (path, label) => {
      const a = el("a", { href: (options.sourceBase || "") + path, target: "_blank", rel: "noopener", text: label || "Show source" });
      if (options.onSource) a.addEventListener("click", (e) => { e.preventDefault(); options.onSource(path); });
      return a;
    };

    const root = el("div", { class: "fc" });
    root.append(summary(forecast));
    root.append(chartCard(forecast, billById, onChange, busy));
    root.append(controls(forecast, onChange, busy, sourceLink));
    root.append(scenarioList(forecast, billById, onChange, busy));
    root.append(askBox(options, busy));
    root.append(billTable(forecast, onChange, busy, sourceLink));
    root.append(footer(forecast));

    // Keep focus on the same control after a re-render (e.g. keyboard moves of a bill marker).
    const focused = container.contains(document.activeElement) ? document.activeElement.getAttribute("data-focus") : null;
    container.replaceChildren(root);
    if (focused) {
      const again = root.querySelector(`[data-focus="${CSS_escape(focused)}"]`);
      if (again) again.focus();
    }
    return root;
  }
  function CSS_escape(value) { return window.CSS && window.CSS.escape ? window.CSS.escape(value) : value.replace(/["\\]/g, "\\$&"); }

  function summary(f) {
    const s = f.summary;
    const changed = (f.changes || []).length > 0;
    const end = dm(f.end);
    const line1 = el("div", { class: "fc-big" }, [
      "Known: ", el("span", { class: "fc-known", text: chf(s.known_end_chf) }), ` left on ${end}`,
      changed ? " \u00b7 With your scenario: " : null,
      changed ? el("span", { class: "fc-scen", text: chf(s.scenario_end_chf) }) : null,
    ]);
    const tight = (day) => (day ? el("span", { class: "fc-tight", text: dm(day) }) : "no tight days");
    const line2 = el("div", {}, changed && s.first_tight_day_known !== s.first_tight_day_scenario
      ? ["First tight day: ", tight(s.first_tight_day_known), " \u00b7 with your scenario: ", tight(s.first_tight_day_scenario)]
      : s.first_tight_day_known ? ["First tight day: ", tight(s.first_tight_day_known)] : ["No tight days"]);
    const threshold = Number(f.threshold_chf);
    const below = s.first_tight_day_known
      ? el("small", { text: `Projected below ${chf(threshold)} from ${dm(s.first_tight_day_known)}. Lowest: ${chf(s.lowest_known.chf)} on ${dm(s.lowest_known.date)}.` })
      : el("small", { text: `Lowest: ${chf(s.lowest_known.chf)} on ${dm(s.lowest_known.date)}.` });
    return el("div", { class: "fc-card fc-summary" }, [
      el("h2", { text: `Money calendar \u00b7 ${f.account_name || f.account_id} \u00b7 ${dm(f.start)} to ${end}` }),
      line1, line2, below,
    ]);
  }

  // --- chart ----------------------------------------------------------------------------
  function chartCard(f, billById, onChange, busy) {
    const card = el("div", { class: "fc-card" });
    const info = el("div", { class: "fc-info", "aria-live": "polite", text: "Tap a bill marker for details. Drag it (or focus it and use the arrow keys) to try another date." });
    const holder = el("div");
    card.append(el("div", { class: "fc-legend" }, [
      el("span", {}, [el("span", { class: "fc-swatch", style: `border-color:${COLORS.known}` }), "Known"]),
      el("span", {}, [el("span", { class: "fc-swatch", style: `border-color:${COLORS.scenario};border-top-style:dashed` }), "With your scenario"]),
      el("span", {}, [el("span", { class: "fc-swatch", style: `border-color:${COLORS.danger};border-top-style:dotted` }), `Threshold ${chf(f.threshold_chf)}`]),
    ]), holder, info);
    const draw = () => holder.replaceChildren(chart(f, billById, onChange, busy, info, Math.max(300, holder.clientWidth || 600)));
    draw();
    if (window.ResizeObserver) {
      let last = 0;
      new ResizeObserver(() => { const w = holder.clientWidth; if (w && Math.abs(w - last) > 4) { last = w; draw(); } }).observe(holder);
    }
    return card;
  }

  function chart(f, billById, onChange, busy, info, width) {
    const days = f.days;
    const n = days.length;
    const narrow = width < 480;
    const W = width, H = narrow ? 220 : 260;
    const pad = { l: narrow ? 46 : 64, r: 10, t: 10, b: 26 };
    const values = days.flatMap((d) => [Number(d.known_balance_chf), Number(d.scenario_balance_chf)])
      .concat([Number(f.opening_balance_chf), Number(f.threshold_chf), 0]);
    let lo = Math.min(...values), hi = Math.max(...values);
    const span = hi - lo || 1;
    lo -= span * 0.06; hi += span * 0.06;
    const step = (W - pad.l - pad.r) / Math.max(1, n);
    const x = (i) => pad.l + step * (i + 0.5);
    const y = (v) => pad.t + (hi - v) * (H - pad.t - pad.b) / (hi - lo);
    const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Projected balance from ${dm(f.start)} to ${dm(f.end)}` });

    // tight days: shaded where the scenario line (= known line without changes) is below the
    // threshold; a thin strip on the axis marks the known line's tight days
    days.forEach((d, i) => {
      if (d.below_threshold_scenario) {
        root.append(svg("rect", { x: pad.l + step * i, y: pad.t, width: step, height: H - pad.t - pad.b, fill: COLORS.tight }));
      }
      if (d.below_threshold) {
        root.append(svg("rect", { x: pad.l + step * i, y: H - pad.b - 4, width: step, height: 4, fill: COLORS.danger, opacity: 0.55 }));
      }
    });
    // y axis labels and zero / threshold lines
    const ticks = niceTicks(lo, hi, 6);
    for (const t of ticks) {
      root.append(svg("line", { x1: pad.l, x2: W - pad.r, y1: y(t), y2: y(t), stroke: COLORS.line, "stroke-width": 1 }));
      root.append(text(pad.l - 6, y(t) + 4, shortChf(t), { "text-anchor": "end" }));
    }
    root.append(svg("line", { x1: pad.l, x2: W - pad.r, y1: y(0), y2: y(0), stroke: COLORS.muted, "stroke-width": 1 }));
    const threshold = Number(f.threshold_chf);
    root.append(svg("line", { x1: pad.l, x2: W - pad.r, y1: y(threshold), y2: y(threshold), stroke: COLORS.danger, "stroke-width": 1.5, "stroke-dasharray": "2 3" }));
    // x axis labels: first day, every 7th day, each 1st of month, last day (thinned when crowded)
    const labelled = new Set([0, n - 1]);
    days.forEach((d, i) => { if (d.date.endsWith("-01") || i % 7 === 0) labelled.add(i); });
    const gap = narrow ? 38 : 44;
    const kept = [];
    for (const i of [...labelled].sort((a, b) => a - b)) {
      if (i === n - 1) { while (kept.length > 1 && x(i) - x(kept[kept.length - 1]) < gap) kept.pop(); kept.push(i); }
      else if (!kept.length || x(i) - x(kept[kept.length - 1]) >= gap) kept.push(i);
    }
    for (const i of kept) root.append(text(x(i), H - 8, dm(days[i].date), { "text-anchor": "middle" }));
    // lines: step line through end-of-day balances, starting at the opening balance
    const path = (key) => {
      let d = `M ${pad.l} ${y(Number(f.opening_balance_chf))}`;
      days.forEach((day, i) => { d += ` L ${x(i)} ${y(Number(day[key]))}`; });
      return d;
    };
    root.append(svg("path", { d: path("known_balance_chf"), fill: "none", stroke: COLORS.known, "stroke-width": 2 }));
    root.append(svg("path", { d: path("scenario_balance_chf"), fill: "none", stroke: COLORS.scenario, "stroke-width": 2, "stroke-dasharray": "6 4" }));

    // bill markers at their scenario date; a hollow ghost stays at the original date when moved
    const byDate = {};
    for (const b of f.bills) {
      if (b.scenario_date && b.scenario_date !== b.due_date) {
        const i = dayIndex(f.start, b.due_date);
        root.append(svg("circle", { cx: x(i), cy: y(Number(days[i].known_balance_chf)), r: 5, fill: "white", stroke: COLORS.known, "stroke-width": 1.5, "stroke-dasharray": "2 2" }));
      }
    }
    for (const b of f.bills) {
      const dateNow = b.scenario_date;
      if (!dateNow || dayIndex(f.start, dateNow) > n - 1) continue;
      const i = dayIndex(f.start, dateNow);
      const stack = (byDate[dateNow] = (byDate[dateNow] || 0) + 1) - 1;
      root.append(marker(b, i, stack));
    }

    function marker(b, i, stack) {
      const moved = b.scenario_date !== b.due_date;
      const cy = () => y(Number(days[i].scenario_balance_chf)) - stack * 12;
      const g = svg("g", { class: "fc-marker", tabindex: busy ? "-1" : "0", role: "button", "data-focus": "marker-" + b.source_id,
        "aria-label": `${b.payee}, ${chf(-Number(b.amount_chf))}, ${moved ? "moved to" : "due"} ${dm(b.scenario_date)}. Arrow keys move it by a day, Enter confirms.` });
      const guide = svg("line", { x1: x(i), x2: x(i), y1: pad.t, y2: H - pad.b, stroke: COLORS.scenario, "stroke-width": 1, "stroke-dasharray": "3 3", visibility: "hidden" });
      const dot = svg("circle", { class: "fc-dot", cx: x(i), cy: cy(), r: narrow ? 7 : 6, fill: moved ? COLORS.scenario : COLORS.known, stroke: "white", "stroke-width": 2 });
      const hit = svg("circle", { cx: x(i), cy: cy(), r: 14, fill: "transparent" });
      g.append(guide, hit, dot);
      let current = i;
      const show = (idx) => {
        current = Math.max(0, Math.min(n - 1, idx));
        for (const c of [dot, hit]) c.setAttribute("cx", x(current));
        guide.setAttribute("x1", x(current)); guide.setAttribute("x2", x(current));
        const target = days[current].date;
        info.textContent = current === i
          ? `${b.payee} \u00b7 ${chf(-Number(b.amount_chf))} \u00b7 ${moved ? "moved to " : "due "}${dm(b.scenario_date)}${moved ? ` (bank date ${dm(b.due_date)})` : ""}`
          : `Move ${b.payee} to ${dm(target)}? Release (or press Enter) to try it.`;
      };
      const commit = () => {
        guide.setAttribute("visibility", "hidden");
        if (current !== i && !busy) onChange({ kind: "move_bill", source_id: b.source_id, new_date: days[current].date });
      };
      g.addEventListener("focus", () => show(i));
      g.addEventListener("mouseenter", () => show(current));
      g.addEventListener("click", () => show(current));
      if (!busy) {
        let dragging = false, pointerId = null;
        g.addEventListener("pointerdown", (e) => {
          dragging = true; pointerId = e.pointerId; g.setPointerCapture(e.pointerId);
          g.classList.add("fc-dragging"); guide.setAttribute("visibility", "visible"); g.focus(); e.preventDefault();
        });
        g.addEventListener("pointermove", (e) => {
          if (!dragging || e.pointerId !== pointerId) return;
          const box = root.getBoundingClientRect();
          const px = (e.clientX - box.left) * (W / box.width);
          show(Math.round((px - pad.l) / step - 0.5));
        });
        const end = (e) => {
          if (!dragging || e.pointerId !== pointerId) return;
          dragging = false; g.classList.remove("fc-dragging");
          commit();
        };
        g.addEventListener("pointerup", end);
        g.addEventListener("pointercancel", (e) => { if (dragging) { dragging = false; g.classList.remove("fc-dragging"); show(i); guide.setAttribute("visibility", "hidden"); } });
        g.addEventListener("keydown", (e) => {
          if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
            e.preventDefault(); guide.setAttribute("visibility", "visible");
            show(current + (e.key === "ArrowRight" ? 1 : -1));
          } else if (e.key === "Enter" || e.key === " ") {
            e.preventDefault(); commit();
          } else if (e.key === "Escape") {
            show(i); guide.setAttribute("visibility", "hidden");
          }
        });
      }
      return g;
    }
    return root;
  }
  function text(xx, yy, value, attrs) {
    return svg("text", Object.assign({ x: xx, y: yy, "font-size": 11, fill: COLORS.muted, text: value }, attrs || {}));
  }
  function niceTicks(lo, hi, count) {
    const raw = (hi - lo) / count;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const stepv = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => raw <= s) || 10 * mag;
    const out = [];
    for (let v = Math.ceil(lo / stepv) * stepv; v <= hi; v += stepv) out.push(Math.round(v * 100) / 100);
    return out;
  }
  function shortChf(v) {
    const a = Math.abs(v);
    const s = a >= 1000 ? (a / 1000).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "k" : String(Math.round(a));
    return (v < 0 ? "\u2212" : "") + s;
  }

  // --- controls -------------------------------------------------------------------------
  function controls(f, onChange, busy, sourceLink) {
    const a = f.allowance || {};
    const basis = a.basis || {};
    const enabled = el("input", { type: "checkbox", id: "fc-allow-on", "data-focus": "allow-on", checked: a.enabled, disabled: busy });
    const amount = el("input", { type: "number", min: "0", max: "500", step: "0.05", value: a.used_chf_per_day, "aria-label": "Everyday spending per day in CHF", "data-focus": "allow-amount", disabled: busy || !a.enabled });
    const threshold = el("input", { type: "number", step: "50", value: Number(f.threshold_chf), "aria-label": "Tight-day threshold in CHF", "data-focus": "threshold", disabled: busy });
    const settings = () => onChange({ kind: "settings", allowance_enabled: enabled.checked,
      allowance_chf_per_day: amount.value === "" ? null : amount.value, threshold_chf: threshold.value === "" ? "0" : threshold.value });
    enabled.addEventListener("change", settings);
    amount.addEventListener("change", settings);
    threshold.addEventListener("change", settings);
    const months = basis.from ? `${monthName(basis.from)} to ${monthName(basis.to)}` : "";
    const estimate = a.estimate_chf_per_day
      ? el("small", {}, [`Estimate from your card, ATM and TWINT spending ${months}: ${chf(a.estimate_chf_per_day)}/day `
          + `(${basis.booking_count} bookings, ${chf(basis.total_chf)} over ${basis.days} days) \u00b7 `, basis.source_path ? sourceLink(basis.source_path) : null])
      : null;

    // add a hypothetical inflow or outflow
    const direction = el("select", { "aria-label": "In or out", disabled: busy }, [el("option", { value: "in", text: "Money in (+)" }), el("option", { value: "out", text: "Money out (\u2212)" })]);
    const flowAmount = el("input", { type: "number", min: "0.05", step: "0.05", placeholder: "CHF", "aria-label": "Amount in CHF", disabled: busy });
    const flowDate = el("input", { type: "date", min: f.start, max: f.end, value: f.start, "aria-label": "Date", disabled: busy });
    const flowLabel = el("input", { type: "text", maxlength: "60", placeholder: "Label, e.g. child support", "aria-label": "Label", disabled: busy });
    const add = el("button", { type: "button", disabled: busy, text: "Add what-if", onclick: () => {
      if (!flowAmount.value) { flowAmount.focus(); return; }
      onChange({ kind: "add_flow", direction: direction.value, amount_chf: flowAmount.value, date: flowDate.value, label: flowLabel.value.trim() });
    } });

    return el("div", { class: "fc-card" }, [
      el("h2", { text: "Your assumptions" }),
      el("div", { class: "fc-row" }, [el("label", { for: "fc-allow-on" }, [enabled, " Everyday spending per day"]), amount, "CHF"]),
      estimate,
      el("div", { class: "fc-row", style: "margin-top:6px" }, [el("label", {}, ["Tight below CHF ", threshold])]),
      el("h2", { text: "Add a what-if", style: "margin-top:10px" }),
      el("div", { class: "fc-row" }, [direction, flowAmount, flowDate, flowLabel, add]),
    ]);
  }

  function changeText(c, billById) {
    const payee = (id) => (billById[id] ? billById[id].payee : id);
    if (c.kind === "move_bill") return `Moved ${payee(c.source_id)} to ${dm(c.new_date)}`;
    if (c.kind === "remove_bill") return `Left out ${payee(c.source_id)}`;
    if (c.kind === "set_allowance") return `Everyday spending ${chf(c.allowance_chf_per_day)}/day`;
    const sign = c.direction === "in" ? 1 : -1;
    return `Hypothetical: ${chf(sign * Number(c.amount_chf), true)} on ${dm(c.date)}${c.label ? ` (${c.label})` : ""}`;
  }

  function scenarioList(f, billById, onChange, busy) {
    const changes = f.changes || [];
    const chips = changes.map((c) => el("span", { class: "fc-chip" }, [
      (c.origin === "apertus" ? "\u2728 " : "") + changeText(c, billById),
      el("button", { type: "button", "aria-label": "Undo: " + changeText(c, billById), title: "Undo", disabled: busy, text: "\u00d7",
        onclick: () => onChange({ kind: "remove_change", id: c.id }) }),
    ]));
    return el("div", { class: "fc-card" }, [
      el("div", { class: "fc-row", style: "justify-content:space-between" }, [
        el("h2", { text: `Your scenario (${changes.length})` }),
        changes.length ? el("button", { type: "button", disabled: busy, text: "Reset all", onclick: () => onChange({ kind: "reset" }) }) : null,
      ]),
      changes.length ? el("div", { class: "fc-chips" }, chips)
        : el("small", { text: "No changes yet. Drag a bill, pick another date below, add a what-if or ask in your own words." }),
    ]);
  }

  function askBox(options, busy) {
    const input = el("input", { type: "text", maxlength: "300", placeholder: "e.g. What if the child support arrives on 5 December?", "aria-label": "Try a what-if in your own words", disabled: busy || !options.onInterpret, style: "flex:1;min-width:180px" });
    const form = el("form", { class: "fc-row", onsubmit: (e) => { e.preventDefault(); if (input.value.trim() && options.onInterpret) options.onInterpret(input.value.trim()); } },
      [input, el("button", { type: "submit", disabled: busy || !options.onInterpret, text: busy ? "Working\u2026" : "Try it" })]);
    const msg = options.message && options.message.text
      ? el("div", { class: "fc-notice" + (options.message.tone === "error" ? " fc-error" : ""), role: options.message.tone === "error" ? "alert" : "status", text: options.message.text })
      : null;
    return el("div", { class: "fc-card" }, [el("h2", { text: "Try a what-if in your own words" }), form, msg,
      options.onInterpret ? null : el("small", { text: "Not available in this view." })]);
  }

  function billTable(f, onChange, busy, sourceLink) {
    const dayByDate = Object.fromEntries(f.days.map((d) => [d.date, d]));
    const latest = addDays(f.end, 60);
    const rows = f.bills.map((b) => {
      const moved = b.scenario_date !== b.due_date;
      const when = b.scenario_date === null ? "left out" : moved ? `${dm(b.due_date)} \u2192 ${dm(b.scenario_date)}` : dm(b.due_date);
      const after = b.scenario_date && dayByDate[b.scenario_date] ? chf(dayByDate[b.scenario_date].scenario_balance_chf) : "\u2013";
      const picker = el("input", { type: "date", min: f.start, max: latest, value: b.scenario_date || b.due_date, "aria-label": `New date for ${b.payee}`, "data-focus": "date-" + b.source_id, disabled: busy || b.scenario_date === null,
        onchange: (e) => { if (e.target.value && e.target.value !== b.scenario_date) onChange({ kind: "move_bill", source_id: b.source_id, new_date: e.target.value }); } });
      return el("tr", {}, [
        el("td", { class: moved ? "fc-moved" : "" , text: when }),
        el("td", {}, [b.payee, b.description ? el("div", { class: "fc-muted fc-hide-narrow", text: b.description }) : null,
          el("div", { class: "fc-row fc-billtools" }, [el("label", { class: "fc-muted" }, ["Try another date ", picker]), sourceLink(b.source_path, "Source")])]),
        el("td", { class: "fc-num", text: chf(-Number(b.amount_chf)) }),
        el("td", { class: "fc-num fc-hide-narrow", text: after }),
      ]);
    });
    return el("div", { class: "fc-card" }, [
      el("h2", { text: `Known bills until ${dm(f.end)} (${f.bills.length})` }),
      el("table", {}, [
        el("thead", {}, el("tr", {}, [el("th", { text: "Date" }), el("th", { text: "Payee" }), el("th", { class: "fc-num", text: "Amount" }),
          el("th", { class: "fc-num fc-hide-narrow", text: "Balance after" })])),
        el("tbody", {}, rows),
      ]),
    ]);
  }

  function footer(f) {
    const fixed = "Projection, not a guarantee. Uses scheduled bills and your allowance. Salary, child support and other income are only included when you add them. Emergency fund and Lina's savings are not included. Nothing is changed at the bank.";
    const extra = (f.notes || []).filter((n) => !fixed.includes(n));
    return el("div", { class: "fc-notice" }, [fixed, ...extra.map((n) => el("div", { text: n }))]);
  }

  window.renderForecast = renderForecast;
})();
