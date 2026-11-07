import re
import threading
from datetime import datetime, timedelta, timezone

import pytest

import database as db
import digest
from job_search import JobSearchResult
from signed_links import InvalidToken, make_token, read_token

UTC = timezone.utc


def sub_dict(**over):
    base = {
        "id": 1, "user_id": "u1", "to_email": "me@example.com", "email_confirmed": True,
        "enabled": True, "send_time": "09:00", "timezone": "Asia/Kolkata", "max_jobs": 10,
        "last_sent_on": None, "sent_job_ids": [],
    }
    base.update(over)
    return base


def make_sub(user_id="u1", email="me@example.com", confirmed=True, **over):
    s = db.upsert_digest_subscription(
        user_id, to_email=email, send_time=over.pop("send_time", "09:00"),
        timezone_name=over.pop("tz", "Asia/Kolkata"), max_jobs=over.pop("max_jobs", 10), enabled=True,
    )
    if confirmed:
        db.confirm_digest_email(user_id, email)
    return db.get_digest_subscription(user_id)


def job(i, **over):
    j = {"title": f"Backend Dev {i}", "company": f"Co{i}", "location": "Bangalore",
         "description": "Python FastAPI and Docker role", "url": f"https://jobs.example/{i}",
         "relevance_score": 90 - i, "source": "Adzuna", "salary_min": 600000, "salary_max": 900000}
    j.update(over)
    return j


# ---------------------------------------------------------------- is_due ---

class TestIsDue:
    def test_not_due_before_local_time(self):
        # 08:59 in Kolkata (UTC+5:30) == 03:29 UTC
        due, local_date = digest.is_due(sub_dict(), datetime(2026, 11, 6, 3, 29, tzinfo=UTC))
        assert not due and local_date == "2026-11-06"

    def test_due_exactly_at_local_time(self):
        due, _ = digest.is_due(sub_dict(), datetime(2026, 11, 6, 3, 30, tzinfo=UTC))
        assert due

    def test_not_due_when_too_late(self):
        # 9:00 IST + 6h01m
        due, _ = digest.is_due(sub_dict(), datetime(2026, 11, 6, 9, 31, tzinfo=UTC))
        assert not due

    def test_still_due_within_grace_window(self):
        due, _ = digest.is_due(sub_dict(), datetime(2026, 11, 6, 9, 29, tzinfo=UTC))
        assert due

    def test_not_due_if_already_sent_today(self):
        due, _ = digest.is_due(sub_dict(last_sent_on="2026-11-06"), datetime(2026, 11, 6, 4, 0, tzinfo=UTC))
        assert not due

    def test_due_again_next_local_day(self):
        due, local_date = digest.is_due(sub_dict(last_sent_on="2026-11-06"), datetime(2026, 11, 7, 4, 0, tzinfo=UTC))
        assert due and local_date == "2026-11-07"

    def test_local_date_follows_user_timezone_not_server(self):
        # 20:00 UTC on Nov 6 is already Nov 7 (01:30) in Kolkata
        _, local_date = digest.is_due(sub_dict(send_time="01:00"), datetime(2026, 11, 6, 20, 0, tzinfo=UTC))
        assert local_date == "2026-11-07"

    def test_two_timezones_same_instant(self):
        now = datetime(2026, 11, 6, 14, 0, tzinfo=UTC)  # 09:00 New York (EST), 19:30 Kolkata
        ny = sub_dict(timezone="America/New_York")
        assert digest.is_due(ny, now)[0]
        assert not digest.is_due(sub_dict(), now)[0]

    def test_naive_datetime_treated_as_utc(self):
        assert digest.is_due(sub_dict(), datetime(2026, 11, 6, 3, 30))[0]

    def test_bad_time_never_due(self):
        assert not digest.is_due(sub_dict(send_time="nope"), datetime(2026, 11, 6, 12, 0, tzinfo=UTC))[0]

    def test_bad_timezone_falls_back_to_utc(self):
        assert digest.is_due(sub_dict(timezone="Mars/Olympus", send_time="03:30"), datetime(2026, 11, 6, 3, 30, tzinfo=UTC))[0]


# ------------------------------------------------------------- small utils ---

def test_job_id_matches_frontend_rule():
    assert digest.compute_job_id({"url": " https://x.com/1 "}) == "https://x.com/1"
    assert digest.compute_job_id({"title": " Dev ", "company": "ACME", "location": "Pune"}) == "dev::acme::pune"


