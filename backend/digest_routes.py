"""
HTTP API for the daily job digest.

Signed-in routes (Clerk session required, everything scoped to the caller):
    GET    /digest                      current settings + status
    PUT    /digest                      create / update (email, time, timezone, count, on/off)
    DELETE /digest                      remove the subscription entirely
    POST   /digest/test                 send today's digest right now (throttled)
    POST   /digest/resend-confirmation  re-send the "confirm your address" email (throttled)

Public routes (opened from an email client, so they authenticate with a signed
token from signed_links.py instead of a session):
    GET/POST /digest/confirm       double opt-in; GET shows a button, POST confirms
    GET/POST /digest/unsubscribe   one click; POST is RFC 8058 "one-click" for mail apps

The handlers that do network work (search, SMTP) are plain `def`, so FastAPI
runs them in its thread pool instead of blocking the event loop.
"""

import html
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, Response

from auth import get_current_user_id
from database import (
    confirm_digest_email,
    delete_digest_subscription,
    get_digest_subscription,
    get_job_preferences,
    get_resume,
    resume_to_dict,
    set_digest_enabled,
    touch_digest_timestamp,
    upsert_digest_subscription,
    utcnow,
)
from digest import (
    MAX_DIGEST_JOBS,
    MIN_DIGEST_JOBS,
    frontend_url,
    parse_send_time,
    send_confirmation_email,
    send_preview_digest,
    valid_timezone,
)
from email_utils import email_configured
from signed_links import InvalidToken, read_token, secret_configured

router = APIRouter()

CONFIRMATION_COOLDOWN = timedelta(seconds=60)
TEST_COOLDOWN = timedelta(minutes=5)

_EMAIL_RE = re.compile(r"^[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[^@\s,;<>\"']+$")


def _service_ready() -> bool:
    return email_configured() and secret_configured()


def _public_view(sub: dict | None, user_id: str) -> dict:
    prefs = get_job_preferences(user_id)
    resume = resume_to_dict(get_resume(user_id)) or {}
    has_role = bool((prefs and (prefs.role or "").strip()) or resume.get("preferred_roles"))

    base = {
        "email_service_ready": _service_ready(),
        "has_job_preferences": has_role,
        "min_jobs": MIN_DIGEST_JOBS,
        "max_jobs_limit": MAX_DIGEST_JOBS,
    }
    if not sub:
        return {"configured": False, **base}

    return {
        "configured": True,
        "to_email": sub["to_email"],
        "email_confirmed": sub["email_confirmed"],
        "enabled": sub["enabled"],
        "send_time": sub["send_time"],
        "timezone": sub["timezone"],
        "max_jobs": sub["max_jobs"],
        "last_sent_on": sub["last_sent_on"],
        "last_status": sub["last_status"],
        **base,
    }


def _seconds_left(since, cooldown: timedelta) -> int:
    """Seconds still to wait before an action throttled by `cooldown` may repeat."""
    if not since:
        return 0
    remaining = (cooldown - (utcnow() - since)).total_seconds()
    return int(remaining) + 1 if remaining > 0 else 0


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


# ---------------------------------------------------------------------------
# Signed-in routes
# ---------------------------------------------------------------------------


@router.get("/digest")
def get_digest(user_id: str = Depends(get_current_user_id)):
    return _public_view(get_digest_subscription(user_id), user_id)


@router.put("/digest")
async def put_digest(request: Request, user_id: str = Depends(get_current_user_id)):
    if not _service_ready():
        return _error("Email sending isn't set up on this server yet.", 503)

    try:
        data = await request.json()
    except Exception:
        return _error("Invalid JSON body.")
    if not isinstance(data, dict):
        return _error("Invalid JSON body.")

    to_email = str(data.get("to_email") or "").strip().lower()
    if len(to_email) > 254 or not _EMAIL_RE.match(to_email):
        return _error("Enter a valid email address.")

    send_time = str(data.get("send_time") or "09:00").strip()
    try:
        parse_send_time(send_time)
    except ValueError as e:
        return _error(str(e))

    tz_name = str(data.get("timezone") or "").strip()
    if not valid_timezone(tz_name):
        return _error("Unknown timezone.")

    try:
        max_jobs = int(data.get("max_jobs") or 10)
    except (TypeError, ValueError):
        return _error("max_jobs must be a number.")
    if not (MIN_DIGEST_JOBS <= max_jobs <= MAX_DIGEST_JOBS):
        return _error(f"max_jobs must be between {MIN_DIGEST_JOBS} and {MAX_DIGEST_JOBS}.")

    return await run_in_threadpool(
        _save_digest, user_id, to_email, send_time, tz_name, max_jobs, bool(data.get("enabled", True))
    )


def _save_digest(user_id, to_email, send_time, tz_name, max_jobs, enabled) -> dict:
    """DB write + (maybe) a confirmation email over SMTP - blocking work, so
    put_digest runs it in the thread pool rather than on the event loop."""
    sub = upsert_digest_subscription(
        user_id,
        to_email=to_email,
        send_time=send_time,
        timezone_name=tz_name,
        max_jobs=max_jobs,
        enabled=enabled,
    )

    confirmation_sent = False
    confirmation_error = ""
    if not sub["email_confirmed"] and _seconds_left(sub["confirm_sent_at"], CONFIRMATION_COOLDOWN) == 0:
        ok, message = send_confirmation_email(user_id, to_email)
        if ok:
            touch_digest_timestamp(user_id, "confirm_sent_at")
            confirmation_sent = True
        else:
            confirmation_error = message

    view = _public_view(get_digest_subscription(user_id), user_id)
    view["confirmation_sent"] = confirmation_sent
    if confirmation_error:
        view["confirmation_error"] = confirmation_error
    return view


