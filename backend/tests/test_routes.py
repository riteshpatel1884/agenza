import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database as db
import digest
import digest_routes
from auth import get_current_user_id
from job_search import JobSearchResult
from signed_links import make_token

GOOD = {"to_email": "Me@Example.com", "send_time": "08:30", "timezone": "Asia/Kolkata", "max_jobs": 8, "enabled": True}


@pytest.fixture
def api(outbox):
    app = FastAPI()
    app.include_router(digest_routes.router)
    state = {"user": "u1"}
    app.dependency_overrides[get_current_user_id] = lambda: state["user"]
    client = TestClient(app)
    client.as_user = lambda u: state.__setitem__("user", u)
    return client


@pytest.fixture
def jobs(monkeypatch):
    jobs = [{"title": f"Dev {i}", "company": "C", "location": "X", "description": "", "url": f"https://j/{i}",
             "relevance_score": 80, "source": "Adzuna"} for i in range(4)]
    monkeypatch.setattr(digest, "run_job_search",
                        lambda *a, **k: JobSearchResult(jobs=jobs, total_count=4, role="Dev"))


def token_from(outbox, purpose_path):
    body = outbox[-1]["text"]
    return re.search(rf"{purpose_path}\?token=([\w\-\.]+)", body).group(1)


def confirm(api, outbox):
    token = token_from(outbox, "digest/confirm")
    assert api.post(f"/digest/confirm?token={token}").status_code == 200


class TestSettings:
    def test_unconfigured_state(self, api):
        r = api.get("/digest").json()
        assert r["configured"] is False and r["email_service_ready"] is True and r["has_job_preferences"] is False

    def test_save_normalizes_and_sends_confirmation(self, api, outbox):
        r = api.put("/digest", json=GOOD)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["to_email"] == "me@example.com" and body["email_confirmed"] is False
        assert body["confirmation_sent"] is True and len(outbox) == 1
        assert outbox[0]["to"] == "me@example.com" and "digest/confirm?token=" in outbox[0]["text"]

    @pytest.mark.parametrize("patch,fragment", [
        ({"to_email": "not-an-email"}, "valid email"),
        ({"to_email": "a@b.co, c@d.co"}, "valid email"),
        ({"to_email": "a@b.co\nBcc: x@y.z"}, "valid email"),
        ({"send_time": "25:00"}, "HH:MM"),
        ({"timezone": "Not/AZone"}, "timezone"),
        ({"max_jobs": 1}, "between"),
        ({"max_jobs": 99}, "between"),
        ({"max_jobs": "lots"}, "number"),
    ])
    def test_validation(self, api, outbox, patch, fragment):
        r = api.put("/digest", json={**GOOD, **patch})
        assert r.status_code == 400 and fragment in r.json()["error"]
        assert outbox == []

    def test_confirmation_email_is_throttled_for_same_address(self, api, outbox):
        api.put("/digest", json=GOOD)
        r = api.put("/digest", json={**GOOD, "send_time": "10:00"})
        assert r.json()["confirmation_sent"] is False and len(outbox) == 1
        assert api.post("/digest/resend-confirmation").status_code == 429

    def test_changing_address_sends_a_new_confirmation_immediately(self, api, outbox):
        api.put("/digest", json=GOOD)
        r = api.put("/digest", json={**GOOD, "to_email": "other@example.com"})
        assert r.json()["confirmation_sent"] is True and outbox[-1]["to"] == "other@example.com"

    def test_users_cannot_see_each_others_settings(self, api, outbox):
        api.put("/digest", json=GOOD)
        api.as_user("u2")
        assert api.get("/digest").json()["configured"] is False
        assert api.post("/digest/test").status_code == 404

    def test_delete(self, api, outbox):
        api.put("/digest", json=GOOD)
        assert api.delete("/digest").json()["configured"] is False
        assert api.get("/digest").json()["configured"] is False

    def test_503_when_email_not_configured(self, api, monkeypatch):
        monkeypatch.setattr(digest_routes, "email_configured", lambda: False)
        assert api.put("/digest", json=GOOD).status_code == 503
        assert api.get("/digest").json()["email_service_ready"] is False


