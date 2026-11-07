"""
Background scheduler for the daily job digest.

Every minute `run_digest_tick` looks at all enabled + confirmed subscriptions
and, for each one that is due in ITS OWN timezone (digest.is_due), atomically
claims today's send (database.claim_digest_send) and delivers it.

Why this is safe to run on several app instances / workers at once: the claim
is one conditional UPDATE, so even if two instances both think a user is due,
only one wins and the other skips - no duplicate emails, no extra locking
infrastructure. A failed send is retried automatically (every ~10 minutes, up
to 3 times a day) because the claim's lock simply expires.

Disable on a given instance with ENABLE_SCHEDULER=0 (e.g. when running a
separate web-only process).
"""

import logging
import os
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from database import claim_digest_send, list_active_digest_subscriptions
from digest import deliver_daily_digest, is_due
from email_utils import email_configured
from signed_links import secret_configured

logger = logging.getLogger("agenza.scheduler")

_scheduler: BackgroundScheduler | None = None


def run_digest_tick(now_utc: datetime | None = None, deliver=deliver_daily_digest) -> dict:
    """
    One scheduler pass. `now_utc` and `deliver` are injectable so tests can
    drive it deterministically. Returns counters, handy for logs and tests.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    naive_now = now_utc.astimezone(timezone.utc).replace(tzinfo=None)
    stats = {"checked": 0, "due": 0, "claimed": 0, "delivered": 0, "errors": 0}

    for sub in list_active_digest_subscriptions():
        stats["checked"] += 1
        try:
            due, local_date = is_due(sub, now_utc)
            if not due:
                continue
            stats["due"] += 1

            if not claim_digest_send(sub["id"], local_date, naive_now):
                continue  # someone else has it, it's done, or we're out of retries
            stats["claimed"] += 1

            status = deliver(sub, local_date)
            stats["delivered"] += 1
            logger.info("digest user=%s date=%s -> %s", sub["user_id"], local_date, status)
        except Exception:
            # One user's failure must never stop everyone else's digest.
            stats["errors"] += 1
            logger.exception("digest tick failed for subscription id=%s", sub.get("id"))

    return stats


def start_scheduler() -> BackgroundScheduler | None:
    """Starts the minute-by-minute tick. Safe to call more than once."""
    global _scheduler

    if _scheduler is not None:
        return _scheduler

    if os.getenv("ENABLE_SCHEDULER", "1") == "0":
        logger.info("Digest scheduler disabled (ENABLE_SCHEDULER=0).")
        return None

    if not secret_configured():
        logger.warning("Digest scheduler NOT started: set DIGEST_SECRET (16+ chars) in the environment.")
        return None
    if not email_configured():
        logger.warning("Digest scheduler NOT started: SMTP_HOST / SMTP_USER / SMTP_PASSWORD are not set.")
        return None

    _scheduler = BackgroundScheduler(timezone="UTC")
    _scheduler.add_job(
        run_digest_tick,
        "interval",
        minutes=1,
        id="daily_job_digest",
        max_instances=1,  # a slow tick never overlaps the next one
        coalesce=True,
        misfire_grace_time=60,
    )
    _scheduler.start()
    logger.info("Digest scheduler started.")
    return _scheduler


def stop_scheduler():
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None