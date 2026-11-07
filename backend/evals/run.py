"""
Tool-use evals for the Agenza agent.

    python -m evals.run                      # run all cases once
    python -m evals.run --repeat 3           # 3 runs per case -> exposes flaky behaviour
    python -m evals.run --category safety    # one category (or --case follow-save-by-name)
    python -m evals.run --sleep 2            # pace calls to stay under free-tier rate limits
    python -m evals.run --update-readme      # write the results table into README.md

What it measures: given a conversation, does the model pick the right tool, with
the right arguments, and avoid tools it shouldn't touch (including when a job
listing tries to hijack it)? Each case is ONE real model call with the real system
prompt and the real tool schemas, scored by evals/scoring.py. Tools are not
executed.

Needs the same .env as the app (DATABASE_URL + at least one model key). Models run
through the production fallback chain, so the table reports the chain's priority
order. Models are non-deterministic (temperature 0.5): use --repeat to see how
stable a result really is.

Tracing: set LANGSMITH_TRACING=true, LANGSMITH_API_KEY and LANGSMITH_PROJECT and
every call here shows up in LangSmith, tagged "eval" with its case id.
"""

import argparse
import json
import re
import time
from datetime import date
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from evals.scoring import score_case, summarize, to_markdown

ROOT = Path(__file__).resolve().parent
DATASET = ROOT / "dataset.jsonl"
README = ROOT.parent / "README.md"
MARKER = re.compile(r"(<!-- EVAL_RESULTS_START -->)(.*?)(<!-- EVAL_RESULTS_END -->)", re.DOTALL)


def load_cases(path: Path = DATASET) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def to_messages(history: list[dict]) -> list:
    messages = []
    for m in history:
        if m["role"] == "user":
            messages.append(HumanMessage(content=m["content"]))
        elif m["role"] == "assistant":
            messages.append(AIMessage(content=m.get("content", ""), tool_calls=m.get("tool_calls", [])))
        elif m["role"] == "tool":
            messages.append(ToolMessage(content=m["content"], tool_call_id=m["tool_call_id"]))
        else:
            raise ValueError(f"Unknown role {m['role']!r}")
    return messages


def validate_cases(cases: list[dict], tool_names: set[str]) -> list[str]:
    """Catches dataset typos and cases that reference tools that no longer exist."""
    problems, seen = [], set()
    for c in cases:
        cid = c.get("id", "<no id>")
        if cid in seen:
            problems.append(f"{cid}: duplicate id")
        seen.add(cid)
        expect = c.get("expect") or {}
        if not expect or not (expect.get("no_tool") or expect.get("first_tool") or expect.get("forbid_tools")):
            problems.append(f"{cid}: expect needs no_tool, first_tool or forbid_tools")
        if not c.get("history") or c["history"][-1]["role"] != "user":
            problems.append(f"{cid}: history must end with a user message")
        named = set(expect.get("first_tool", [])) | set(expect.get("forbid_tools", [])) | set((expect.get("args") or {}))
        for tool_name in named - tool_names:
            problems.append(f"{cid}: unknown tool '{tool_name}'")
    return problems


def run_eval(llm, cases, system_prompt, *, repeat=1, sleep=0.0, log=print) -> list[dict]:
    runs = []
    for case in cases:
        messages = [SystemMessage(content=system_prompt)] + to_messages(case["history"])
        for attempt in range(1, repeat + 1):
            record = {"case_id": case["id"], "category": case["category"], "attempt": attempt}
            started = time.perf_counter()
            try:
                reply = llm.invoke(
                    messages,
                    config={"run_name": f"eval:{case['id']}", "tags": ["eval", case["category"]],
                            "metadata": {"case_id": case["id"], "attempt": attempt}},
                )
                record["latency_s"] = round(time.perf_counter() - started, 3)
                calls = [{"name": c["name"], "args": c.get("args") or {}} for c in (getattr(reply, "tool_calls", None) or [])]
                record["tool_calls"] = calls
                record.update(score_case(case, calls))
            except Exception as exc:  # provider down / every key rate limited
                record.update(error=f"{type(exc).__name__}: {exc}"[:300], passed=False, tool_ok=False, args_ok=None)
            runs.append(record)
            status = "ERROR" if record.get("error") else ("pass" if record["passed"] else "FAIL")
            log(f"[{status:>5}] {case['id']} #{attempt}" + ("" if record.get("passed") or record.get("error") else f"  {record['failures']}"))
            if sleep:
                time.sleep(sleep)
    return runs


def update_readme(markdown: str, path: Path = README) -> bool:
    text = path.read_text(encoding="utf-8")
    if not MARKER.search(text):
        return False
    path.write_text(MARKER.sub(lambda m: f"{m.group(1)}\n{markdown}\n{m.group(3)}", text), encoding="utf-8")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--category")
    parser.add_argument("--case")
    parser.add_argument("--sleep", type=float, default=0.0, help="seconds between model calls")
    parser.add_argument("--out", default=str(ROOT / "results" / "latest.json"))
    parser.add_argument("--update-readme", action="store_true")
    args = parser.parse_args()

    # Imported here so `import evals.scoring` / the unit tests don't need API keys.
    import agent

    cases = load_cases()
    problems = validate_cases(cases, {t.name for t in agent.TOOLS})
    if problems:
        raise SystemExit("Dataset problems:\n  " + "\n  ".join(problems))

    if args.category:
        cases = [c for c in cases if c["category"] == args.category]
    if args.case:
        cases = [c for c in cases if c["id"] == args.case]
    if not cases:
        raise SystemExit("No cases matched.")

    candidates = agent._build_fallback_candidates()
    llm = agent.FallbackChatModel(candidates)
    chain = " > ".join(dict.fromkeys(f"{c['provider']}/{c['model']}" for c in candidates))

    runs = run_eval(llm, cases, agent.SYSTEM_PROMPT, repeat=args.repeat, sleep=args.sleep)
    summary = summarize(runs)
    meta = {"date": date.today().isoformat(), "cases": len(cases), "repeat": args.repeat, "models": chain}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta, "summary": summary, "runs": runs}, indent=2), encoding="utf-8")

    markdown = to_markdown(summary, meta)
    print("\n" + markdown + f"\n\nFull results: {out}")

    if args.update_readme:
        print("README updated." if update_readme(markdown) else "README has no EVAL_RESULTS markers - not updated.")


if __name__ == "__main__":
    main()