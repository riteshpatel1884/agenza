"""
Outgoing email, sent from ONE app-owned account configured through env vars.

Previously every user had to hand the app their own SMTP username/password,
which the database then stored in plain text. That's gone: the app now sends
from a single transactional account (Brevo, SendGrid, Resend, Amazon SES, a
Gmail app password... anything that speaks SMTP) and users only provide the
address they want mail delivered to.

    SMTP_HOST=smtp-relay.brevo.com
    SMTP_PORT=587                  # 587 = STARTTLS (default), 465 = implicit SSL
    SMTP_USER=...
    SMTP_PASSWORD=...
    SMTP_FROM_EMAIL=digest@yourdomain.com   # defaults to SMTP_USER
    SMTP_FROM_NAME=Agenza                   # optional
"""

import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid


def email_configured() -> bool:
    return bool(os.getenv("SMTP_HOST") and os.getenv("SMTP_USER") and os.getenv("SMTP_PASSWORD"))


def send_email(
    to: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """
    Sends one email. Returns (ok, message) instead of raising, so callers (the
    digest scheduler, the API routes) decide how to surface a failure.
    """
    if not email_configured():
        return False, "Email sending isn't configured on the server (SMTP_HOST / SMTP_USER / SMTP_PASSWORD)."

    host = os.environ["SMTP_HOST"]
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASSWORD"]
    from_email = os.getenv("SMTP_FROM_EMAIL") or user
    from_name = os.getenv("SMTP_FROM_NAME", "Agenza")

    msg = EmailMessage()
    msg["From"] = formataddr((from_name, from_email))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=from_email.split("@")[-1] or None)
    for name, value in (headers or {}).items():
        msg[name] = value

    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context()) as server:
                server.login(user, password)
                server.send_message(msg, from_addr=from_email)
        else:
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.starttls(context=ssl.create_default_context())
                server.login(user, password)
                server.send_message(msg, from_addr=from_email)

        return True, f"Email sent to {to}."

    except smtplib.SMTPAuthenticationError:
        return False, "SMTP login was rejected - check SMTP_USER / SMTP_PASSWORD."
    except Exception as e:  # network errors, refused recipients, timeouts...
        return False, f"Failed to send email: {type(e).__name__}: {e}"