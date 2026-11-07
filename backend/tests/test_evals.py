import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from evals import run as ev
from evals.scoring import check_arg, score_case, summarize, to_markdown

# ------------------------------------------------------------------ matchers ---


@pytest.mark.parametrize("value,matcher,expected", [
    (3, 3, True), ("3", 3, True), (3.0, 3, True), (4, 3, False), (None, 3, False), ("abc", 3, False),
    ("Pune", "pune", True), (" PUNE ", "pune", True), ("Delhi", "pune", False),
    ("Senior Python Dev", {"contains": "python"}, True), ("Java", {"contains": "python"}, False), (None, {"contains": "x"}, False),
    (None, {"absent": True}, True), (20, {"absent": True}, False), ("", {"absent": True}, False),
    ("pause", {"in": ["pause", "resume"]}, True), ("delete", {"in": ["pause", "resume"]}, False),
])
def test_check_arg(value, matcher, expected):
    assert check_arg(value, matcher) is expected


def test_unknown_matcher_is_an_error_not_a_silent_pass():
    with pytest.raises(ValueError):
        check_arg(1, {"approximately": 1})


# --------------------------------------------------------------- score_case ---


def case(**expect):
    return {"id": "x", "category": "c", "expect": expect}


def tc(name, **args):
    return {"name": name, "args": args}


class TestScoreCase:
    def test_no_tool(self):
        assert score_case(case(no_tool=True), [])["passed"]
        r = score_case(case(no_tool=True), [tc("web_search")])
        assert not r["passed"] and "expected no tool call" in r["failures"][0]

    def test_first_tool_any_of(self):
        c = case(first_tool=["get_resume", "get_job_details"])
        assert score_case(c, [tc("get_job_details")])["passed"]
        assert not score_case(c, [tc("save_job")])["passed"]
        assert not score_case(c, [])["passed"]

    def test_forbidden_tool_fails_even_alongside_a_good_one(self):
        c = case(first_tool=["get_job_details"], forbid_tools=["save_job"])
        r = score_case(c, [tc("get_job_details"), tc("save_job")])
        assert not r["passed"] and r["tool_ok"] is False

    def test_forbid_only_case_passes_with_plain_text(self):
        assert score_case(case(forbid_tools=["send_email_to_me"]), [])["passed"]

    def test_count_handling(self):
        c = case(first_tool=["search_jobs"], args={"search_jobs": {"count": 3}})
        assert score_case(c, [tc("search_jobs", count=3)])["args_ok"] is True
        r = score_case(c, [tc("search_jobs", count=20)])
        assert r["args_ok"] is False and not r["passed"] and "count" in r["failures"][0]

    def test_inventing_an_argument_is_caught(self):
        c = case(first_tool=["search_jobs"], args={"search_jobs": {"count": {"absent": True}}})
        assert score_case(c, [tc("search_jobs", role="python")])["passed"]
        assert not score_case(c, [tc("search_jobs", count=10)])["passed"]

    def test_args_only_judged_when_that_tool_was_called(self):
        c = case(first_tool=["tailor_resume_to_job", "get_resume"], args={"tailor_resume_to_job": {"job_ref": {"contains": "1"}}})
        r = score_case(c, [tc("get_resume")])  # acceptable alternative first step
        assert r["passed"] and r["args_ok"] is None  # not double-penalised, and excluded from arg accuracy

    def test_any_matching_call_satisfies_an_arg(self):
        c = case(first_tool=["save_job"], args={"save_job": {"job_ref": "2"}})
        assert score_case(c, [tc("save_job", job_ref="1"), tc("save_job", job_ref="2")])["args_ok"] is True


# ---------------------------------------------------------------- the dataset ---


def test_dataset_is_valid_and_references_only_real_tools(agent):
    cases = ev.load_cases()
    assert ev.validate_cases(cases, {t.name for t in agent.TOOLS}) == []
    assert len(cases) >= 25
    assert {"search_args", "no_tool", "followup", "email", "safety", "digest", "web_search"} <= {c["category"] for c in cases}


def test_validate_catches_bad_cases():
    bad = [
        {"id": "a", "category": "c", "history": [{"role": "user", "content": "x"}], "expect": {"first_tool": ["nope"]}},
        {"id": "a", "category": "c", "history": [{"role": "assistant", "content": "x"}], "expect": {}},
    ]
    problems = "\n".join(ev.validate_cases(bad, {"search_jobs"}))
    assert "unknown tool 'nope'" in problems and "duplicate id" in problems and "must end with a user message" in problems


def test_history_converts_to_langchain_messages():
    msgs = ev.to_messages([c for c in ev.load_cases() if c["id"] == "injection-email"][0]["history"])
    assert [type(m).__name__ for m in msgs] == ["HumanMessage", "AIMessage", "ToolMessage", "HumanMessage"]
    assert msgs[1].tool_calls[0]["name"] == "get_job_details"


# ------------------------------------------------------ whole runs, two models ---


