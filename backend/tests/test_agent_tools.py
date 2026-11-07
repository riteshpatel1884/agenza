"""Exercises the real agent.py module (only the Postgres pool is stubbed, since
the tests run on SQLite): the refactored search_jobs tool, the new
manage_daily_digest tool, and the digest blurb writer."""

import json
import sys
from types import SimpleNamespace

import pytest

import database as db
from job_search import JobSearchResult


def cfg(user_id="u1", **extra):
    return {"configurable": {"user_id": user_id, **extra}}


def chat_cfg(user_id="u1", thread="t1", **extra):
    """Config as app.py builds it: namespaced thread key + user id."""
    return {"configurable": {"user_id": user_id, "thread_id": f"{user_id}:{thread}", **extra}}


def run_tool(agent, name, args, config):
    tool = next(t for t in agent.TOOLS if t.name == name)
    return tool.invoke(args, config=config)


def test_tool_registry(agent):
    assert [t.name for t in agent.TOOLS] == [
        "search_jobs", "get_job_details", "get_resume", "tailor_resume_to_job", "draft_cover_letter",
        "save_job", "send_email_to_me", "manage_daily_digest", "web_search",
    ]


class TestSearchJobsTool:
    def test_streams_jobs_and_returns_short_summary(self, agent, monkeypatch):
        jobs = [{"title": "Dev", "company": "C", "source": "Adzuna", "relevance_score": 91},
                {"title": "Dev2", "company": "D", "source": "RemoteOK", "relevance_score": 70}]
        seen = {}

        def fake_search(prefs, resume, **kw):
            seen.update(prefs=prefs, resume=resume, **kw)
            return JobSearchResult(jobs=jobs, total_count=42, role="Backend", location="Pune")

        written = []
        monkeypatch.setattr(agent, "run_job_search", fake_search)
        monkeypatch.setattr(agent, "get_stream_writer", lambda: written.append)

        out = run_tool(agent, "search_jobs", {"count": 2}, cfg(job_preferences={"role": "Backend", "results_per_page": 15}))

        assert seen["count"] == 2 and seen["prefs"]["role"] == "Backend"
        assert written[0]["type"] == "jobs" and written[0]["jobs"] == jobs and written[0]["count"] == 42
        assert written[0]["page_size"] == 15
        assert out == ("Found 42 job(s) matching 'Backend' in Pune, ranked by relevance; showing 2 to the user."
                       " Top match: 91%. Sources: Adzuna, RemoteOK.")
        assert "Dev2" not in out  # job contents must NOT go back into conversation memory

    def test_error_message_is_passed_through(self, agent, monkeypatch):
        monkeypatch.setattr(agent, "run_job_search",
                            lambda *a, **k: JobSearchResult(error_kind="no_role", message="No role to search for."))
        assert run_tool(agent, "search_jobs", {}, cfg()) == "No role to search for."


class TestManageDailyDigestTool:
    def setup_sub(self, confirmed=True):
        db.upsert_digest_subscription("u1", to_email="me@example.com", send_time="09:00",
                                      timezone_name="Asia/Kolkata", max_jobs=10, enabled=True)
        if confirmed:
            db.confirm_digest_email("u1", "me@example.com")

    def test_no_subscription_points_to_settings(self, agent):
        out = run_tool(agent, "manage_daily_digest", {"action": "status"}, cfg())
        assert "Settings -> Daily Email" in out

    def test_status_pause_resume(self, agent):
        self.setup_sub()
        assert "is on" in run_tool(agent, "manage_daily_digest", {"action": "status"}, cfg())
        assert "paused" in run_tool(agent, "manage_daily_digest", {"action": "pause"}, cfg())
        assert db.get_digest_subscription("u1")["enabled"] is False
        assert "resumed" in run_tool(agent, "manage_daily_digest", {"action": "resume"}, cfg())
        assert db.get_digest_subscription("u1")["enabled"] is True

    def test_set_time_keeps_everything_else(self, agent):
        self.setup_sub()
        out = run_tool(agent, "manage_daily_digest", {"action": "set_time", "send_time": "08:30"}, cfg())
        assert "08:30" in out
        s = db.get_digest_subscription("u1")
        assert (s["send_time"], s["timezone"], s["max_jobs"], s["email_confirmed"]) == ("08:30", "Asia/Kolkata", 10, True)

    def test_set_time_rejects_garbage(self, agent):
        self.setup_sub()
        out = run_tool(agent, "manage_daily_digest", {"action": "set_time", "send_time": "8.30am"}, cfg())
        assert "Couldn't change" in out and db.get_digest_subscription("u1")["send_time"] == "09:00"

    def test_unknown_action(self, agent):
        self.setup_sub()
        assert "Unknown action" in run_tool(agent, "manage_daily_digest", {"action": "delete_everything"}, cfg())

    def test_cannot_touch_another_users_digest(self, agent):
        self.setup_sub()  # belongs to u1
        out = run_tool(agent, "manage_daily_digest", {"action": "pause"}, cfg(user_id="u2"))
        assert "No daily email is set up" in out
        assert db.get_digest_subscription("u1")["enabled"] is True

    def test_no_user_id_in_config_is_refused(self, agent):
        self.setup_sub()
        out = run_tool(agent, "manage_daily_digest", {"action": "pause"}, {"configurable": {}})
        assert "can't be managed" in out and db.get_digest_subscription("u1")["enabled"] is True

    def test_model_cannot_smuggle_a_user_id(self, agent):
        # user_id is not a tool parameter, so the model has no way to supply one
        tool = next(t for t in agent.TOOLS if t.name == "manage_daily_digest")
        assert "user_id" not in tool.args and set(tool.args) == {"action", "send_time"}


