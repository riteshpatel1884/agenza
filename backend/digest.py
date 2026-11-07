"""
Daily job digest: decide WHEN a user is due, build WHAT to send, and send it.

    scheduler.py      calls  is_due() -> claim -> deliver_daily_digest()
    digest_routes.py  calls  send_preview_digest() / send_confirmation_email()

The job search + ranking itself is job_search.run_job_search - the very same
function the chat agent's `search_jobs` tool uses - so the email always agrees
with what the user would see in the chat. Ranking is deterministic (no LLM per
job); an LLM is only used, optionally, to write a one-line "why this fits you"
for the top few jobs, and a failure there never blocks the email.
"""

import html
import logging
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database import (
    finish_digest_send,
    get_job_preferences,
    get_resume,
    resume_to_dict,
)
from email_utils import send_email
from job_search import DEFAULT_JOB_COUNT, run_job_search
from job_tools import format_salary as _fmt_salary
from signed_links import CONFIRM_TTL_SECONDS, make_token

logger = logging.getLogger("agenza.digest")

# If the server was down at the user's send time we still send when it comes
# back - but not hours later (a "9 AM digest" arriving at 11 PM is just noise).
MAX_LATE_HOURS = 6
AI_BLURB_JOBS = 3  # only the top few get an LLM-written "why it fits"
MAX_DIGEST_JOBS = 20
MIN_DIGEST_JOBS = 3


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def public_api_url() -> str:
    return os.getenv("PUBLIC_API_URL", "http://localhost:8080").rstrip("/")


def frontend_url() -> str:
    return os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")


def compute_job_id(job: dict) -> str:
    """Stable id for a listing - the same rule as computeJobId in lib/api.js,
    so "already emailed" and "already saved" talk about the same job."""
    url = (job.get("url") or "").strip()
    if url:
        return url
    title = (job.get("title") or "").strip().lower()
    company = (job.get("company") or "").strip().lower()
    location = (job.get("location") or "").strip().lower()
    return f"{title}::{company}::{location}"


