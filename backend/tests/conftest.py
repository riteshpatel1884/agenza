"""Test setup: a throwaway SQLite database and fake SMTP/secret settings.

Environment variables are set BEFORE any app module is imported, because
database.py reads DATABASE_URL at import time.
"""

import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="agenza-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["DIGEST_SECRET"] = "test-secret-test-secret-test-secret"
os.environ["SMTP_HOST"] = "smtp.test.local"
os.environ["SMTP_USER"] = "digest@test.local"
os.environ["SMTP_PASSWORD"] = "not-a-real-password"
os.environ["PUBLIC_API_URL"] = "https://api.test.local"
os.environ["FRONTEND_URL"] = "https://app.test.local"
os.environ["DIGEST_AI_BLURBS"] = "0"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

import database  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    database.Base.metadata.drop_all(bind=database.engine)
    database.Base.metadata.create_all(bind=database.engine)
    yield


@pytest.fixture
def outbox(monkeypatch):
    """Captures every email instead of sending it."""
    sent = []

    def fake_send_email(to, subject, text_body, html_body=None, headers=None):
        sent.append({"to": to, "subject": subject, "text": text_body, "html": html_body, "headers": headers or {}})
        return True, f"Email sent to {to}."

    import digest

    monkeypatch.setattr(digest, "send_email", fake_send_email)
    return sent


@pytest.fixture(scope="session")
def agent():
    """The real agent.py. Only its module-level Postgres connection pool is
    neutralised (no server in the tests); everything else is the real thing."""
    import importlib

    import psycopg_pool

    real_init = psycopg_pool.ConnectionPool.__init__
    psycopg_pool.ConnectionPool.__init__ = lambda self, *a, **k: None
    try:
        sys.modules.pop("agent", None)
        mod = importlib.import_module("agent")
    finally:
        psycopg_pool.ConnectionPool.__init__ = real_init
    return mod


@pytest.fixture(scope="session")
def app_module(agent):
    """The real FastAPI app (imports the already-loaded agent)."""
    import app as app_mod

    return app_mod