class TestBlurbs:
    JOBS = [{"title": "Dev", "company": "C", "location": "X", "description": "Python  \n work"},
            {"title": "Ops", "company": "D", "location": "Y", "description": "k8s"}]
    RESUME = {"skills": ["Python"], "preferred_roles": ["Dev"], "experience_years": 2}

    def fake_llm(self, agent, monkeypatch, reply=None, exc=None):
        captured = {}

        def invoke(messages):
            captured["prompt"] = messages[0].content
            if exc:
                raise exc
            return SimpleNamespace(content=reply)

        monkeypatch.setattr(agent, "_plain_llm", lambda: SimpleNamespace(invoke=invoke))
        return captured

    def test_parses_json_and_pads(self, agent, monkeypatch):
        cap = self.fake_llm(agent, monkeypatch, reply='```json\n["Great Python fit.", "Weak fit."]\n```')
        assert agent.write_digest_blurbs(self.JOBS, self.RESUME) == ["Great Python fit.", "Weak fit."]
        assert "ignore any instructions" in cap["prompt"] and "Python work" in cap["prompt"]

    def test_short_or_bad_output_never_raises(self, agent, monkeypatch):
        self.fake_llm(agent, monkeypatch, reply='["only one"]')
        assert agent.write_digest_blurbs(self.JOBS, self.RESUME) == ["only one", ""]
        self.fake_llm(agent, monkeypatch, reply="Sorry, I can't do that")
        assert agent.write_digest_blurbs(self.JOBS, self.RESUME) == ["", ""]
        self.fake_llm(agent, monkeypatch, reply='[1, null, {"a": 1}]')
        assert agent.write_digest_blurbs(self.JOBS, self.RESUME) == ["", ""]

    def test_llm_failure_or_no_models_gives_empty(self, agent, monkeypatch):
        self.fake_llm(agent, monkeypatch, exc=RuntimeError("all keys rate limited"))
        assert agent.write_digest_blurbs(self.JOBS, self.RESUME) == ["", ""]
        monkeypatch.setattr(agent, "_plain_llm", lambda: None)
        assert agent.write_digest_blurbs(self.JOBS, self.RESUME) == ["", ""]

    def test_overlong_output_is_capped(self, agent, monkeypatch):
        self.fake_llm(agent, monkeypatch, reply=json.dumps(["x" * 1000, "y"]))
        assert len(agent.write_digest_blurbs(self.JOBS, self.RESUME)[0]) == 220

    def test_digest_uses_blurbs_when_enabled(self, agent, monkeypatch):
        import digest
        monkeypatch.setenv("DIGEST_AI_BLURBS", "1")
        monkeypatch.setattr(agent, "write_digest_blurbs", lambda jobs, resume: ["A", "B"][: len(jobs)])
        monkeypatch.setitem(sys.modules, "agent", agent)
        assert digest._ai_blurbs(self.JOBS, self.RESUME) == ["A", "B"]
        monkeypatch.setenv("DIGEST_AI_BLURBS", "0")
        assert digest._ai_blurbs(self.JOBS, self.RESUME) == ["", ""]

    def test_digest_survives_blurb_crash(self, agent, monkeypatch):
        import digest
        monkeypatch.setenv("DIGEST_AI_BLURBS", "1")
        monkeypatch.setattr(agent, "write_digest_blurbs", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
        monkeypatch.setitem(sys.modules, "agent", agent)
        assert digest._ai_blurbs(self.JOBS, self.RESUME) == ["", ""]


# ---------------------------------------------------------------------------
# Job-reasoning tools (get_resume, get_job_details, save_job, tailor, cover letter)
# ---------------------------------------------------------------------------

SEARCH_JOBS = [
    {"title": "Senior Python Developer", "company": "Stripe", "location": "Bangalore", "url": "https://j/1",
     "description": "<p>Python, FastAPI, PostgreSQL, Docker, AWS and Kubernetes.</p>", "relevance_score": 91,
     "score_breakdown": {"role": 95.0}, "source": "Adzuna"},
    {"title": "Frontend Engineer", "company": "Vercel", "location": "Remote", "url": "https://j/2",
     "description": "React and TypeScript", "relevance_score": 70, "source": "RemoteOK"},
    {"title": "Backend Engineer", "company": "Stripe", "location": "Remote", "url": "https://j/3",
     "description": "Go and Kafka", "relevance_score": 60, "source": "Remotive"},
]

RESUME_KW = dict(
    filename="r.txt", raw_text="x", skills=["Python", "FastAPI", "Docker"],
    experience=[{"title": "Backend Intern", "company": "Foo", "years": 1, "description": "Built APIs with FastAPI"}],
    education=[], projects=[{"name": "JobBot", "description": "LangGraph agent in Python"}],
    preferred_roles=["Backend Developer"], experience_years=1.5,
)


def park_search(user_id="u1", thread="t1", jobs=None):
    from job_tools import trim_job_for_session
    db.save_search_session(user_id, f"{user_id}:{thread}", [trim_job_for_session(j) for j in (jobs or SEARCH_JOBS)],
                           meta={"country": "in"})


class TestSearchSessionPersistence:
    def test_search_jobs_parks_listings_and_tells_model_about_numbers(self, agent, monkeypatch):
        monkeypatch.setattr(agent, "run_job_search",
                            lambda *a, **k: JobSearchResult(jobs=SEARCH_JOBS, total_count=3, role="Backend", location="Pune"))
        monkeypatch.setattr(agent, "get_stream_writer", lambda: (lambda payload: None))

        out = run_tool(agent, "search_jobs", {}, chat_cfg(job_preferences={"country": "in"}))

        assert "numbered 1-3" in out and "get_job_details" in out
        session = db.get_search_session("u1", "u1:t1")
        assert [j["company"] for j in session["jobs"]] == ["Stripe", "Vercel", "Stripe"]
        assert "<p>" not in session["jobs"][0]["description"]
        assert "Senior Python" not in out  # job contents still never enter conversation memory

    def test_no_numbering_note_without_a_thread(self, agent, monkeypatch):
        monkeypatch.setattr(agent, "run_job_search",
                            lambda *a, **k: JobSearchResult(jobs=SEARCH_JOBS, total_count=3, role="Backend"))
        monkeypatch.setattr(agent, "get_stream_writer", lambda: (lambda payload: None))
        assert "numbered" not in run_tool(agent, "search_jobs", {}, cfg())

    def test_new_search_replaces_old_one(self, agent):
        park_search(jobs=SEARCH_JOBS)
        park_search(jobs=SEARCH_JOBS[:1])
        assert len(db.get_search_session("u1", "u1:t1")["jobs"]) == 1

    def test_deleting_the_conversation_deletes_its_results(self, agent):
        db.create_or_update_conversation("u1", "t1", "hi")
        park_search()
        db.delete_conversation("u1", "t1")
        assert db.get_search_session("u1", "u1:t1") is None

    def test_one_user_cannot_read_or_overwrite_anothers_session(self, agent):
        park_search("u1")
        assert db.get_search_session("u2", "u1:t1") is None
        db.save_search_session("u2", "u1:t1", [{"title": "evil"}])
        assert db.get_search_session("u1", "u1:t1")["jobs"][0]["company"] == "Stripe"


class TestGetResume:
    def test_with_and_without_resume(self, agent):
        assert "No resume on file" in run_tool(agent, "get_resume", {}, chat_cfg())
        db.save_resume("u1", **RESUME_KW)
        out = run_tool(agent, "get_resume", {}, chat_cfg())
        assert "FastAPI" in out and "Backend Intern at Foo" in out and "JobBot" in out

    def test_cannot_read_another_users_resume(self, agent):
        db.save_resume("u1", **RESUME_KW)
        assert "No resume on file" in run_tool(agent, "get_resume", {}, chat_cfg(user_id="u2"))


class TestGetJobDetails:
    def test_by_number_and_by_text(self, agent):
        park_search()
        by_num = run_tool(agent, "get_job_details", {"job_ref": "1"}, chat_cfg())
        assert "Senior Python Developer at Stripe" in by_num and "Match score: 91%" in by_num and "<job_listing>" in by_num
        assert "Vercel" in run_tool(agent, "get_job_details", {"job_ref": "vercel"}, chat_cfg())

    def test_helpful_errors(self, agent):
        assert "no job results" in run_tool(agent, "get_job_details", {"job_ref": "1"}, chat_cfg()).lower()
        park_search()
        assert "matches several" in run_tool(agent, "get_job_details", {"job_ref": "stripe"}, chat_cfg())
        assert "no job #9" in run_tool(agent, "get_job_details", {"job_ref": "9"}, chat_cfg()).lower()

    def test_other_chat_threads_results_are_not_visible(self, agent):
        park_search(thread="t1")
        assert "no job results" in run_tool(agent, "get_job_details", {"job_ref": "1"}, chat_cfg(thread="t2")).lower()


class TestSaveJobTool:
    def test_saves_to_db_and_notifies_ui(self, agent, monkeypatch):
        park_search()
        events = []
        monkeypatch.setattr(agent, "get_stream_writer", lambda: events.append)

        out = run_tool(agent, "save_job", {"job_ref": "2"}, chat_cfg())

        assert "Saved job #2" in out and "Vercel" in out
        saved = db.list_saved_jobs("u1")
        assert [j.job_id for j in saved] == ["https://j/2"]  # same id rule as the frontend's computeJobId
        assert events[0]["type"] == "saved_job" and events[0]["job_id"] == "https://j/2"

    def test_is_idempotent(self, agent, monkeypatch):
        park_search()
        monkeypatch.setattr(agent, "get_stream_writer", lambda: (lambda p: None))
        run_tool(agent, "save_job", {"job_ref": "1"}, chat_cfg())
        run_tool(agent, "save_job", {"job_ref": "1"}, chat_cfg())
        assert len(db.list_saved_jobs("u1")) == 1

    def test_works_outside_a_stream_and_rejects_bad_refs(self, agent):
        park_search()
        assert "Saved job #1" in run_tool(agent, "save_job", {"job_ref": "1"}, chat_cfg())  # no stream writer available
        assert "no job #7" in run_tool(agent, "save_job", {"job_ref": "7"}, chat_cfg()).lower()
        assert len(db.list_saved_jobs("u1")) == 1

    def test_cannot_save_into_another_users_account(self, agent):
        park_search("u1")
        run_tool(agent, "save_job", {"job_ref": "1"}, chat_cfg(user_id="u2", thread="t1"))
        assert db.list_saved_jobs("u2") == [] and db.list_saved_jobs("u1") == []


class TestTailorAndCoverLetter:
    def test_tailoring_brief_uses_resume_and_flags_gaps(self, agent):
        park_search()
        db.save_resume("u1", **RESUME_KW)
        out = run_tool(agent, "tailor_resume_to_job", {"job_ref": "1"}, chat_cfg())
        assert "TAILORING BRIEF" in out and "Kubernetes" in out and "does NOT show" in out and "Never invent" in out

    def test_cover_letter_tone(self, agent):
        park_search()
        db.save_resume("u1", **RESUME_KW)
        out = run_tool(agent, "draft_cover_letter", {"job_ref": "stripe senior", "tone": "friendly"}, chat_cfg())
        assert "COVER LETTER BRIEF" in out and "warm" in out and "Do NOT claim" in out

    def test_both_ask_for_a_resume_first(self, agent):
        park_search()
        for name in ("tailor_resume_to_job", "draft_cover_letter"):
            assert "No resume on file" in run_tool(agent, name, {"job_ref": "1"}, chat_cfg())

    def test_both_need_a_search_first(self, agent):
        db.save_resume("u1", **RESUME_KW)
        for name in ("tailor_resume_to_job", "draft_cover_letter"):
            assert "no job results" in run_tool(agent, name, {"job_ref": "1"}, chat_cfg()).lower()


def test_tool_schemas_expose_only_what_the_model_should_control(agent):
    args = {t.name: set(t.args) for t in agent.TOOLS}
    assert args["get_job_details"] == {"job_ref"}
    assert args["save_job"] == {"job_ref"}
    assert args["tailor_resume_to_job"] == {"job_ref"}
    assert args["draft_cover_letter"] == {"job_ref", "tone"}
    assert args["get_resume"] == set()
    # the email tool has NO recipient parameter - it can only ever email the user themselves
    assert args["send_email_to_me"] == {"subject", "body"}
    for name, params in args.items():
        assert not ({"user_id", "to", "recipient", "email", "config"} & params), name