def test_parse_send_time():
    assert digest.parse_send_time("09:05") == (9, 5)
    for bad in ("9:05", "24:00", "12:60", "", "ab:cd"):
        with pytest.raises(ValueError):
            digest.parse_send_time(bad)


def test_matched_skills_respects_word_boundaries():
    resume = {"skills": ["Java", "C++", "Python", "Go"]}
    j = {"title": "JavaScript dev", "description": "We use C++ and python daily, also Django"}
    assert digest.matched_skills(j, resume) == ["C++", "Python"]  # not Java (in JavaScript), not Go (in Django)


class TestTokens:
    def test_roundtrip(self):
        t = make_token("confirm", "u1", "a@b.co")
        p = read_token(t, "confirm")
        assert p["u"] == "u1" and p["e"] == "a@b.co"

    def test_wrong_purpose(self):
        with pytest.raises(InvalidToken):
            read_token(make_token("confirm", "u1", "a@b.co"), "unsub")

    def test_tampered_payload(self):
        body, sig = make_token("unsub", "u1", "a@b.co").split(".")
        forged = make_token("unsub", "u2", "a@b.co").split(".")[0]
        with pytest.raises(InvalidToken):
            read_token(f"{forged}.{sig}", "unsub")

    def test_expired(self):
        with pytest.raises(InvalidToken):
            read_token(make_token("confirm", "u1", "a@b.co", ttl_seconds=-5), "confirm")

    def test_garbage(self):
        for bad in ("", "abc", "a.b", "....", "e30.e30"):
            with pytest.raises(InvalidToken):
                read_token(bad, "confirm")


# ------------------------------------------------------------ claim / DB ---

