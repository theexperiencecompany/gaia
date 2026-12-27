"""A mail in Outlook, read as it stands from the account that sends it, and a saved draft changed where it is.

A message is named by where Graph has it: OutlookMessageArguments.path of the tool that sends it.
"""

import base64
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Final
from urllib.parse import quote

from app.constants.ask_files import ASK_FILE_MAX_BYTES, NAMELESS_FILE
from app.constants.hil import OUTLOOK_SEND_DRAFT_TOOL
from app.constants.integrations import GRAPH_API_BASE, OUTLOOK_TOOLKIT
from app.constants.short_links import DOWNLOAD_MIME
from app.models.integrations.outlook import (
    OutlookAttachment,
    OutlookAttachmentsPage,
    OutlookMessage,
    OutlookRecipient,
)
from app.models.mail_models import DraftEmail, DraftFile
from app.services.composio.proxy_client import ProxyMethod, ProxyRequest, proxy_request
from app.services.hil.fingerprint import file_ids
from app.services.mail.draft_reader import sending_account
from app.utils.email_body_normalizer import html_to_text
from app.utils.mail_parts import PICTURE_TYPE, is_drawn, pictures_drawn

_SHOWN: Final = "subject,body,from,toRecipients,ccRecipients,bccRecipients"
#: Without the bytes of each, which come along when nothing is chosen.
_LISTED: Final = "id,name,contentType,size,isInline"


@dataclass(frozen=True, slots=True)
class _Held:
    """An attachment, and what it is known by."""

    file: DraftFile
    attachment: OutlookAttachment


async def read_outlook_mail(user_id: str, path: str, *, account: str | None) -> DraftEmail:
    """Return a message as Outlook holds it now. Nobody vouches for its recipients: its thread is not read."""
    async with sending_account(user_id, account, OUTLOOK_SEND_DRAFT_TOOL):
        message, held, drawn = await _as_it_stands(user_id, path)
    sender = message.sender.email_address if message.sender is not None else None
    return DraftEmail(
        sender=(sender.address or "") if sender is not None else "",
        to=_addresses(message.to),
        cc=_addresses(message.cc),
        bcc=_addresses(message.bcc),
        subject=message.subject or "",
        files=[each.file for each in held if each.file.id not in drawn],
        pictures=[each.file.id for each in held if each.file.id in drawn],
        body=html_to_text(message.body.content).strip(),
    )


async def read_outlook_file(user_id: str, path: str, file_id: str, *, account: str | None) -> bytes:
    """Return the bytes of a file on a message; raise LookupError when it has none such, or only a link to it."""
    async with sending_account(user_id, account, OUTLOOK_SEND_DRAFT_TOOL):
        [found] = _those(await _held_on(user_id, path), {file_id})
        if (found.file.size_bytes or 0) > ASK_FILE_MAX_BYTES:
            raise LookupError(f"{found.file.name} is too large to be read")
        packed = (await _read(user_id, path, found.attachment)).content_bytes
    if packed is None:
        raise LookupError(f"{found.file.name} has no bytes in Outlook")
    return base64.b64decode(packed)


async def rewrite_outlook_draft(
    user_id: str,
    path: str,
    *,
    account: str | None,
    words: str | None = None,
    without: Collection[str] = (),
) -> None:
    """Put words in place of what a draft says, and take off the files of these ids; None keeps its own words.

    Raises LookupError when a file to leave out is not on it any more, so it is never sent by mistake.
    """
    async with sending_account(user_id, account, OUTLOOK_SEND_DRAFT_TOOL):
        _, held, drawn = await _as_it_stands(user_id, path)
        gone = _those(held, without)
        if words is not None:
            # New words draw no picture, so one left behind would arrive as a file nobody was shown.
            gone += _those(held, drawn)
        for each in gone:
            await _graph(user_id, _attached(path, each.attachment), "DELETE")
        if words is not None:
            body = {"body": {"contentType": "text", "content": words}}
            await _graph(user_id, path, "PATCH", body=body)


async def _as_it_stands(user_id: str, path: str) -> tuple[OutlookMessage, list[_Held], set[str]]:
    """Return a message, all that is attached to it, and the ids of the pictures among that its text draws."""
    answer = await _graph(user_id, path, select=_SHOWN)
    message = OutlookMessage.model_validate(answer)
    held = await _held_on(user_id, path)
    drawn = pictures_drawn(message.body.content)
    pictures = [
        each
        for each in held
        if drawn and each.attachment.is_inline and each.file.type.startswith(PICTURE_TYPE)
    ]
    ids: set[str] = set()
    for each in pictures:
        # What the text calls a picture is only said when that is read by itself.
        whole = await _read(user_id, path, each.attachment)
        if is_drawn(whole.content_type, whole.content_id, drawn):
            ids.add(each.file.id)
    return message, held, ids


async def _held_on(user_id: str, path: str) -> list[_Held]:
    attached: list[OutlookAttachment] = []
    answer = await _graph(user_id, f"{path}/attachments", select=_LISTED)
    page = OutlookAttachmentsPage.model_validate(answer)
    attached += page.value
    while page.next_link is not None:
        page = OutlookAttachmentsPage.model_validate(await _graph(user_id, page.next_link))
        attached += page.value
    facts = [
        (each.name or NAMELESS_FILE, each.content_type or DOWNLOAD_MIME, each.size)
        for each in attached
    ]
    return [
        _Held(DraftFile(id=id_, name=name, type=type_, size_bytes=size), each)
        for id_, (name, type_, size), each in zip(file_ids(facts), facts, attached, strict=True)
    ]


def _those(held: Sequence[_Held], ids: Collection[str]) -> list[_Held]:
    found = [each for each in held if each.file.id in ids]
    if len(found) != len(set(ids)):
        raise LookupError("the message has other files now")
    return found


def _attached(path: str, attachment: OutlookAttachment) -> str:
    return f"{path}/attachments/{quote(attachment.id, safe='')}"


async def _read(user_id: str, path: str, attachment: OutlookAttachment) -> OutlookAttachment:
    return OutlookAttachment.model_validate(await _graph(user_id, _attached(path, attachment)))


async def _graph(
    user_id: str,
    where: str,
    method: ProxyMethod = "GET",
    *,
    select: str | None = None,
    body: object = None,
) -> object:
    """Ask Graph about what is at a path, or at a whole address it gave itself."""
    return await proxy_request(
        ProxyRequest(
            user_id=user_id,
            toolkit=OUTLOOK_TOOLKIT,
            endpoint=where if where.startswith(GRAPH_API_BASE) else f"{GRAPH_API_BASE}/{where}",
            method=method,
            query={"$select": select} if select is not None else None,
            body=body,
        )
    )


def _addresses(people: Sequence[OutlookRecipient]) -> list[str]:
    return [who.email_address.address for who in people if who.email_address.address]