class TestConfirmFlow:
    def test_get_never_confirms_post_does(self, api, outbox):
        api.put("/digest", json=GOOD)
        token = token_from(outbox, "digest/confirm")

        page = api.get(f"/digest/confirm?token={token}")
        assert page.status_code == 200 and "<form" in page.text
        assert api.get("/digest").json()["email_confirmed"] is False  # prefetchers can't confirm

        done = api.post(f"/digest/confirm?token={token}")
        assert done.status_code == 200 and "confirmed" in done.text.lower()
        assert api.get("/digest").json()["email_confirmed"] is True

    def test_old_link_cannot_confirm_a_replaced_address(self, api, outbox):
        api.put("/digest", json=GOOD)
        old = token_from(outbox, "digest/confirm")
        api.put("/digest", json={**GOOD, "to_email": "other@example.com"})
        assert api.post(f"/digest/confirm?token={old}").status_code == 400
        assert api.get("/digest").json()["email_confirmed"] is False

    @pytest.mark.parametrize("path", ["/digest/confirm", "/digest/unsubscribe"])
    @pytest.mark.parametrize("token", ["", "garbage", "a.b"])
    def test_bad_tokens(self, api, path, token):
        assert api.get(f"{path}?token={token}").status_code == 400
        assert api.post(f"{path}?token={token}").status_code == 400

    def test_confirm_token_cannot_be_used_to_unsubscribe(self, api, outbox):
        api.put("/digest", json=GOOD)
        t = token_from(outbox, "digest/confirm")
        assert api.get(f"/digest/unsubscribe?token={t}").status_code == 400


class TestTestSend:
    def test_requires_confirmed_address(self, api, outbox, jobs):
        api.put("/digest", json=GOOD)
        r = api.post("/digest/test")
        assert r.status_code == 400 and "Confirm" in r.json()["error"]

    def test_sends_then_throttles(self, api, outbox, jobs):
        api.put("/digest", json=GOOD)
        confirm(api, outbox)
        outbox.clear()

        r = api.post("/digest/test")
        assert r.status_code == 200 and r.json() == {"sent": True, "jobs": 4}
        assert outbox[0]["subject"].startswith("[Test]")

        again = api.post("/digest/test")
        assert again.status_code == 429 and "minute" in again.json()["error"]
        assert len(outbox) == 1

    def test_reports_when_nothing_to_send(self, api, outbox, monkeypatch):
        api.put("/digest", json=GOOD)
        confirm(api, outbox)
        monkeypatch.setattr(digest, "run_job_search",
                            lambda *a, **k: JobSearchResult(error_kind="no_role", message="x"))
        r = api.post("/digest/test")
        assert r.status_code == 422 and "Settings" in r.json()["error"]


class TestUnsubscribe:
    def test_link_in_email_pauses_digest(self, api, outbox, jobs):
        api.put("/digest", json=GOOD)
        confirm(api, outbox)
        outbox.clear()
        api.post("/digest/test")
        link_token = token_from(outbox, "digest/unsubscribe")

        assert api.get(f"/digest/unsubscribe?token={link_token}").status_code == 200
        assert api.get("/digest").json()["enabled"] is False

    def test_one_click_post_for_mail_apps(self, api, outbox):
        api.put("/digest", json=GOOD)
        t = make_token("unsub", "u1", "me@example.com")
        assert api.post(f"/digest/unsubscribe?token={t}", data="List-Unsubscribe=One-Click").status_code == 200
        assert api.get("/digest").json()["enabled"] is False

    def test_token_for_old_address_does_nothing(self, api, outbox):
        api.put("/digest", json=GOOD)
        stale = make_token("unsub", "u1", "someone-else@example.com")
        api.get(f"/digest/unsubscribe?token={stale}")
        assert api.get("/digest").json()["enabled"] is True