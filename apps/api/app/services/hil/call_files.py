"""The files a gated call sends: found, kept until the user answers, looked at, and left out when they say so.

A call names its files in its own arguments, by a path in the workspace or a link; the files of a
saved draft or of a mail sent on are on that mail (held_mail.py). source_of says which, for every tool.
"""

import asyncio
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
import hashlib
from pathlib import PurePosixPath
from urllib.parse import unquote, urlparse

from pydantic import ValidationError

from app.agents.workspace.paths import safe_upload_filename
from app.constants.ask_files import (
    ASK_FILE_MAX_BYTES,
    FILE_ID_CHARS,
    FILES_READ_AT_ONCE,
    KEPT_FILES_DIRNAME,
    NAMELESS_FILE,
)
from app.constants.hil import MAILS_WITH_FILES, OUTLOOK_TOOLS_WITH_FILES
from app.constants.short_links import DOWNLOAD_MIME
from app.models.ask_file_models import AskedFile
from app.models.hil_models import ApprovalLedgerDocument
from app.models.mail_models import AttachmentReference, DraftFile
from app.services.files.look import look_at, type_named
from app.services.hil.draft_send import SentDraft
from app.services.hil.fingerprint import file_ids
from app.services.hil.held_mail import HeldMail, held_mail
from app.services.hil.utils import GatedCall
from app.services.storage import JuiceFSUnavailable, write_session_file
from app.services.storage.juicefs import read_user_file_bytes, to_workspace_relative_path
from app.utils.narrowing import is_json_array
from app.utils.url_download import DownloadError, download_public_url, extension_from_content_type
from shared.py.wide_events import log

#: The argument GAIA gives every tool that takes files (file_upload_hooks.py), and Outlook's own.
_REFERENCES, _OUTLOOK = "attachments", "attachment"


@dataclass(frozen=True, slots=True)
class NamedFile:
    """A file a call's arguments name, and where among them it stands."""

    id: str
    reference: AttachmentReference
    argument: str
    at: int

    @property
    def name(self) -> str:
        said = self.reference.name or self.reference.workspace_path
        if said is None:
            said = unquote(urlparse(self.reference.url or "").path)
        return PurePosixPath(said).name or NAMELESS_FILE


def call_of(row: ApprovalLedgerDocument) -> GatedCall:
    """Return the call an approval holds, as it runs once it is allowed."""
    return GatedCall(name=row.tool_name, id=row.approval_id, args=row.args, account=row.account)


def named_in(tool_name: str, args: Mapping[str, object]) -> list[NamedFile]:
    """Return the files a call's arguments name, in their order; leaving one out changes no other's id."""
    arguments = (_REFERENCES, _OUTLOOK) if tool_name in OUTLOOK_TOOLS_WITH_FILES else (_REFERENCES,)
    named = [
        (argument, at, value, reference)
        for argument in arguments
        for at, value in enumerate(_values(args, argument))
        if (reference := _reference(value)) is not None
    ]
    ids = file_ids([argument, value] for argument, _, value, _ in named)
    return [
        NamedFile(id_, reference, argument, at)
        for id_, (argument, at, _, reference) in zip(ids, named, strict=True)
    ]


def without_files(
    tool_name: str, args: Mapping[str, object], ids: Collection[str]
) -> dict[str, object]:
    """Return a call's arguments without the files of these ids; one that is not there is out already."""
    gone = {(file.argument, file.at) for file in named_in(tool_name, args) if file.id in ids}
    changed = dict(args)
    for argument in {argument for argument, _ in gone}:
        left = [
            value for at, value in enumerate(_values(args, argument)) if (argument, at) not in gone
        ]
        if left:
            changed[argument] = left
        else:
            del changed[argument]
    return changed


def _values(args: Mapping[str, object], argument: str) -> list[object]:
    value = args.get(argument)
    if value is None:
        return []
    return value if is_json_array(value) else [value]


def _reference(value: object) -> AttachmentReference | None:
    """Read one named file; None for what names none, such as another tool's argument of the same name."""
    if isinstance(value, str) and value.strip():
        is_link = value.startswith(("http://", "https://"))
        return (
            AttachmentReference(url=value) if is_link else AttachmentReference(workspace_path=value)
        )
    if not isinstance(value, Mapping):
        return None
    try:
        return AttachmentReference.model_validate(value)
    except ValidationError:
        return None


async def with_files_kept(user_id: str, conversation_id: str, call: GatedCall) -> GatedCall:
    """Return a call with each file only a link leads to kept in the workspace, and named there.

    A link is often dead within the hour, and what it leads to can change before the user
    answers. One that cannot be fetched stays a link, and fails when it is sent as it did before.
    """
    changed = dict(call.args)
    for file in named_in(call.name, call.args):
        if file.reference.url is None:
            continue
        try:
            path = await _keep(user_id, conversation_id, file)
        except (DownloadError, JuiceFSUnavailable, OSError) as unkept:
            log.warning("approval.file_not_kept", error_type=type(unkept).__name__)
            continue
        values = list(_values(changed, file.argument))
        by_name = {"workspace_path": path, "name": PurePosixPath(path).name}
        values[file.at] = path if file.argument == _OUTLOOK else by_name
        changed[file.argument] = values
    return replace(call, args=changed)


