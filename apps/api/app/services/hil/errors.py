"""Why a decision on an approval was refused."""

from http import HTTPStatus

from langchain_core.tools import ToolException

from app.utils.errors import AppError
from shared.py.approvals import ApprovalOutcome


class ApprovalRequestNotFoundError(AppError):
    """Raised (410) when an approval request has expired or was already resolved."""

    def __init__(self) -> None:
        super().__init__(
            message="Approval request expired or already resolved",
            status_code=HTTPStatus.GONE,
        )


class ApprovalRequestForbiddenError(AppError):
    """Raised (403) when an approval request belongs to a different user."""

    def __init__(self) -> None:
        super().__init__(
            message="Approval request belongs to another user",
            status_code=HTTPStatus.FORBIDDEN,
        )


class ToolAlwaysAsksError(AppError):
    """Raised (422) when "always allow" is asked of a call that asks every time."""

    def __init__(self) -> None:
        super().__init__(
            message="This action always asks for approval and can't be set to always allow",
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
        )


class LedgerDriftError(RuntimeError):
    """The ledger row was already settled when the log took the approval's decision."""

    def __init__(self, approval_id: str, outcome: ApprovalOutcome) -> None:
        super().__init__(
            f"ledger row {approval_id} was not pending when the log decided it {outcome}"
        )


class LedgerWakeUndeliveredError(RuntimeError):
    """An outcome wake had no Redis to land in, so the agent would never learn it."""

    def __init__(self, approval_id: str, outcome: str) -> None:
        super().__init__(f"no Redis client: the {outcome} wake for {approval_id} cannot be sent")


class NothingDoneError(Exception):
    """An approved call raised it knowing it had changed nothing, so the ledger records a failure, never an unknown."""


class UnknownResumeOwnerError(RuntimeError):
    """An approved row names a background owner no resume knows how to continue."""

    def __init__(self, approval_id: str, owner_run_type: str | None) -> None:
        super().__init__(f"approval {approval_id} names unknown owner {owner_run_type!r}")


class ResumeNotQueuedError(RuntimeError):
    """The approved owner's continuation could not be queued, so nothing would continue it."""

    def __init__(self, approval_id: str, owner_run_type: str | None) -> None:
        super().__init__(f"the {owner_run_type} resume for approval {approval_id} was not queued")


class OpenItemRefusedError(ToolException):
    """An answer to an open item that cannot be given: the chat agent reads why and answers again."""


class ApprovalArgsNotEditableError(AppError):
    """Raised (422) when a decision carries changed args for a call whose tool takes none."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(
            message=f"{tool_name} can't be changed before approving it",
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
        )
