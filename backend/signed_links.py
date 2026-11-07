"""
Signed tokens for the links inside digest emails (confirm address, unsubscribe).

Those links are opened from an email client, where there is no Clerk session,
so they can't use normal auth. Instead each link carries an HMAC-signed token
that names exactly one user + one purpose (+ the email address it was issued
for). Nobody can forge or edit one without DIGEST_SECRET, and a token issued
for an old address stops working the moment the user changes address.

Set DIGEST_SECRET to a long random string, e.g.:
    python -c "import secrets; print(secrets.token_urlsafe(48))"
"""

import base64
import hashlib
import hmac
import json
import os
import time

CONFIRM_TTL_SECONDS = 7 * 24 * 3600  # confirmation links expire after a week


class InvalidToken(Exception):
    pass


def _secret() -> bytes:
    secret = os.getenv("DIGEST_SECRET", "")
    if len(secret) < 16:
        raise RuntimeError("DIGEST_SECRET is missing or too short (use 16+ random characters).")
    return secret.encode()


def secret_configured() -> bool:
    return len(os.getenv("DIGEST_SECRET", "")) >= 16


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(purpose: str, user_id: str, email: str, ttl_seconds: int | None = None) -> str:
    payload = {"p": purpose, "u": user_id, "e": email}
    if ttl_seconds:
        payload["x"] = int(time.time()) + ttl_seconds

    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_token(token: str, expected_purpose: str) -> dict:
    """Returns the payload ({"p", "u", "e"[, "x"]}) or raises InvalidToken."""
    try:
        body, sig = token.split(".", 1)
        expected = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            raise InvalidToken("bad signature")
        payload = json.loads(_unb64(body))
    except InvalidToken:
        raise
    except Exception as e:
        raise InvalidToken("malformed token") from e

    if payload.get("p") != expected_purpose:
        raise InvalidToken("wrong purpose")
    if payload.get("x") and payload["x"] < time.time():
        raise InvalidToken("expired")
    if not payload.get("u") or not payload.get("e"):
        raise InvalidToken("incomplete")

    return payload