async def _keep(user_id: str, conversation_id: str, file: NamedFile) -> str:
    fetched = await download_public_url(file.reference.url or "", max_bytes=ASK_FILE_MAX_BYTES)
    name = file.name
    if not PurePosixPath(name).suffix:
        name += extension_from_content_type(fetched.content_type)
    folder = hashlib.sha256(fetched.data).hexdigest()[:FILE_ID_CHARS]
    _, path = await write_session_file(
        user_id,
        conversation_id,
        f"{KEPT_FILES_DIRNAME}/{folder}/{safe_upload_filename(name)}",
        fetched.data,
    )
    return path


@dataclass(frozen=True, slots=True)
class FileSource:
    """Where the files of one call are: which there are right now, and the bytes of one by its id."""

    listed: Callable[[], Awaitable[list[DraftFile]]]
    read: Callable[[str], Awaitable[bytes]]


def may_send_files(call: GatedCall) -> bool:
    """Whether a call may have files, as far as that is known without looking at a mail."""
    return held_mail(call.name) is not None or bool(named_in(call.name, call.args))


def source_of(user_id: str, call: GatedCall) -> FileSource:
    """Return where a call's files are: on the mail it names, or in its own arguments; raise when it names no mail."""
    held = held_mail(call.name)
    if held is None:
        named = named_in(call.name, call.args)
        return FileSource(partial(_listed, named), partial(_read_named, user_id, named))
    mail = held.named_in(call.args)
    return FileSource(
        partial(_files_on, held, user_id, mail, call.account),
        partial(held.read_file, user_id, mail, account=call.account),
    )


async def _listed(named: Sequence[NamedFile]) -> list[DraftFile]:
    return [DraftFile(id=file.id, name=file.name, type=type_named(file.name)) for file in named]


async def _read_named(user_id: str, named: Sequence[NamedFile], file_id: str) -> bytes:
    file = next((file for file in named if file.id == file_id), None)
    path = file.reference.workspace_path if file is not None else None
    if path is None:
        raise LookupError(f"the call sends no file {file_id} that can be read")
    return await read_workspace_file(user_id, path)


async def _files_on(
    held: HeldMail, user_id: str, mail: str, account: str | None
) -> list[DraftFile]:
    return (await held.read(user_id, mail, account=account)).files


class MailNotReadError(Exception):
    """The mail a call sends on cannot be read, so nobody can be shown what goes with it."""


async def asked_files(user_id: str, call: GatedCall, sent: SentDraft | None) -> list[AskedFile]:
    """Look at every file a call sends, as the user is asked about it; one nobody can read is known by its name.

    sent is the draft a draft send would send, as it was just read. One nobody could read shows no
    file, and is sent with none (are_as_asked); for any other mail that cannot be read this raises.
    """
    if sent is not None and sent.draft is None:
        return []
    try:
        source = source_of(user_id, call)
        found = await source.listed() if sent is None or sent.draft is None else sent.draft.files
    except Exception as unread:  # said to whoever wants to send it; the user is not asked
        raise MailNotReadError(str(unread)) from unread
    turns = asyncio.Semaphore(FILES_READ_AT_ONCE)

    async def look(file: DraftFile) -> AskedFile:
        async with turns:
            return await _asked(source, file)

    return list(await asyncio.gather(*map(look, found)))


async def _asked(source: FileSource, file: DraftFile) -> AskedFile:
    try:
        data = await source.read(file.id)
    except Exception as unread:  # they are still asked, and told what it is called
        log.warning("approval.file_unread", error_type=type(unread).__name__)
        return AskedFile(**file.model_dump())
    declared = type_named(file.name) if file.type == DOWNLOAD_MIME else file.type
    look = await look_at(file.name, declared, data)
    return AskedFile(**look.model_dump(), id=file.id, digest=_digest(data))


async def read_workspace_file(user_id: str, path: str) -> bytes:
    """Return the bytes of a file in a user's workspace, by its path as a tool names it."""
    return await read_user_file_bytes(
        user_id, to_workspace_relative_path(path), max_bytes=ASK_FILE_MAX_BYTES
    )


async def are_as_asked(user_id: str, call: GatedCall, asked: Sequence[AskedFile]) -> bool:
    """Whether a call sends the very files the user said yes to and no other; what cannot be read is not known to.

    One may be missing only where it can be left out, and one nobody could read then has nothing to hold it to.
    """
    was = {file.id: file.digest for file in asked}
    try:
        source = source_of(user_id, call)
        now = {file.id for file in await source.listed()}
        if not now <= was.keys() or (call.name not in MAILS_WITH_FILES and now != was.keys()):
            return False
        held_to = [(id_, was[id_]) for id_ in now if was[id_] is not None]
        return all([_digest(await source.read(id_)) == digest for id_, digest in held_to])
    except Exception as unread:  # not known to be the same, so not sent on this yes
        log.warning("approval.file_unverified", error_type=type(unread).__name__)
        return False


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
