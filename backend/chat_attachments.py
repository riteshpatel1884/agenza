"""
Chat attachments -- files the user attaches to a chat message so the model can
actually read them.

Before this existed, the paperclip in the chat box only uploaded the file as the
user's saved resume (POST /resume); /chat/stream only ever received the typed
text, so the model never saw the file's contents. Now:

  1. POST /chat/attachments  extracts plain text from the file (no model call)
     and returns it to the browser.
  2. The browser sends that text back with the next message in
     /chat/stream's `attachments` field.
  3. build_user_message() wraps it in <attached_file> tags and appends it to the
     user's message, so it is part of the conversation (and of the LangGraph
     checkpoint) -- the model can answer from it now AND on follow-up turns.

Reuses resume_parsing for PDF / DOCX / text extraction.
"""

import csv
import io
import json

from resume_parsing import (
    UnsupportedResumeFormat,
    _decode_best_effort,
    _extract_docx_text,
    _extract_pdf_text,
)

ALLOWED_EXTENSIONS = (".pdf", ".docx", ".txt", ".md", ".csv", ".json", ".log")
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # raw upload size
MAX_CHARS_PER_FILE = 24_000  # ~6k tokens of extracted text per file
MAX_FILES_PER_MESSAGE = 3
MAX_TOTAL_CHARS = 48_000
DEFAULT_PROMPT = "Please read the attached file and summarize it."


class UnsupportedAttachment(UnsupportedResumeFormat):
    """Unreadable / too large / wrong type. The message is safe to show the user."""


def validate_attachment(filename: str, content: bytes):
    name = (filename or "").lower().strip()
    if not name.endswith(ALLOWED_EXTENSIONS):
        raise UnsupportedAttachment(
            "Unsupported file type. You can attach: " + ", ".join(ALLOWED_EXTENSIONS) + "."
        )
    if len(content) == 0:
        raise UnsupportedAttachment("That file appears to be empty.")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise UnsupportedAttachment("That file is too large -- the limit is 10 MB.")


def extract_attachment_text(filename: str, content: bytes) -> str:
    """Plain text from an attachment. Returns "" when nothing readable was found
    (e.g. a scanned PDF with no text layer)."""
    name = (filename or "").lower()
    try:
        if name.endswith(".pdf"):
            return _extract_pdf_text(content)
        if name.endswith(".docx"):
            return _extract_docx_text(content)
        if name.endswith(".csv"):
            return _csv_to_text(content)
        if name.endswith(".json"):
            return _json_to_text(content)
        return _decode_best_effort(content)
    except Exception as e:  # corrupt / encrypted file -- report, don't 500
        raise UnsupportedAttachment(
            "Couldn't open that file -- it may be corrupted or password-protected."
        ) from e


def _csv_to_text(content: bytes) -> str:
    text = _decode_best_effort(content)
    rows = csv.reader(io.StringIO(text))
    return "\n".join(" | ".join(cell.strip() for cell in row) for row in rows).strip()


def _json_to_text(content: bytes) -> str:
    text = _decode_best_effort(content)
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except ValueError:
        return text  # not valid JSON -- still readable as text


def truncate(text: str, limit: int = MAX_CHARS_PER_FILE) -> tuple[str, bool]:
    text = (text or "").strip()
    if len(text) <= limit:
        return text, False
    return text[:limit].rstrip(), True


def clean_attachments(raw) -> list[dict]:
    """Validates what the browser sent back in /chat/stream: a list of
    {filename, text}. Re-applies every cap server-side -- never trust the client."""
    if not isinstance(raw, list):
        return []
    cleaned, total = [], 0
    for item in raw[:MAX_FILES_PER_MESSAGE]:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        filename = " ".join(str(item.get("filename") or "attachment").split())[:120]
        filename = filename.replace("<", "").replace(">", "").replace('"', "")
        text, was_cut = truncate(text, min(MAX_CHARS_PER_FILE, MAX_TOTAL_CHARS - total))
        if not text:
            break
        total += len(text)
        cleaned.append({"filename": filename, "text": text, "truncated": was_cut or bool(item.get("truncated"))})
    return cleaned


def build_user_message(message: str, attachments: list[dict]) -> str:
    """The text the model receives: the user's words followed by each file."""
    message = (message or "").strip()
    if not attachments:
        return message
    parts = [message or DEFAULT_PROMPT]
    for a in attachments:
        attr = ' truncated="true"' if a.get("truncated") else ""
        body = a["text"].replace("</attached_file>", "")
        parts.append(f'<attached_file name="{a["filename"]}"{attr}>\n{body}\n</attached_file>')
    return "\n\n".join(parts)


def stored_user_message(message: str, attachments: list[dict]) -> str:
    """What goes in chat history for the UI: the user's words plus file names only,
    never the (large) extracted text."""
    message = (message or "").strip() or (DEFAULT_PROMPT if attachments else "")
    if not attachments:
        return message
    return message + "\n\n📎 " + ", ".join(a["filename"] for a in attachments)