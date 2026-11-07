"""/chat/stream, /chat/pending and /chat/resume on the real app.py, with the real
LangGraph graph (in-memory checkpointer) behind them and a scripted model."""

import pytest
from fastapi.testclient import TestClient

import database as db
from auth import get_current_user_id
from helpers import call, make_graph, parse_sse, say, tokens
from job_search import JobSearchResult

EMAIL_CALL = call("send_email_to_me", {"subject": "Cover letter", "body": "Dear team, ..."})


@pytest.fixture
def outbox(agent, monkeypatch):
    sent = []
    monkeypatch.setattr(agent, "send_email", lambda to, subject, text_body, html_body=None, headers=None:
                        (sent.append({"to": to, "subject": subject, "body": text_body}) or (True, "ok")))
    return sent


@pytest.fixture
def chat(app_module, agent, monkeypatch):
    """Returns a helper: chat.use(replies) installs a scripted graph; chat.as_user(id) switches user."""
    state = {"user": "u1", "llm": None}
    app_module.app.dependency_overrides[get_current_user_id] = lambda: state["user"]
    client = TestClient(app_module.app)

    class Chat:
        def use(self, replies):
            graph, llm = make_graph(agent, replies)
            state["llm"] = llm
            monkeypatch.setattr(app_module, "get_agent", lambda: graph)
            return llm

        def as_user(self, user):
            state["user"] = user

        def send(self, message, thread="t1"):
            r = client.post("/chat/stream", json={"message": message, "thread_id": thread})
            return r, parse_sse(r.text)

        def resume(self, decision, thread="t1"):
            r = client.post("/chat/resume", json={"thread_id": thread, "decision": decision})
            return r, (parse_sse(r.text) if r.headers.get("content-type", "").startswith("text/event-stream") else None)

        def pending(self, thread="t1"):
            return client.get(f"/chat/pending/{thread}").json()["pending"]

    yield Chat()
    app_module.app.dependency_overrides.pop(get_current_user_id, None)


@pytest.fixture
def confirmed_user():
    db.upsert_digest_subscription("u1", to_email="me@example.com", send_time="09:00",
                                  timezone_name="UTC", max_jobs=10, enabled=True)
    db.confirm_digest_email("u1", "me@example.com")


def test_plain_answer_streams_and_is_saved(chat):
    chat.use([say("Hello there!")])
    r, events = chat.send("hi")
    assert r.status_code == 200 and tokens(events) == "Hello there!" and events[-1] == {"done": True}
    assert not any("approval" in e for e in events)
    assert [m.content for m in db.get_chat_history("u1", "t1")] == ["hi", "Hello there!"]


