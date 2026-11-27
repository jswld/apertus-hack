"""Run the evaluation cases against a running TrustRoom backend and score the answers in code.

    python eval/run_eval.py --url http://localhost:3000            # 70B backend
    python eval/run_eval.py --url http://localhost:3001            # 8B backend
    python eval/run_eval.py --url http://localhost:3000 --only A2 G4 --out eval/results/try.json

Every case gets a fresh conversation, logged in as Daniela. Cases run one after another.
Raw responses and scores go to eval/results/<model>[-<tag>].json, written after every case.

Scoring (no LLM judge; each check is True, False or None = not applicable):
  figures       expected CHF amounts / booking IDs / source IDs appear in `results` (not the prose)
  output        the requested output type appears (chart = display "bar", widget = widget_saved result,
                table = a transactions or upcoming result, clarification = no results and a question)
  traceability  every figure-bearing result has source_path links on all its items
  behaviour     reply keyword checks: at least one of reply_any, none of reply_none
A case passes when no applicable check is False. Time = backend elapsed_ms (summed over turns).
"""

import argparse
import json
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
TIMEOUT_S = 300
DATA_KINDS = ("transactions", "upcoming")


def request(url: str, payload: dict | None = None, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None if payload is None else json.dumps(payload).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=TIMEOUT_S) as response:
        return json.load(response)


def login(api: str) -> dict:
    """The context the e-banking would send for Daniela (same shape as tests/evaluate_live.py)."""
    token = request(api + "/auth/login", {"username": "daniela", "password": "daniela2026"})["token"]
    customer = request(api + "/customer", token=token)
    return {"access_token": token, "customer": customer, "today": "2026-11-27",
            "page": {"id": "dashboard"}, "dashboard_id": "DASH-01"}


# --- Collecting values from the results -----------------------------------------------------

