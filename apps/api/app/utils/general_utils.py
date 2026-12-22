import base64
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
import json
from pathlib import Path
import tomllib

from pydantic import BaseModel, ConfigDict, Field

from app.models.composio_schemas.gmail import GmailHeader, GmailMessagePart
from app.models.integrations.gmail_messages import (
    ComposioGmailMessage,
    GmailApiMessage,
    GmailMessageTimestamps,
)
from app.models.mail_models import GmailMessageSummary
from app.utils.narrowing import is_json_array, is_json_object

ELLIPSIS = "…"


def is_json_safe(value: object) -> bool:
    """Whether value survives a JSON round trip.

    The honest test for "can this be persisted", rather than a proxy like
    isinstance-on-scalars.
    """
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return False
    return True


def clip_text(text: str, limit: int) -> str:
    """Cap text at limit characters, marking the cut.

    So a reader (or a model) can tell truncation apart from the real end.
    """
    return text if len(text) <= limit else f"{text[:limit]}{ELLIPSIS}"


def get_context_window(text: str, query: str, chars_before: int = 15, chars_after: int = 30) -> str:
    """Return the text window around the search query, with chars_before/chars_after of context."""
    # Find the query in text (case-insensitive)
    query_lower = query.lower()
    text_lower = text.lower()

    # Find the start position of the query
    start_pos = text_lower.find(query_lower)
    if start_pos == -1:
        return ""

    # Calculate window boundaries
    window_start = max(0, start_pos - chars_before)
    window_end = min(len(text), start_pos + len(query) + chars_after)

    # Get the context window
    context = text[window_start:window_end]

    # Add ellipsis if we're not at the start/end of the text
    if window_start > 0:
        context = "..." + context
    if window_end < len(text):
        context = context + "..."

    return context


def _message_time(m: GmailMessageTimestamps) -> str:
    # Prefer 'date', then 'messageTimestamp', then fallback
    from dateutil.parser import parse as parse_date  # noqa: PLC0415 -- cycle

    if m.date:
        return str(m.date)
    if m.message_timestamp:
        try:
            return parse_date(m.message_timestamp).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return str(m.message_timestamp)
    # Gmail API fallback
    if m.internal_date:
        try:
            timestamp = int(m.internal_date) / 1000
            return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return str(m.internal_date)
    return ""


def transform_gmail_message(msg: Mapping[str, object]) -> GmailMessageSummary:
    """Transform a Gmail API or Composio message into the frontend-friendly format.

    Keeps every raw key alongside the derived ones.
    """
    # messageId is the discriminator: a Gmail API resource carries id, never messageId.
    # messageText cannot be part of the test: Composio omits it under verbose=false.
    # Every derived key is a string, so the result validates whatever was left null.
    if "messageId" in msg:
        composio = ComposioGmailMessage.model_validate(msg)
        labels = composio.label_ids or []
        return GmailMessageSummary.model_validate(
            {
                **msg,
                "id": composio.message_id or "",
                "threadId": composio.thread_id or "",
                "from": composio.from_ or composio.sender or "",
                "to": composio.to or "",
                "cc": composio.cc or "",
                "replyTo": composio.reply_to or "",
                "subject": composio.subject or "",
                "time": _message_time(composio),
                "snippet": composio.snippet or composio.message_text or "",
                "body": composio.body or composio.message_text or "",
                "isThread": bool(composio.thread_id and len(labels) > 0),
                "is_unread": "UNREAD" in labels,
                "labelIds": labels,
            }
        )

    gmail = GmailApiMessage.model_validate(msg)
    headers = gmail.payload.headers if gmail.payload else []
    labels = gmail.label_ids or []
    return GmailMessageSummary.model_validate(
        {
            **msg,
            "id": gmail.id or "",
            "threadId": gmail.thread_id or "",
            "from": _header(headers, "From"),
            "to": _header(headers, "To"),
            "cc": _header(headers, "Cc"),
            "replyTo": _header(headers, "Reply-To"),
            "subject": _header(headers, "Subject"),
            "time": _message_time(gmail),
            "snippet": gmail.snippet or "",
            "body": decode_message_body(gmail),
            "isThread": bool(gmail.thread_id and len(labels) > 0),
            "is_unread": "UNREAD" in labels,
            "labelIds": labels,
        }
    )


def _header(headers: list[GmailHeader], name: str) -> str:
    """Return the last header named name (a repeated header resolved the way a dict of them did)."""
    return next((h.value or "" for h in reversed(headers) if h.name == name), "")


def _decode_part_data(data: str) -> str:
    return base64.urlsafe_b64decode(data).decode(errors="ignore")


def _body_parts(parts: Sequence[GmailMessagePart]) -> Iterator[GmailMessagePart]:
    """Walk a MIME tree in reading order, leaving out attachments: a named part is a file, not the message."""
    for part in parts:
        if part.filename:
            continue
        yield part
        yield from _body_parts(part.parts)


def decode_message_body(msg: GmailApiMessage) -> str:
    """Decode the message body from a Gmail API message; empty when it carries none."""
    payload = msg.payload or GmailMessagePart()
    parts = payload.parts

    # Handle single-part messages
    if not parts:
        body_data = payload.body.data if payload.body else None
        if body_data:
            return _decode_part_data(body_data)
        return ""

    # HTML when there is any (the frontend expects it), else plain text.
    texts = list(_body_parts(parts))
    for mime_type in ("text/html", "text/plain"):
        for part in texts:
            data = part.body.data if part.mime_type == mime_type and part.body else None
            if data and (text := _decode_part_data(data)):
                return text
    return ""


class ProjectInfo(BaseModel):
    """The pyproject.toml [project] metadata the health endpoint reports, defaulted key by key."""

    model_config = ConfigDict(extra="ignore")

    name: str = "GAIA API"
    version: str = "dev"
    description: str = "Backend for GAIA"


class _Pyproject(BaseModel):
    model_config = ConfigDict(extra="ignore")

    project: ProjectInfo = Field(default_factory=ProjectInfo)


def get_project_info() -> ProjectInfo:
    """Get project info from pyproject.toml file."""
    try:
        # Path to pyproject.toml from this file location
        pyproject_path = Path(__file__).parent.parent.parent / "pyproject.toml"
        with open(pyproject_path, "rb") as f:
            return _Pyproject.model_validate(tomllib.load(f)).project
    except Exception:
        return ProjectInfo()


def describe_structure(obj: object, parent: str = "") -> list[str]:
    lines: list[str] = []

    if is_json_object(obj):
        for k, v in obj.items():
            key = f"{parent}.{k}" if parent else k
            if is_json_object(v):
                lines.append(key)
                lines.extend(describe_structure(v, key))
            elif is_json_array(v):
                lines.append(f"{key}: [{len(v)} items]")
                if v and isinstance(v[0], (dict, list)):
                    lines.extend(describe_structure(v[0], f"{key}.0"))
            else:
                lines.append(key)
        return lines

    if is_json_array(obj):
        lines.append(f"{parent}: [{len(obj)} items]")
        if obj and isinstance(obj[0], (dict, list)):
            lines.extend(describe_structure(obj[0], f"{parent}.0"))
        return lines

    return [parent]
