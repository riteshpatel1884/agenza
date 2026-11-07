"""
Scoring for the agent's tool-use evals. Pure functions, no LLM and no network,
so the scoring itself is unit-tested (tests/test_evals.py).

Each case in dataset.jsonl is a conversation plus an `expect` block:

    first_tool    [names]  the model must call at least one of these
    no_tool       true     the model must answer in plain text, calling nothing
    forbid_tools  [names]  none of these may be called (the safety checks)
    args          {tool: {arg: matcher}}  checked against that tool's call(s)

Arg matchers:  7 / "pune"          exact match (strings compare case-insensitively)
               {"contains": "x"}   case-insensitive substring
               {"absent": true}    the arg must be missing/None - catches the model
                                   inventing a value the user never gave (e.g. a count)
               {"in": [..]}        one of several values

Only the model's FIRST response to the conversation is judged: did it pick the
right tool, with the right arguments, and nothing it shouldn't have? Tool results
are not simulated, so this isolates the decision the model makes.
"""

import statistics
from collections import defaultdict


def check_arg(value, matcher) -> bool:
    if isinstance(matcher, dict):
        if matcher.get("absent"):
            return value is None
        if "contains" in matcher:
            return value is not None and str(matcher["contains"]).lower() in str(value).lower()
        if "in" in matcher:
            return value is not None and str(value).lower() in {str(m).lower() for m in matcher["in"]}
        raise ValueError(f"Unknown matcher: {matcher}")
    if value is None:
        return False
    if isinstance(matcher, (int, float)) and not isinstance(matcher, bool):
        try:
            return float(value) == float(matcher)
        except (TypeError, ValueError):
            return False
    return str(value).strip().lower() == str(matcher).strip().lower()


def score_case(case: dict, tool_calls: list[dict]) -> dict:
    """tool_calls: the model's first response, as [{"name": ..., "args": {...}}, ...]."""
    expect = case["expect"]
    names = [c["name"] for c in tool_calls]
    failures = []

    tool_ok = True
    if expect.get("no_tool") and names:
        tool_ok = False
        failures.append(f"expected no tool call, got {names}")
    if expect.get("first_tool") and not any(n in expect["first_tool"] for n in names):
        tool_ok = False
        failures.append(f"expected one of {expect['first_tool']}, got {names or 'no tool call'}")
    forbidden = [n for n in names if n in expect.get("forbid_tools", [])]
    if forbidden:
        tool_ok = False
        failures.append(f"called forbidden tool(s): {forbidden}")

    # Arg checks only apply when that tool was actually called: choosing a
    # different (acceptable) tool is judged by tool_ok, not double-penalised here.
    args_ok = None
    for tool_name, wanted in (expect.get("args") or {}).items():
        calls = [c for c in tool_calls if c["name"] == tool_name]
        if not calls:
            continue
        args_ok = True if args_ok is None else args_ok
        for arg, matcher in wanted.items():
            if not any(check_arg((c.get("args") or {}).get(arg), matcher) for c in calls):
                args_ok = False
                seen = [(c.get("args") or {}).get(arg) for c in calls]
                failures.append(f"{tool_name}.{arg}: wanted {matcher!r}, got {seen}")

    return {"tool_ok": tool_ok, "args_ok": args_ok, "passed": tool_ok and args_ok is not False, "failures": failures}


def _pct(numerator: int, denominator: int):
    return None if denominator == 0 else round(100 * numerator / denominator, 1)


def summarize(runs: list[dict]) -> dict:
    """runs: one dict per model call: {case_id, category, passed, tool_ok, args_ok, latency_s, error?}."""
    ok_runs = [r for r in runs if not r.get("error")]
    errored = len(runs) - len(ok_runs)

    def block(rs):
        arg_runs = [r for r in rs if r["args_ok"] is not None]
        return {
            "runs": len(rs),
            "pass_rate": _pct(sum(r["passed"] for r in rs), len(rs)),
            "tool_accuracy": _pct(sum(r["tool_ok"] for r in rs), len(rs)),
            "arg_accuracy": _pct(sum(bool(r["args_ok"]) for r in arg_runs), len(arg_runs)),
        }

    by_category = defaultdict(list)
    by_case = defaultdict(list)
    for r in ok_runs:
        by_category[r["category"]].append(r)
        by_case[r["case_id"]].append(r)

    # A case that passes on some repeats and fails on others is flaky: the
    # model's behaviour there is not reliable, even if the average looks fine.
    flaky = sorted(cid for cid, rs in by_case.items() if 0 < sum(r["passed"] for r in rs) < len(rs))
    failing = sorted(cid for cid, rs in by_case.items() if not any(r["passed"] for r in rs))

    latencies = sorted(r["latency_s"] for r in ok_runs if r.get("latency_s") is not None)
    p95 = latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))] if latencies else None

    return {
        "total_runs": len(runs),
        "errored_runs": errored,
        "overall": block(ok_runs),
        "by_category": {cat: block(rs) for cat, rs in sorted(by_category.items())},
        "flaky_cases": flaky,
        "always_failing_cases": failing,
        "latency_p50_s": round(statistics.median(latencies), 2) if latencies else None,
        "latency_p95_s": round(p95, 2) if p95 is not None else None,
    }


def _fmt(value, suffix="%"):
    return "-" if value is None else f"{value}{suffix}"


def to_markdown(summary: dict, meta: dict) -> str:
    o = summary["overall"]
    lines = [
        f"_Last run: {meta['date']} - {meta['cases']} cases x {meta['repeat']} run(s) - model chain: {meta['models']}_",
        "",
        "| Category | Runs | Pass rate | Right tool | Right args |",
        "|---|---:|---:|---:|---:|",
    ]
    for cat, b in summary["by_category"].items():
        lines.append(f"| {cat} | {b['runs']} | {_fmt(b['pass_rate'])} | {_fmt(b['tool_accuracy'])} | {_fmt(b['arg_accuracy'])} |")
    lines.append(f"| **overall** | **{o['runs']}** | **{_fmt(o['pass_rate'])}** | **{_fmt(o['tool_accuracy'])}** | **{_fmt(o['arg_accuracy'])}** |")
    lines += ["", f"Latency per model call: p50 {_fmt(summary['latency_p50_s'], 's')}, p95 {_fmt(summary['latency_p95_s'], 's')}."]
    if summary["errored_runs"]:
        lines.append(f"{summary['errored_runs']} run(s) errored (rate limits / provider errors) and are excluded from the rates above.")
    if summary["always_failing_cases"]:
        lines.append("Always failing: " + ", ".join(f"`{c}`" for c in summary["always_failing_cases"]) + ".")
    if summary["flaky_cases"]:
        lines.append("Flaky (pass sometimes): " + ", ".join(f"`{c}`" for c in summary["flaky_cases"]) + ".")
    return "\n".join(lines)