"""Change a Gmail draft where it is: what it says, or which of its files it has. The rest of it stays.

Gmail replaces a draft whole, so the message is taken as it stands, changed, and put back.
"""

import base64
from collections.abc import Collection, Sequence
import email
from email.message import EmailMessage, MIMEPart
import email.policy
from typing import cast

from app.agents.templates.mail_templates import HeldFile, held_files
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_API_BASE,
    GMAIL_FORMAT_RAW,
    GMAIL_TOOLKIT,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.mail.draft_reader import draft_message, segment, sending_account
from app.utils.mail_parts import goes_with

#: Headers that say how the content is packed; packing it anew writes them anew.
_OF_THE_CONTENT = ("content-", "mime-version")


async def rewrite_draft(
    user_id: str,
    draft_id: str,
    *,
    account: str | None,
    words: str | None = None,
    without: Collection[str] = (),
) -> None:
    """Put words in place of what a draft says, and leave out the files of these ids; None keeps its own words.

    Raises LookupError when a file to leave out is not on it any more, so it is never sent by mistake.
    """
    async with sending_account(user_id, account):
        files = held_files(await draft_message(user_id, draft_id))
        if not set(without) <= {each.file.id for each in files}:
            raise LookupError(f"draft {draft_id} has other files now")
        held = await draft_message(user_id, draft_id, GMAIL_FORMAT_RAW)
        mail = _changed(
            base64.urlsafe_b64decode(f"{held.raw or ''}=="),
            words=words,
            files=files,
            without=without,
        )
        message = {"raw": base64.urlsafe_b64encode(mail).decode()}
        if held.thread_id:
            message["threadId"] = held.thread_id
        await proxy_request(
            ProxyRequest(
                user_id=user_id,
                toolkit=GMAIL_TOOLKIT,
                endpoint=f"{GMAIL_API_BASE}/users/me/drafts/{segment(draft_id)}",
                method="PUT",
                body={"message": message},
            )
        )


def _changed(
    raw: bytes, *, words: str | None, files: Sequence[HeldFile], without: Collection[str]
) -> bytes:
    """Return a mail that has these files with these words, without the files of these ids."""
    mail = email.message_from_bytes(raw, policy=email.policy.SMTP)
    parts = [part for part in mail.walk() if _is_held(part)]
    if len(parts) != len(files):
        # Read this way it has other files, so nobody can say which one is meant.
        raise LookupError("the draft's files cannot be told apart")
    held = list(zip(files, parts, strict=True))
    if words is None:
        _take_out(mail, [part for each, part in held if each.file.id in without])
        return mail.as_bytes()
    # New words draw no picture, so one left behind would arrive as a file nobody was shown.
    kept = [part for each, part in held if not each.is_drawn and each.file.id not in without]
    return _with_words(mail, words, kept).as_bytes()


def _is_held(part: MIMEPart) -> bool:
    return goes_with(part.get_filename(), part.get_content_type(), is_leaf=not part.is_multipart())


def _take_out(mail: EmailMessage, gone: Collection[MIMEPart]) -> None:
    for part in list(mail.walk()):
        if part.is_multipart():
            held = cast("list[MIMEPart]", part.get_payload())
            part.set_payload([each for each in held if each not in gone])


def _with_words(mail: EmailMessage, words: str, files: Collection[MIMEPart]) -> EmailMessage:
    """Return the mail anew with this text and these files; who it is to and what it answers stay."""
    fresh = EmailMessage(policy=email.policy.SMTP)
    for name, value in mail.items():
        if not name.lower().startswith(_OF_THE_CONTENT):
            fresh[name] = value
    fresh.set_content(words)
    if files:
        fresh.make_mixed()
    for part in files:
        fresh.attach(part)
    return fresh