@router.delete("/digest")
def delete_digest(user_id: str = Depends(get_current_user_id)):
    delete_digest_subscription(user_id)
    return _public_view(None, user_id)


@router.post("/digest/resend-confirmation")
def resend_confirmation(user_id: str = Depends(get_current_user_id)):
    if not _service_ready():
        return _error("Email sending isn't set up on this server yet.", 503)

    sub = get_digest_subscription(user_id)
    if not sub:
        return _error("Set up the daily email first.", 404)
    if sub["email_confirmed"]:
        return _error("This address is already confirmed.")

    wait = _seconds_left(sub["confirm_sent_at"], CONFIRMATION_COOLDOWN)
    if wait:
        return _error(f"Please wait {wait}s before requesting another confirmation email.", 429)

    ok, message = send_confirmation_email(user_id, sub["to_email"])
    if not ok:
        return _error(message, 502)

    touch_digest_timestamp(user_id, "confirm_sent_at")
    return {"sent": True}


@router.post("/digest/test")
def send_test_digest(user_id: str = Depends(get_current_user_id)):
    if not _service_ready():
        return _error("Email sending isn't set up on this server yet.", 503)

    sub = get_digest_subscription(user_id)
    if not sub:
        return _error("Set up the daily email first.", 404)
    if not sub["email_confirmed"]:
        return _error("Confirm your email address first - check your inbox for the confirmation link.")

    wait = _seconds_left(sub["last_test_at"], TEST_COOLDOWN)
    if wait:
        minutes = max(1, (wait + 59) // 60)
        return _error(f"You can send another test in about {minutes} minute{'s' if minutes != 1 else ''}.", 429)

    # Stamp first so a slow/failed attempt still counts towards the throttle.
    touch_digest_timestamp(user_id, "last_test_at")

    try:
        ok, message, count = send_preview_digest(sub)
    except Exception:
        return _error("Couldn't build the test email. Please try again later.", 500)

    if not ok:
        return _error(message, 422)
    return {"sent": True, "jobs": count}


# ---------------------------------------------------------------------------
# Public, token-authenticated pages (opened from the email itself)
# ---------------------------------------------------------------------------


def _page(title: str, body_html: str, status: int = 200) -> HTMLResponse:
    home = html.escape(frontend_url(), quote=True)
    return HTMLResponse(
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title></head>"
        '<body style="margin:0;background:#f9fafb;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;'
        'color:#111827;display:flex;min-height:100vh;align-items:center;justify-content:center;">'
        '<div style="max-width:420px;background:#fff;border:1px solid #e5e7eb;border-radius:16px;'
        'padding:28px;margin:16px;text-align:center;">'
        f'<h2 style="margin:0 0 10px;">{html.escape(title)}</h2>'
        f'<div style="color:#4b5563;line-height:1.5;">{body_html}</div>'
        f'<p style="margin-top:20px;"><a href="{home}" style="color:#1d4ed8;">Back to the app</a></p>'
        "</div></body></html>",
        status_code=status,
    )


def _bad_link() -> HTMLResponse:
    return _page("Link not valid", "This link is invalid or has expired. Open the app to manage your daily email.", 400)


@router.get("/digest/confirm")
def confirm_page(token: str = ""):
    try:
        read_token(token, "confirm")
    except (InvalidToken, RuntimeError):
        return _bad_link()

    # A button instead of confirming on GET, so email security scanners that
    # pre-fetch every link in a message can't confirm an address by themselves.
    return _page(
        "Confirm your email",
        '<form method="post" style="margin:0;">'
        '<button type="submit" style="background:#1d4ed8;color:#fff;border:0;border-radius:10px;'
        'padding:10px 18px;font-size:15px;cursor:pointer;">Yes, send me the daily digest</button></form>',
    )


@router.post("/digest/confirm")
def confirm_action(token: str = ""):
    try:
        payload = read_token(token, "confirm")
    except (InvalidToken, RuntimeError):
        return _bad_link()

    if not confirm_digest_email(payload["u"], payload["e"]):
        return _page(
            "Link no longer valid",
            "That address isn't on your account any more. Open the app and request a new confirmation email.",
            400,
        )
    return _page("You're all set", "Your daily job digest is confirmed. The first one arrives at your chosen time.")


def _unsubscribe(token: str) -> bool:
    try:
        payload = read_token(token, "unsub")
    except (InvalidToken, RuntimeError):
        return False

    sub = get_digest_subscription(payload["u"])
    # Only act on the address the token was issued for.
    if sub and sub["to_email"] == payload["e"]:
        set_digest_enabled(payload["u"], False)
    return True


@router.get("/digest/unsubscribe")
def unsubscribe_page(token: str = ""):
    if not _unsubscribe(token):
        return _bad_link()
    return _page("Unsubscribed", "You won't get the daily job digest any more. You can turn it back on in the app.")


@router.post("/digest/unsubscribe")
def unsubscribe_one_click(token: str = ""):
    """RFC 8058 one-click unsubscribe, used by Gmail/Apple Mail's own button."""
    if not _unsubscribe(token):
        return Response(status_code=400)
    return Response(status_code=200)