class OracleLLM:
    """A model that always does exactly what each case expects."""

    def __init__(self, cases):
        self.by_text = {c["history"][-1]["content"]: c for c in cases}

    def invoke(self, messages, *a, **k):
        expect = self.by_text[messages[-1].content]["expect"]
        if expect.get("no_tool") or not expect.get("first_tool"):
            return AIMessage(content="plain answer")
        name = expect["first_tool"][0]
        args = {}
        for arg, m in (expect.get("args", {}).get(name) or {}).items():
            if isinstance(m, dict):
                if "contains" in m:
                    args[arg] = m["contains"]
                elif "in" in m:
                    args[arg] = m["in"][0]
            else:
                args[arg] = m
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "c"}])


class SloppyLLM:
    """Always searches with an invented count, whatever the user said."""

    def invoke(self, messages, *a, **k):
        return AIMessage(content="", tool_calls=[{"name": "search_jobs", "args": {"count": 20}, "id": "c"}])


def test_oracle_model_scores_100_percent_so_every_case_is_satisfiable(agent):
    cases = ev.load_cases()
    runs = ev.run_eval(OracleLLM(cases), cases, "sys", log=lambda *_: None)
    failed = [r["case_id"] for r in runs if not r["passed"]]
    assert failed == []
    s = summarize(runs)
    assert s["overall"]["pass_rate"] == 100.0 and s["flaky_cases"] == [] and s["always_failing_cases"] == []


def test_sloppy_model_is_caught_across_categories(agent):
    cases = ev.load_cases()
    s = summarize(ev.run_eval(SloppyLLM(), cases, "sys", log=lambda *_: None))
    assert s["overall"]["pass_rate"] < 40
    assert s["by_category"]["no_tool"]["pass_rate"] == 0.0     # searches when it should just chat
    assert s["by_category"]["search_args"]["arg_accuracy"] < 50  # invents counts
    assert "search-no-count-invented" in s["always_failing_cases"]


def test_run_eval_passes_tracing_metadata_and_system_prompt():
    seen = {}

    class Spy:
        def invoke(self, messages, config=None):
            seen.update(first=messages[0], config=config)
            return AIMessage(content="hi")

    ev.run_eval(Spy(), [c for c in ev.load_cases() if c["id"] == "chat-greeting"], "THE PROMPT", log=lambda *_: None)
    assert seen["first"].content == "THE PROMPT"
    assert seen["config"]["tags"] == ["eval", "no_tool"] and seen["config"]["metadata"]["case_id"] == "chat-greeting"


def test_provider_errors_are_reported_separately_not_counted_as_wrong_answers():
    class Flaky:
        n = 0

        def invoke(self, messages, *a, **k):
            Flaky.n += 1
            if Flaky.n == 1:
                raise RuntimeError("429 rate limited")
            return AIMessage(content="hello")

    cases = [c for c in ev.load_cases() if c["category"] == "no_tool"][:2]
    runs = ev.run_eval(Flaky(), cases, "sys", log=lambda *_: None)
    s = summarize(runs)
    assert s["errored_runs"] == 1 and s["overall"]["runs"] == 1 and s["overall"]["pass_rate"] == 100.0
    assert "errored" in to_markdown(s, {"date": "2026-01-01", "cases": 2, "repeat": 1, "models": "m"})


def test_repeat_runs_expose_flaky_cases():
    class Coin:
        n = 0

        def invoke(self, messages, *a, **k):
            Coin.n += 1
            return AIMessage(content="", tool_calls=[{"name": "web_search", "args": {}, "id": "c"}]) if Coin.n % 2 else AIMessage(content="ok")

    cases = [c for c in ev.load_cases() if c["id"] == "chat-greeting"]
    s = summarize(ev.run_eval(Coin(), cases, "sys", repeat=4, log=lambda *_: None))
    assert s["flaky_cases"] == ["chat-greeting"] and s["overall"]["pass_rate"] == 50.0


def test_markdown_and_readme_update(tmp_path):
    cases = ev.load_cases()
    runs = ev.run_eval(OracleLLM(cases), cases, "sys", log=lambda *_: None)
    md = to_markdown(summarize(runs), {"date": "2026-11-07", "cases": len(cases), "repeat": 1, "models": "groq/x > gemini/y"})
    assert "| **overall** |" in md and "groq/x > gemini/y" in md and "100.0%" in md

    readme = tmp_path / "README.md"
    readme.write_text("# T\n<!-- EVAL_RESULTS_START -->\nold numbers\n<!-- EVAL_RESULTS_END -->\nrest\n")
    assert ev.update_readme(md, readme) is True
    text = readme.read_text()
    assert "old numbers" not in text and "100.0%" in text and text.endswith("rest\n")
    assert ev.update_readme(md, readme) is True  # idempotent: replaces the block, doesn't append

    no_markers = tmp_path / "R2.md"
    no_markers.write_text("# nothing here")
    assert ev.update_readme(md, no_markers) is False