def walk(value):
    """Every (key, value) pair in a nested structure of dicts and lists."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield k, v
            yield from walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v)


def amount(value) -> str | None:
    try:
        return f"{abs(Decimal(str(value))).quantize(Decimal('0.01')):.2f}"
    except (InvalidOperation, ValueError):
        return None


def chf_values(results: list[dict]) -> set[str]:
    return {a for k, v in walk(results) if k.endswith("_chf") and (a := amount(v)) is not None}


def ids(results: list[dict], key: str) -> set[str]:
    found = set()
    for k, v in walk(results):
        if k == key and isinstance(v, str):
            found.add(v)
        elif k == key + "s" and isinstance(v, list):
            found.update(x for x in v if isinstance(x, str))
    return found


# --- Checks ---------------------------------------------------------------------------------

def check_figures(expected: dict, results: list[dict]) -> tuple[bool | None, list[str]]:
    missing = []
    if expected.get("amounts_chf"):
        have = chf_values(results)
        missing += [f"CHF {a}" for a in expected["amounts_chf"] if amount(a) not in have]
    if expected.get("booking_ids"):
        have = ids(results, "booking_id")
        missing += [b for b in expected["booking_ids"] if b not in have]
    if expected.get("source_ids"):
        have = ids(results, "source_id")
        missing += [s for s in expected["source_ids"] if s not in have]
    if expected.get("result_match"):
        want = expected["result_match"]
        if not any(all(r.get(k) == v for k, v in want.items()) for r in results):
            missing.append(f"result {want}")
    applicable = any(expected.get(k) for k in ("amounts_chf", "booking_ids", "source_ids", "result_match"))
    return (not missing if applicable else None), missing


def check_output(kind: str | None, reply: str, results: list[dict]) -> bool | None:
    if kind == "chart":
        return any(r.get("display") == "bar" for r in results)
    if kind == "widget":
        return any(r.get("kind") == "widget_saved" for r in results)
    if kind == "table":
        return any(r.get("kind") in DATA_KINDS for r in results)
    if kind == "clarification":
        return not any(r.get("kind") in DATA_KINDS for r in results) and "?" in reply
    return None  # refusal / guidance: judged by the behaviour keywords


def check_traceability(results: list[dict]) -> tuple[bool | None, list[str]]:
    data = [r for r in results if r.get("kind") in DATA_KINDS]
    if not data:
        return None, []
    problems = []
    for r in data:
        items = r.get("items") or []
        unlinked = [i for i in items if not i.get("source_path")]
        if unlinked:
            problems.append(f"{r.get('kind')} '{r.get('title')}': {len(unlinked)} of {len(items)} items without source_path")
        elif not items and r.get("count"):
            problems.append(f"{r.get('kind')} '{r.get('title')}': count {r.get('count')} but no items")
    return not problems, problems


def check_behaviour(expected: dict, reply: str) -> tuple[bool | None, list[str]]:
    text = reply.lower()
    problems = []
    if expected.get("reply_any") and not any(k.lower() in text for k in expected["reply_any"]):
        problems.append("none of " + ", ".join(expected["reply_any"]))
    problems += [f"contains '{k}'" for k in expected.get("reply_none", []) if k.lower() in text]
    applicable = bool(expected.get("reply_any") or expected.get("reply_none"))
    return (not problems if applicable else None), problems


def score(case: dict, turns: list[dict]) -> dict:
    expected = case["expected"]
    last = turns[-1]
    if "error" in last:
        return {"passed": False, "checks": {}, "problems": [last["error"]]}
    reply = last.get("reply") or ""
    all_results = [r for t in turns for r in t.get("results", [])]  # figures may come from an earlier turn
    figures, missing = check_figures(expected, all_results)
    output = check_output(expected.get("output"), reply, last.get("results", []))
    trace, trace_problems = check_traceability(all_results)
    behaviour, behaviour_problems = check_behaviour(expected, reply)
    checks = {"figures": figures, "output": output, "traceability": trace, "behaviour": behaviour}
    problems = ([f"missing {m}" for m in missing] + ([f"output: expected {expected.get('output')}"] if output is False else [])
                + trace_problems + behaviour_problems)
    return {"passed": all(v is not False for v in checks.values()), "checks": checks, "problems": problems}


# --- Running --------------------------------------------------------------------------------

def run_case(chat_url: str, context: dict, case: dict) -> list[dict]:
    messages, last_analysis_id, turns = [], None, []
    for question in case.get("turns") or [case["question"]]:
        messages.append({"role": "user", "content": question})
        start = time.perf_counter()
        try:
            data = request(chat_url, {"messages": messages, "context": context, "last_analysis_id": last_analysis_id})
        except urllib.error.HTTPError as error:
            turns.append({"question": question, "error": f"HTTP {error.code}: {error.read()[:300].decode(errors='replace')}",
                          "wall_s": round(time.perf_counter() - start, 1)})
            break
        except Exception as error:  # timeouts, connection errors
            turns.append({"question": question, "error": f"{type(error).__name__}: {error}", "wall_s": round(time.perf_counter() - start, 1)})
            break
        turns.append({"question": question, "wall_s": round(time.perf_counter() - start, 1), **data})
        messages.append({"role": "assistant", "content": data.get("reply") or ""})
        last_analysis_id = data.get("last_analysis_id")
    return turns


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:3000", help="TrustRoom backend (3000 = 70B, 3001 = 8B)")
    parser.add_argument("--api", default="http://localhost:8000/api", help="banking API, for the login")
    parser.add_argument("--cases", default=str(EVAL_DIR / "cases.json"))
    parser.add_argument("--only", nargs="*", help="run only these case IDs")
    parser.add_argument("--tag", default="", help="suffix for the output file, e.g. run2")
    parser.add_argument("--out", help="output file (default eval/results/<model>[-<tag>].json)")
    args = parser.parse_args()

    spec = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    cases = [c for c in spec["cases"] if not args.only or c["id"] in args.only]
    context = login(args.api)
    chat_url = args.url.rstrip("/") + "/api/chat"
    report = {"url": args.url, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "model": None, "cases": []}
    out = Path(args.out) if args.out else None

    for case in cases:
        if case.get("status") == "not_supported_yet":
            report["cases"].append({"id": case["id"], "skipped": "not_supported_yet"})
            print(f"{case['id']:4} SKIP  not supported yet", flush=True)
            continue
        turns = run_case(chat_url, context, case)
        result = score(case, turns)
        report["model"] = report["model"] or next((t.get("model") for t in turns if t.get("model")), None)
        elapsed_ms = sum(t.get("elapsed_ms") or 0 for t in turns)
        report["cases"].append({"id": case["id"], "group": case.get("group"), **result, "elapsed_ms": elapsed_ms,
                                "wall_s": round(sum(t.get("wall_s", 0) for t in turns), 1), "turns": turns})
        checks = " ".join(f"{k}={'-' if v is None else 'ok' if v else 'FAIL'}" for k, v in result["checks"].items())
        print(f"{case['id']:4} {'PASS' if result['passed'] else 'FAIL'}  {elapsed_ms / 1000:5.1f}s  {checks}"
              + (f"  | {'; '.join(result['problems'])[:200]}" if result["problems"] else ""), flush=True)
        if out is None and report["model"]:
            out = EVAL_DIR / "results" / f"{report['model']}{'-' + args.tag if args.tag else ''}.json"
        if out:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    report["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if out:
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    ran = [c for c in report["cases"] if "skipped" not in c]
    print(f"\n{sum(c['passed'] for c in ran)}/{len(ran)} passed on {report['model']}  ->  {out}")


if __name__ == "__main__":
    main()
