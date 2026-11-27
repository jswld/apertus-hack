"""Live check of the money calendar's sentence interpretation (Phase 4 of the calendar brief).

Sends 8 sentences to POST /api/forecast/interpret, one at a time, each against an empty scenario,
and checks the structured change that code accepted. Expected changes are written by hand from the
seed data (Daniela, today 2026-11-27, dentist = PAY-0244, internet = PAY-0251).

    python eval/forecast_interpret_live.py --url http://localhost:3002     # backend started with LLM_NAME=apertus-v1-5-70b
    python eval/forecast_interpret_live.py --url http://localhost:3003     # backend started with LLM_NAME=apertus-v1-5-8b
"""

import argparse
import json
import time
import urllib.request
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
CASES = [
    ("What if the child support of CHF 1,050 comes on 5 December?",
     {"kind": "add_flow", "amount_chf": "1050.00", "date": "2026-12-05", "direction": "in"}),
    ("Pay the dentist on the 23rd instead", {"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2026-12-23"}),
    ("Unterhalt von 1050 Franken am 5.12.", {"kind": "add_flow", "amount_chf": "1050.00", "date": "2026-12-05", "direction": "in"}),
    ("Et si je paie le dentiste le 23 décembre ?", {"kind": "move_bill", "source_id": "PAY-0244", "new_date": "2026-12-23"}),
    ("Set my daily spending to 50 francs", {"kind": "set_allowance", "allowance_chf_per_day": "50.00"}),
    ("Remove the internet bill", {"kind": "remove_bill", "source_id": "PAY-0251"}),
    ("What if I get a bonus?", "clarify"),
    ("Should I take a loan?", "unsupported"),
]


def post(url: str, payload: dict, timeout: int = 180) -> dict:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def correct(expected, data: dict) -> bool:
    if isinstance(expected, str):  # no change may be applied
        return data["change"] is None and data["kind"] == expected
    change = data.get("change") or {}
    return all(change.get(k) == v for k, v in expected.items())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:3002")
    parser.add_argument("--api", default="http://localhost:8000/api")
    args = parser.parse_args()
    token = post(args.api + "/auth/login", {"username": "daniela", "password": "daniela2026"})["token"]
    forecast_request = {"account_id": "ACC-PRIV", "end_date": "2026-12-23", "allowance_enabled": True,
                        "allowance_chf_per_day": None, "threshold_chf": "0", "changes": []}
    rows, model = [], None
    for text, expected in CASES:
        start = time.perf_counter()
        try:
            data = post(args.url.rstrip("/") + "/api/forecast/interpret",
                        {"context": {"access_token": token}, "forecast_request": forecast_request, "text": text})
            model = data["model"]
            ok = correct(expected, data)
            got = data["change"] or {"kind": data["kind"], "reply": data["clarification"]}
        except Exception as error:  # record and continue
            ok, got, data = False, {"error": f"{type(error).__name__}: {error}"}, {}
        seconds = round(time.perf_counter() - start, 1)
        rows.append({"text": text, "expected": expected, "got": {k: v for k, v in got.items() if k not in ("id",)},
                     "correct": ok, "elapsed_ms": data.get("elapsed_ms"), "wall_s": seconds})
        print(f"{'OK  ' if ok else 'FAIL'} {seconds:5.1f}s  {text}  ->  {json.dumps(rows[-1]['got'], ensure_ascii=False)[:160]}", flush=True)
    out = EVAL_DIR / "results" / f"forecast_interpret_{model or 'unknown'}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"url": args.url, "model": model, "run": time.strftime("%Y-%m-%d %H:%M:%S"), "cases": rows},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{sum(r['correct'] for r in rows)}/{len(rows)} correct on {model} -> {out}")


if __name__ == "__main__":
    main()