def parse_send_time(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", (value or "").strip())
    if not match:
        raise ValueError("send_time must look like HH:MM (24-hour), e.g. 09:00")
    return int(match.group(1)), int(match.group(2))


def valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def is_due(sub: dict, now_utc: datetime) -> tuple[bool, str]:
    """
    Is this subscription due right now? Returns (due, local_date) where
    local_date is "today" in the USER'S timezone (YYYY-MM-DD).

    Due means: the user's local clock has passed their chosen send time, by no
    more than MAX_LATE_HOURS, and today's digest hasn't been completed yet.
    Everything is evaluated in the user's own timezone, so "9:00" means 9 AM
    wherever they are - not 9 AM on the server.
    """
    try:
        tz = ZoneInfo(sub.get("timezone") or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        tz = ZoneInfo("UTC")

    local_now = _as_utc(now_utc).astimezone(tz)
    local_date = local_now.date().isoformat()

    try:
        hour, minute = parse_send_time(sub.get("send_time") or "")
    except ValueError:
        return False, local_date

    scheduled = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if local_now < scheduled:
        return False, local_date
    if local_now - scheduled > timedelta(hours=MAX_LATE_HOURS):
        return False, local_date
    if sub.get("last_sent_on") == local_date:
        return False, local_date

    return True, local_date


def matched_skills(job: dict, resume: dict | None, limit: int = 4) -> list[str]:
    """Which of the user's resume skills actually appear in this listing."""
    haystack = f"{job.get('title', '')} {job.get('description', '')}".lower()
    found = []
    for skill in (resume or {}).get("skills") or []:
        skill = str(skill).strip()
        if not skill:
            continue
        pattern = r"(?<![a-z0-9+#])" + re.escape(skill.lower()) + r"(?![a-z0-9+#])"
        if re.search(pattern, haystack):
            found.append(skill)
        if len(found) >= limit:
            break
    return found


def _safe_url(url: str) -> str:
    """Only http(s) links ever reach an href - job URLs come from third-party
    feeds, so never trust a `javascript:` or `data:` scheme."""
    url = (url or "").strip()
    return url if re.match(r"^https?://", url, re.IGNORECASE) else ""


def _prefs_to_dict(prefs) -> dict:
    if not prefs:
        return {}
    return {
        "role": prefs.role,
        "location": prefs.location,
        "country": prefs.country,
        "max_days_old": prefs.max_days_old,
        "results_per_page": prefs.results_per_page,
        "min_salary": prefs.min_salary,
        "job_type": prefs.job_type,
        "remote_only": bool(prefs.remote_only),
        "keywords_exclude": prefs.keywords_exclude,
    }


def _ai_blurbs(jobs: list[dict], resume: dict | None) -> list[str]:
    """Optional LLM-written one-liners. Never raises - on any problem the email
    simply goes out with the deterministic 'matched skills' line instead."""
    if os.getenv("DIGEST_AI_BLURBS", "1") == "0" or not jobs or not resume:
        return [""] * len(jobs)
    try:
        from agent import write_digest_blurbs  # imported lazily: heavy, and needs API keys

        blurbs = write_digest_blurbs(jobs, resume)
        return (list(blurbs) + [""] * len(jobs))[: len(jobs)]
    except Exception:
        logger.exception("AI blurbs failed; sending without them")
        return [""] * len(jobs)


# ---------------------------------------------------------------------------
# Composing
# ---------------------------------------------------------------------------


@dataclass
class Composed:
    kind: str  # "ok" | "skip" (done for today, nothing to send) | "retry" (try again later)
    status: str = ""
    jobs: list[dict] | None = None
    role: str = ""
    country: str = "in"


def compose_digest(sub: dict, *, dedupe: bool) -> Composed:
    user_id = sub["user_id"]
    prefs = _prefs_to_dict(get_job_preferences(user_id))
    resume = resume_to_dict(get_resume(user_id)) or {}

    result = run_job_search(
        prefs,
        resume,
        # A daily digest wants *recent* postings; already-sent ids are filtered below.
        max_days_old=min(int(prefs.get("max_days_old") or 3), 7),
        count=DEFAULT_JOB_COUNT,
    )

    if result.error_kind == "no_role":
        return Composed("skip", "Skipped: save a role in Settings → Job Search (or upload a resume).")
    if result.error_kind == "no_jobs":
        return Composed("skip", "No jobs found today.", role=result.role)
    if result.error_kind == "source_error":
        return Composed("retry", f"Job sources unavailable: {result.message}"[:200])

    jobs = result.jobs
    if dedupe:
        already_sent = set(sub.get("sent_job_ids") or [])
        jobs = [j for j in jobs if compute_job_id(j) not in already_sent]
    if not jobs:
        return Composed("skip", "No new jobs since the last digest.", role=result.role)

    max_jobs = max(MIN_DIGEST_JOBS, min(int(sub.get("max_jobs") or 10), MAX_DIGEST_JOBS))
    top = [dict(j) for j in jobs[:max_jobs]]

    for job in top:
        job["matched_skills"] = matched_skills(job, resume)

    blurbs = _ai_blurbs(top[:AI_BLURB_JOBS], resume)
    for job, blurb in zip(top, blurbs):
        job["blurb"] = (blurb or "").strip()[:220]

    return Composed("ok", jobs=top, role=result.role, country=prefs.get("country") or "in")


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def unsubscribe_url(user_id: str, email: str) -> str:
    return f"{public_api_url()}/digest/unsubscribe?token={make_token('unsub', user_id, email)}"


def render_digest(sub: dict, composed: Composed, today: date, *, preview: bool = False) -> tuple[str, str, str]:
    """Returns (subject, plain_text, html)."""
    jobs = composed.jobs or []
    esc = html.escape
    count = len(jobs)
    day = f"{today.day} {today.strftime('%b')}"
    role = composed.role or "job"
    subject = f"{'[Test] ' if preview else ''}{count} {'new ' if not preview else ''}{role} jobs for you · {day}"
    unsub = unsubscribe_url(sub["user_id"], sub["to_email"])
    settings_url = frontend_url()

    text_lines = [f"Your daily jobs — {day}", f"{count} top matches for \"{role}\"", ""]
    cards = []

    for i, job in enumerate(jobs, start=1):
        title = job.get("title") or "Untitled role"
        company = job.get("company") or ""
        location = job.get("location") or ""
        score = job.get("relevance_score")
        salary = _fmt_salary(job, composed.country)
        link = _safe_url(job.get("url"))
        skills = job.get("matched_skills") or []
        blurb = job.get("blurb") or ""
        source = job.get("source") or ""

        meta_bits = [b for b in (company, location) if b]
        text_lines.append(f"{i}. {title}" + (f" — {' · '.join(meta_bits)}" if meta_bits else ""))
        extras = []
        if score is not None:
            extras.append(f"{score}% match")
        if salary:
            extras.append(salary)
        if source:
            extras.append(f"via {source}")
        if extras:
            text_lines.append("   " + " · ".join(extras))
        if blurb:
            text_lines.append(f"   Why it fits: {blurb}")
        elif skills:
            text_lines.append(f"   Matches your skills: {', '.join(skills)}")
        if link:
            text_lines.append(f"   {link}")
        text_lines.append("")

        title_html = (
            f'<a href="{esc(link, quote=True)}" style="color:#1d4ed8;text-decoration:none;">{esc(title)}</a>'
            if link
            else esc(title)
        )
        badge = (
            f'<span style="float:right;background:#eef2ff;color:#3730a3;border-radius:999px;'
            f'padding:2px 10px;font-size:12px;font-weight:600;">{esc(str(score))}% match</span>'
            if score is not None
            else ""
        )
        detail_bits = [esc(b) for b in meta_bits]
        if salary:
            detail_bits.append(esc(salary))
        if source:
            detail_bits.append(f"via {esc(source)}")
        why_html = ""
        if blurb:
            why_html = f'<div style="margin-top:8px;font-size:13px;color:#374151;"><b>Why it fits:</b> {esc(blurb)}</div>'
        elif skills:
            why_html = (
                f'<div style="margin-top:8px;font-size:13px;color:#374151;">'
                f"<b>Matches your skills:</b> {esc(', '.join(skills))}</div>"
            )

        cards.append(
            f'<div style="border:1px solid #e5e7eb;border-radius:12px;padding:14px 16px;margin:0 0 12px;">'
            f"{badge}"
            f'<div style="font-size:16px;font-weight:600;line-height:1.3;">{title_html}</div>'
            f'<div style="margin-top:4px;font-size:13px;color:#6b7280;">{" · ".join(detail_bits)}</div>'
            f"{why_html}</div>"
        )

    preview_note_html = (
        '<p style="background:#fef9c3;border-radius:8px;padding:8px 12px;font-size:13px;">'
        "This is a test email - it didn't use up your real daily digest.</p>"
        if preview
        else ""
    )

    text_lines += [
        "—",
        f"Change the time, address or number of jobs: {settings_url}",
        f"Unsubscribe: {unsub}",
    ]

    html_body = (
        '<!doctype html><html><body style="margin:0;background:#f9fafb;'
        'font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#111827;">'
        f'<div style="display:none;max-height:0;overflow:hidden;">{count} fresh matches for {esc(role)}</div>'
        '<div style="max-width:640px;margin:0 auto;padding:24px 16px;">'
        f'<h1 style="font-size:20px;margin:0 0 4px;">Your daily jobs</h1>'
        f'<p style="margin:0 0 16px;color:#6b7280;font-size:14px;">{esc(day)} · top {count} matches for '
        f"<b>{esc(role)}</b></p>"
        f"{preview_note_html}{''.join(cards)}"
        '<p style="margin-top:20px;font-size:12px;color:#9ca3af;line-height:1.6;">'
        f'<a href="{esc(settings_url, quote=True)}" style="color:#6b7280;">Change time, address or count</a>'
        f' · <a href="{esc(unsub, quote=True)}" style="color:#6b7280;">Unsubscribe</a></p>'
        "</div></body></html>"
    )

    return subject, "\n".join(text_lines), html_body


def _list_unsubscribe_headers(sub: dict) -> dict[str, str]:
    url = unsubscribe_url(sub["user_id"], sub["to_email"])
    return {"List-Unsubscribe": f"<{url}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}


# ---------------------------------------------------------------------------
# Delivering
# ---------------------------------------------------------------------------


def deliver_daily_digest(sub: dict, local_date: str) -> str:
    """
    Runs one claimed scheduled digest end to end and records the outcome.
    Returns the status string (also stored in the DB for the Settings UI).
    Must only be called after claim_digest_send() succeeded.
    """
    sub_id = sub["id"]

    try:
        composed = compose_digest(sub, dedupe=True)
    except Exception as e:
        logger.exception("compose failed for user %s", sub["user_id"])
        status = f"Error while building digest: {type(e).__name__}"
        finish_digest_send(sub_id, local_date=local_date, status=status, completed=False)
        return status

    if composed.kind != "ok":
        finish_digest_send(sub_id, local_date=local_date, status=composed.status, completed=composed.kind == "skip")
        return composed.status

    today = date.fromisoformat(local_date)
    subject, text_body, html_body = render_digest(sub, composed, today)
    ok, message = send_email(sub["to_email"], subject, text_body, html_body, headers=_list_unsubscribe_headers(sub))

    if not ok:
        status = f"Send failed: {message}"[:200]
        finish_digest_send(sub_id, local_date=local_date, status=status, completed=False)
        return status

    status = f"Sent {len(composed.jobs)} jobs"
    finish_digest_send(
        sub_id,
        local_date=local_date,
        status=status,
        completed=True,
        new_job_ids=[compute_job_id(j) for j in composed.jobs],
    )
    return status


def send_preview_digest(sub: dict) -> tuple[bool, str, int]:
    """The "Send me a test" button: builds today's digest and sends it now,
    ignoring the schedule and the already-sent memory, and records nothing."""
    composed = compose_digest(sub, dedupe=False)

    if composed.kind != "ok":
        return False, composed.status, 0

    subject, text_body, html_body = render_digest(sub, composed, datetime.now(timezone.utc).date(), preview=True)
    ok, message = send_email(sub["to_email"], subject, text_body, html_body)
    return ok, message, len(composed.jobs or [])


def send_confirmation_email(user_id: str, to_email: str) -> tuple[bool, str]:
    """Double opt-in: the address only starts receiving digests after its
    owner clicks this link."""
    token = make_token("confirm", user_id, to_email, ttl_seconds=CONFIRM_TTL_SECONDS)
    link = f"{public_api_url()}/digest/confirm?token={token}"
    esc = html.escape

    text_body = (
        "Someone (hopefully you) asked for a daily job digest to be sent to this address.\n\n"
        f"Confirm here to start receiving it:\n{link}\n\n"
        "If this wasn't you, ignore this email - nothing will be sent.\n"
    )
    html_body = (
        '<div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:520px;margin:auto;">'
        "<h2>Confirm your daily job digest</h2>"
        "<p>Someone (hopefully you) asked for a daily job digest to be sent to this address.</p>"
        f'<p><a href="{esc(link, quote=True)}" style="display:inline-block;background:#1d4ed8;color:#fff;'
        'padding:10px 18px;border-radius:8px;text-decoration:none;">Confirm my email</a></p>'
        '<p style="color:#6b7280;font-size:13px;">If this wasn\'t you, ignore this email - nothing will be sent.</p>'
        "</div>"
    )
    return send_email(to_email, "Confirm your daily job digest", text_body, html_body)