class TestApprovalOverHttp:
    def test_stream_pauses_and_sends_an_approval_event(self, chat, outbox, confirmed_user):
        chat.use([EMAIL_CALL, say("Sent!")])
        _, events = chat.send("email me the letter")

        approval = next(e["approval"] for e in events if "approval" in e)
        assert approval == {"type": "approve_email", "to": "me@example.com", "subject": "Cover letter", "body": "Dear team, ..."}
        assert events[-1] == {"done": True} and outbox == []
        assert chat.pending() == approval  # the UI can restore the card after a reload

    def test_approve_streams_the_rest_and_sends_once(self, chat, outbox, confirmed_user):
        chat.use([EMAIL_CALL, say("It's in your inbox.")])
        chat.send("email me the letter")

        r, events = chat.resume({"action": "approve", "to": "me@example.com"})
        assert r.status_code == 200 and tokens(events) == "It's in your inbox." and events[-1] == {"done": True}
        assert len(outbox) == 1 and outbox[0]["to"] == "me@example.com"
        assert chat.pending() is None
        assert db.get_chat_history("u1", "t1")[-1].content == "It's in your inbox."

    def test_edit_and_reject(self, chat, outbox, confirmed_user):
        chat.use([EMAIL_CALL, say("done"), call("send_email_to_me", {"subject": "s2", "body": "b2"}, "c2"), say("cancelled")])
        chat.send("email me")
        chat.resume({"action": "edit", "to": "me@example.com", "subject": "Mine", "body": "My words"})
        assert outbox[0]["subject"] == "Mine" and outbox[0]["body"].startswith("My words")

        chat.send("another one")
        chat.resume({"action": "reject"})
        assert len(outbox) == 1 and chat.pending() is None

    def test_a_new_message_is_refused_while_an_email_awaits_approval(self, chat, outbox, confirmed_user):
        llm = chat.use([EMAIL_CALL, say("Sent!")])
        chat.send("email me the letter")
        calls_before = len(llm.seen)

        _, events = chat.send("actually, what's the weather?")
        assert any("waiting for your approval" in e.get("error", "") for e in events)
        assert any("approval" in e for e in events)  # card re-sent so the UI can show it again
        assert len(llm.seen) == calls_before          # the model was NOT called
        assert chat.pending() is not None             # still waiting

    def test_resume_with_nothing_pending_is_a_409(self, chat, outbox, confirmed_user):
        chat.use([say("hi")])
        chat.send("hi")
        r, _ = chat.resume({"action": "approve", "to": "me@example.com"})
        assert r.status_code == 409 and outbox == []

    @pytest.mark.parametrize("decision", [None, {}, "approve", 5, [], {"action": "yolo"}, {"action": ""}, {"to": "x@y.z"}])
    def test_invalid_decisions_are_400_and_never_reach_the_graph(self, chat, outbox, confirmed_user, decision):
        chat.use([EMAIL_CALL, say("x")])
        chat.send("email me")
        r, _ = chat.resume(decision)
        assert r.status_code == 400 and outbox == [] and chat.pending() is not None

    def test_missing_thread_id_is_400(self, chat, app_module):
        chat.use([say("x")])
        r = TestClient(app_module.app).post("/chat/resume", json={"decision": {"action": "reject"}})
        assert r.status_code == 400

    def test_another_user_cannot_see_or_resume_it(self, chat, outbox, confirmed_user):
        chat.use([EMAIL_CALL, say("Sent!")])
        chat.send("email me the letter")

        chat.as_user("mallory")
        assert chat.pending() is None
        r, _ = chat.resume({"action": "approve", "to": "me@example.com"})
        assert r.status_code == 409 and outbox == []

        chat.as_user("u1")
        assert chat.pending() is not None  # untouched for the real owner

    def test_oversized_edit_is_truncated_not_trusted(self, chat, outbox, confirmed_user):
        chat.use([EMAIL_CALL, say("ok")])
        chat.send("email me")
        chat.resume({"action": "edit", "to": "me@example.com", "subject": "s" * 5000, "body": "b" * 99999})
        assert len(outbox[0]["subject"]) <= 200 and len(outbox[0]["body"]) < 10100


def test_job_results_and_saved_job_events_reach_the_browser(chat, agent, monkeypatch):
    jobs = [{"title": "Python Dev", "company": "Stripe", "location": "X", "url": "https://j/1",
             "description": "Python", "relevance_score": 90, "source": "Adzuna"}]
    monkeypatch.setattr(agent, "run_job_search",
                        lambda *a, **k: JobSearchResult(jobs=jobs, total_count=1, role="Python", location=""))

    chat.use([call("search_jobs", {}, "c1"), say("Found one."), call("save_job", {"job_ref": "1"}, "c2"), say("Saved.")])

    _, events = chat.send("find python jobs")
    jobs_event = next(e for e in events if "jobs" in e)
    assert jobs_event["jobs"][0]["company"] == "Stripe" and jobs_event["count"] == 1

    _, events = chat.send("save the first one")
    saved = next(e["saved_job"] for e in events if "saved_job" in e)
    assert saved["job_id"] == "https://j/1" and tokens(events) == "Saved."
    assert [j.job_id for j in db.list_saved_jobs("u1")] == ["https://j/1"]


def test_agent_config_carries_user_id_and_langsmith_metadata_without_raw_ids(app_module):
    cfg = app_module.build_agent_config("user_secret_123", "thread-abc")
    assert cfg["configurable"]["user_id"] == "user_secret_123" and cfg["configurable"]["thread_id"] == "user_secret_123:thread-abc"
    assert cfg["tags"] == ["agenza", "chat"] and cfg["run_name"] == "agenza-chat"
    flat = str(cfg["metadata"])
    assert "user_secret_123" not in flat and "thread-abc" not in flat and len(cfg["metadata"]["user"]) == 12


def test_unexpected_errors_are_not_leaked_to_the_client(chat, agent, app_module, monkeypatch):
    class Boom:
        def invoke(self, *a, **k):
            raise RuntimeError("org_id=secret-123 billing link https://internal")
    from langgraph.checkpoint.memory import InMemorySaver
    monkeypatch.setattr(app_module, "get_agent", lambda: agent.build_graph(Boom(), InMemorySaver()))
    _, events = chat.send("hi")
    assert "secret-123" not in str(events) and any("Something went wrong" in e.get("error", "") for e in events)