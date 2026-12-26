"""The files on what a task asks: how each is shown and known, and which of them the user can leave out."""

from collections.abc import Collection, Sequence

from app.constants.hil import MAILS_WITH_FILES
from app.models.ask_file_models import AskedFile, AskFile, MadeFile
from app.models.hil_models import ApprovalLedgerDocument
from app.services.conversation.work_log import logged_request


def id_on(approval_id: str, file_id: str) -> str:
    """Return what a call's file is known by on its ask, where several calls may send the same one."""
    return f"{approval_id}.{file_id}"


def left_out_of(approval_id: str, ids: Collection[str]) -> list[str]:
    """Return which of one call's own files are among these ids of an ask's."""
    mark = id_on(approval_id, "")
    return [each.removeprefix(mark) for each in ids if each.startswith(mark)]


def shown_files(row: ApprovalLedgerDocument, files: Sequence[AskedFile]) -> list[AskFile]:
    """Return a call's files as its ask shows them."""
    return [
        AskFile(
            **file.model_dump(exclude={"id", "digest"}),
            id=id_on(row.approval_id, file.id),
            can_open=file.digest is not None,
            can_leave_out=row.tool_name in MAILS_WITH_FILES,
        )
        for file in files
    ]


def shown_made(files: Sequence[MadeFile]) -> list[AskFile]:
    """Return what GAIA made as its ask shows it."""
    where = {"workspace_path", "artifact_id", "image_url"}
    return [AskFile(**file.model_dump(exclude=where), can_open=True) for file in files]


async def files_asked(row: ApprovalLedgerDocument) -> list[AskedFile]:
    """Return the files a call sends, as they were when the user was asked about it."""
    asked = await logged_request(row.conversation_id, row.user_id, row.approval_id)
    return asked.description.files if asked is not None else []


async def can_leave_out(rows: Sequence[ApprovalLedgerDocument]) -> set[str]:
    """Return the ids of the files these calls can go without."""
    return {
        file.id
        for row in rows
        for file in shown_files(row, await files_asked(row))
        if file.can_leave_out
    }