class TestClaim:
    NOW = datetime(2026, 11, 6, 4, 0)

    def test_only_one_claim_while_locked(self):
        s = make_sub()
        assert db.claim_digest_send(s["id"], "2026-11-06", self.NOW)
        assert not db.claim_digest_send(s["id"], "2026-11-06", self.NOW + timedelta(minutes=1))

    def test_retries_after_lock_expires_up_to_three_attempts(self):
        s = make_sub()
        t = self.NOW
        results = []
        for _ in range(5):
            results.append(db.claim_digest_send(s["id"], "2026-11-06", t))
            t += timedelta(minutes=11)  # lock is 10 min
        assert results == [True, True, True, False, False]

    def test_no_claim_after_completed(self):
        s = make_sub()
        assert db.claim_digest_send(s["id"], "2026-11-06", self.NOW)
        db.finish_digest_send(s["id"], local_date="2026-11-06", status="Sent 3 jobs", completed=True)
        assert not db.claim_digest_send(s["id"], "2026-11-06", self.NOW + timedelta(hours=1))

    def test_new_local_day_resets_attempts(self):
        s = make_sub()
        for i in range(3):
            assert db.claim_digest_send(s["id"], "2026-11-06", self.NOW + timedelta(minutes=11 * i))
        assert db.claim_digest_send(s["id"], "2026-11-07", self.NOW + timedelta(days=1))

    def test_unconfirmed_or_disabled_cannot_be_claimed(self):
        s = make_sub(confirmed=False)
        assert not db.claim_digest_send(s["id"], "2026-11-06", self.NOW)
        db.confirm_digest_email("u1", "me@example.com")
        db.set_digest_enabled("u1", False)
        assert not db.claim_digest_send(s["id"], "2026-11-06", self.NOW)

    def test_concurrent_claims_have_exactly_one_winner(self):
        s = make_sub()
        wins, barrier = [], threading.Barrier(8)

        def worker():
            barrier.wait()
            wins.append(db.claim_digest_send(s["id"], "2026-11-06", self.NOW))

        threads = [threading.Thread(target=worker) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert wins.count(True) == 1


def test_finish_merges_and_caps_sent_ids():
    s = make_sub()
    db.finish_digest_send(s["id"], local_date="d1", status="ok", completed=True, new_job_ids=["a", "b"])
    db.finish_digest_send(s["id"], local_date="d2", status="ok", completed=True, new_job_ids=["c", "a"])
    assert db.get_digest_subscription("u1")["sent_job_ids"] == ["c", "a", "b"]
    db.finish_digest_send(s["id"], local_date="d3", status="ok", completed=True,
                          new_job_ids=[f"x{i}" for i in range(db.MAX_SENT_IDS_REMEMBERED + 50)])
    assert len(db.get_digest_subscription("u1")["sent_job_ids"]) == db.MAX_SENT_IDS_REMEMBERED


def test_failed_run_keeps_lock_and_does_not_complete():
    s = make_sub()
    db.claim_digest_send(s["id"], "2026-11-06", datetime(2026, 11, 6, 4, 0))
    db.finish_digest_send(s["id"], local_date="2026-11-06", status="Send failed", completed=False)
    after = db.get_digest_subscription("u1")
    assert after["last_sent_on"] is None and after["last_status"] == "Send failed"


def test_changing_email_requires_reconfirmation_and_resets_history():
    make_sub()
    db.finish_digest_send(1, local_date="d", status="ok", completed=True, new_job_ids=["a"])
    s = db.upsert_digest_subscription("u1", to_email="new@example.com", send_time="09:00",
                                      timezone_name="Asia/Kolkata", max_jobs=10, enabled=True)
    assert s["email_confirmed"] is False and s["sent_job_ids"] == []
    # a confirmation link issued for the OLD address must not confirm the new one
    assert db.confirm_digest_email("u1", "me@example.com") is False
    assert db.confirm_digest_email("u1", "new@example.com") is True


# ----------------------------------------------------------- compose/render ---

@pytest.fixture
def fake_search(monkeypatch):
    holder = {"result": JobSearchResult(jobs=[job(i) for i in range(1, 6)], total_count=5, role="Backend Developer")}
    monkeypatch.setattr(digest, "run_job_search", lambda *a, **k: holder["result"])
    return holder


class TestCompose:
    def test_top_n_and_matched_skills(self, fake_search):
        s = make_sub(max_jobs=3)
        db.save_resume("u1", filename="r.txt", raw_text="x", skills=["Python", "Docker"], experience=[],
                       education=[], projects=[], preferred_roles=["Backend Developer"], experience_years=2)
        c = digest.compose_digest(s, dedupe=True)
        assert c.kind == "ok" and len(c.jobs) == 3
        assert c.jobs[0]["matched_skills"] == ["Python", "Docker"]

    def test_dedupe_drops_already_sent(self, fake_search):
        s = make_sub()
        s["sent_job_ids"] = ["https://jobs.example/1", "https://jobs.example/2"]
        c = digest.compose_digest(s, dedupe=True)
        assert [j["url"] for j in c.jobs] == [f"https://jobs.example/{i}" for i in (3, 4, 5)]
        assert len(digest.compose_digest(s, dedupe=False).jobs) == 5

    def test_everything_already_sent_is_skip_not_error(self, fake_search):
        s = make_sub()
        s["sent_job_ids"] = [f"https://jobs.example/{i}" for i in range(1, 6)]
        c = digest.compose_digest(s, dedupe=True)
        assert c.kind == "skip" and "No new jobs" in c.status

    @pytest.mark.parametrize("kind,expected", [("no_role", "skip"), ("no_jobs", "skip"), ("source_error", "retry")])
    def test_failure_kinds(self, fake_search, kind, expected):
        fake_search["result"] = JobSearchResult(error_kind=kind, message="boom", role="x")
        assert digest.compose_digest(make_sub(), dedupe=True).kind == expected


class TestRender:
    def test_html_is_escaped_and_unsafe_links_dropped(self):
        c = digest.Composed("ok", role="Dev <b>", country="in", jobs=[
            job(1, title='<script>alert(1)</script>', company='A & B', url="javascript:alert(1)",
                blurb='<img src=x onerror=1>'),
            job(2, url='https://ok.example/?a=1&b="2"'),
        ])
        subject, text, html_body = digest.render_digest(sub_dict(), c, datetime(2026, 11, 6).date())
        assert "<script>" not in html_body and "&lt;script&gt;" in html_body
        assert "<img" not in html_body
        assert "javascript:" not in html_body
        assert "A &amp; B" in html_body
        assert 'href="https://ok.example/?a=1&amp;b=&quot;2&quot;"' in html_body
        assert "2 new" in subject and "6 Nov" in subject
        assert "Unsubscribe:" in text and "https://api.test.local/digest/unsubscribe?token=" in text

    def test_salary_uses_country_currency(self):
        assert digest._fmt_salary({"salary_min": 600000, "salary_max": 900000}, "in") == "₹600,000 – ₹900,000"
        assert digest._fmt_salary({}, "in") == ""


# ----------------------------------------------- deliver + scheduler tick ---

class TestDeliveryAndScheduler:
    def test_full_cycle_sends_once_per_day(self, fake_search, outbox):
        import scheduler
        make_sub()
        t = datetime(2026, 11, 6, 3, 31, tzinfo=UTC)  # 09:01 IST

        stats = scheduler.run_digest_tick(t)
        assert stats["delivered"] == 1 and len(outbox) == 1
        assert outbox[0]["to"] == "me@example.com"
        assert "List-Unsubscribe" in outbox[0]["headers"]
        assert "Sent 5 jobs" == db.get_digest_subscription("u1")["last_status"]

        # same day, later ticks: nothing more
        for minutes in (1, 30, 120):
            scheduler.run_digest_tick(t + timedelta(minutes=minutes))
        assert len(outbox) == 1

        # next day: new jobs only (the 5 above are remembered) -> nothing new -> skip, no email
        fake_search["result"] = JobSearchResult(jobs=[job(i) for i in range(1, 6)], role="Backend Developer")
        scheduler.run_digest_tick(t + timedelta(days=1))
        assert len(outbox) == 1
        assert db.get_digest_subscription("u1")["last_status"] == "No new jobs since the last digest."

        # day 3 with one genuinely new job -> email with just that job
        fake_search["result"] = JobSearchResult(jobs=[job(i) for i in range(1, 7)], role="Backend Developer")
        scheduler.run_digest_tick(t + timedelta(days=2))
        assert len(outbox) == 2 and "Backend Dev 6" in outbox[1]["text"] and "Backend Dev 1" not in outbox[1]["text"]

    def test_send_failure_retries_then_succeeds(self, fake_search, monkeypatch):
        import scheduler
        make_sub()
        attempts = []

        def flaky(to, subject, text_body, html_body=None, headers=None):
            attempts.append(1)
            return (len(attempts) >= 2), "smtp down" if len(attempts) < 2 else "ok"

        monkeypatch.setattr(digest, "send_email", flaky)
        t = datetime(2026, 11, 6, 3, 31, tzinfo=UTC)

        scheduler.run_digest_tick(t)
        assert db.get_digest_subscription("u1")["last_sent_on"] is None
        assert db.get_digest_subscription("u1")["last_status"].startswith("Send failed")

        scheduler.run_digest_tick(t + timedelta(minutes=5))   # lock still held -> no retry yet
        assert len(attempts) == 1
        scheduler.run_digest_tick(t + timedelta(minutes=12))  # lock expired -> retry succeeds
        assert len(attempts) == 2 and db.get_digest_subscription("u1")["last_sent_on"] == "2026-11-06"

    def test_each_user_gets_their_own_local_time_and_failures_are_isolated(self, fake_search, outbox):
        import scheduler
        make_sub("ind", "ind@example.com", tz="Asia/Kolkata")
        make_sub("ny", "ny@example.com", tz="America/New_York")
        make_sub("boom", "boom@example.com", tz="Asia/Kolkata")

        def deliver(sub, local_date):
            if sub["user_id"] == "boom":
                raise RuntimeError("kaboom")
            return digest.deliver_daily_digest(sub, local_date)

        stats = scheduler.run_digest_tick(datetime(2026, 11, 6, 3, 31, tzinfo=UTC), deliver=deliver)  # 09:01 IST, 22:31 NY
        assert stats["errors"] == 1
        assert [m["to"] for m in outbox] == ["ind@example.com"]

        scheduler.run_digest_tick(datetime(2026, 11, 6, 14, 1, tzinfo=UTC), deliver=deliver)  # 09:01 NY
        assert "ny@example.com" in [m["to"] for m in outbox]

    def test_unconfirmed_and_paused_are_never_sent(self, fake_search, outbox):
        import scheduler
        make_sub("a", "a@example.com", confirmed=False)
        make_sub("b", "b@example.com")
        db.set_digest_enabled("b", False)
        scheduler.run_digest_tick(datetime(2026, 11, 6, 3, 31, tzinfo=UTC))
        assert outbox == []

    def test_preview_does_not_consume_the_day(self, fake_search, outbox):
        s = make_sub()
        ok, _, n = digest.send_preview_digest(s)
        assert ok and n == 5 and outbox[0]["subject"].startswith("[Test]")
        after = db.get_digest_subscription("u1")
        assert after["last_sent_on"] is None and after["sent_job_ids"] == []