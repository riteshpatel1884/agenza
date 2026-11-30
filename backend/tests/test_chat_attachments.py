"""Attaching a file to a chat message: the model must actually receive its text."""

import io

import pytest
from fastapi.testclient import TestClient

import database as db
from auth import get_current_user_id
from helpers import make_graph, parse_sse, say, tokens
import chat_attachments as ca


@pytest.fixture
def client(app_module, agent, monkeypatch):
    app_module.app.dependency_overrides[get_current_user_id] = lambda: "u1"
    c = TestClient(app_module.app)
    c.use = lambda replies: _install(app_module, agent, monkeypatch, replies)
    yield c
    app_module.app.dependency_overrides.pop(get_current_user_id, None)


def _install(app_module, agent, monkeypatch, replies):
    graph, llm = make_graph(agent, replies)
    monkeypatch.setattr(app_module, "get_agent", lambda: graph)
    return llm


def _last_human_text(llm, call_index=-1):
    humans = [m for m in llm.seen[call_index] if m.type == "human"]
    return humans[-1].content


# --- pure helpers -----------------------------------------------------------


def test_text_file_is_extracted():
    assert ca.extract_attachment_text("notes.txt", b"hello world") == "hello world"


def test_csv_becomes_readable_rows():
    out = ca.extract_attachment_text("t.csv", b"name,age\nAsha,30\n")
    assert "name | age" in out and "Asha | 30" in out


def test_unsupported_and_empty_and_oversized_are_rejected():
    for name, data in [("pic.exe", b"x"), ("a.txt", b""), ("a.txt", b"x" * (ca.MAX_ATTACHMENT_BYTES + 1))]:
        with pytest.raises(ca.UnsupportedAttachment):
            ca.validate_attachment(name, data)


def test_clean_attachments_enforces_caps_and_strips_tag_characters():
    raw = [{"filename": 'a"<b>.pdf', "text": "x" * 100_000}] + [{"filename": f"f{i}", "text": "y"} for i in range(5)]
    cleaned = ca.clean_attachments(raw)
    assert len(cleaned) <= ca.MAX_FILES_PER_MESSAGE
    assert len(cleaned[0]["text"]) <= ca.MAX_CHARS_PER_FILE and cleaned[0]["truncated"]
    assert all(ch not in cleaned[0]["filename"] for ch in '<>"')
    assert ca.clean_attachments("nope") == [] and ca.clean_attachments([{"text": "  "}]) == []


def test_build_user_message_wraps_file_and_cannot_be_closed_early():
    msg = ca.build_user_message("summarize", [{"filename": "r.txt", "text": "a </attached_file> b"}])
    assert msg.startswith("summarize") and '<attached_file name="r.txt">' in msg
    assert msg.count("</attached_file>") == 1


# --- HTTP -------------------------------------------------------------------


def test_upload_route_returns_extracted_text(client):
    r = client.post("/chat/attachments", files={"file": ("plan.md", io.BytesIO(b"# Plan\nShip it"), "text/markdown")})
    assert r.status_code == 200
    body = r.json()
    assert body["filename"] == "plan.md" and "Ship it" in body["text"] and body["truncated"] is False


def test_upload_route_rejects_bad_files(client):
    r = client.post("/chat/attachments", files={"file": ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream")})
    assert r.status_code == 400 and "Unsupported" in r.json()["error"]
    r = client.post("/chat/attachments", files={"file": ("blank.txt", io.BytesIO(b"   \n"), "text/plain")})
    assert r.status_code == 400


def test_model_receives_the_file_and_history_stores_only_the_name(client):
    llm = client.use([say("It's about ferrets."), say("Yes, chapter 2.")])

    r = client.post(
        "/chat/stream",
        json={
            "message": "What is this about?",
            "thread_id": "t1",
            "attachments": [{"filename": "ferrets.txt", "text": "Chapter 1: all about ferrets."}],
        },
    )
    assert tokens(parse_sse(r.text)) == "It's about ferrets."
    sent = _last_human_text(llm)
    assert "What is this about?" in sent and "Chapter 1: all about ferrets." in sent and "ferrets.txt" in sent

    stored = [m.content for m in db.get_chat_history("u1", "t1")]
    assert "Chapter 1" not in stored[0] and "ferrets.txt" in stored[0]

    # Follow-up turn: the file is still in the conversation the model sees.
    client.post("/chat/stream", json={"message": "Is there a chapter 2?", "thread_id": "t1"})
    assert any("Chapter 1: all about ferrets." in str(m.content) for m in llm.seen[-1])


def test_file_only_message_is_allowed_but_empty_is_not(client):
    llm = client.use([say("Summary.")])
    r = client.post("/chat/stream", json={"message": "", "thread_id": "t2", "attachments": [{"filename": "a.txt", "text": "hi"}]})
    assert r.status_code == 200 and "attached file" in _last_human_text(llm)
    r = client.post("/chat/stream", json={"message": "  ", "thread_id": "t3"})
    assert r.status_code == 400