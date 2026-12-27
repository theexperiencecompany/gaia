"""Change a Gmail draft where it is: what it says, or which of its files it has. The rest of it stays.

Gmail replaces a draft whole, so the message is taken as it stands, changed, and put back.
"""

import base64
from collections.abc import Collection
import email
from email.message import EmailMessage, MIMEPart
import email.policy
from typing import cast

from app.agents.templates.mail_templates import draft_files
from app.services.composio.custom_tools.gmail_constants import (
    GMAIL_API_BASE,
    GMAIL_FORMAT_RAW,
    GMAIL_TOOLKIT,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.mail.draft_reader import draft_message, segment, sending_account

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
        files = [file for file, _ in draft_files(await draft_message(user_id, draft_id))]
        if not set(without) <= {file.id for file in files}:
            raise LookupError(f"draft {draft_id} has other files now")
        held = await draft_message(user_id, draft_id, GMAIL_FORMAT_RAW)
        mail = _changed(
            base64.urlsafe_b64decode(f"{held.raw or ''}=="),
            words=words,
            count=len(files),
            left_out={at for at, file in enumerate(files) if file.id in without},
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


def _changed(raw: bytes, *, words: str | None, count: int, left_out: Collection[int]) -> bytes:
    """Return a mail that has count files with these words, without the files at these places among them."""
    mail = email.message_from_bytes(raw, policy=email.policy.SMTP)
    files = [part for part in mail.walk() if part.get_filename()]
    if len(files) != count:
        # Read this way it has other files, so nobody can say which one is meant.
        raise LookupError("the draft's files cannot be told apart")
    gone = [files[at] for at in left_out]
    if words is None:
        _take_out(mail, gone)
        return mail.as_bytes()
    return _with_words(mail, words, [part for part in files if part not in gone]).as_bytes()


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
