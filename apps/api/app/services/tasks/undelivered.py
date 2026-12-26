"""The mails of a task that reached nobody, as the user is shown and asked about them.

A mail a user said yes to is only done once somebody has it. One Gmail refused, or one that came
back, keeps its task open until it went to another address or the user left it out.
"""

from collections.abc import Mapping, Sequence
from typing import Final

from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.tasks import NO_SUCH_ADDRESS, MailFate, MailTrouble, TaskNeed
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.conversation_log_models import ApprovalRequested
from app.models.hil_models import ApprovalLedgerDocument
from app.models.task_ask_models import AskSentMail
from app.models.task_models import TaskAsk
from app.services.conversation.work_log import logged_requests
from app.services.hil.second_try import name_on
from shared.py.approvals import ActionResult

#: Each trouble beside the address it is about, and as a sentence of its own.
_BESIDE: Final[dict[MailTrouble, str]] = {
    MailTrouble.NO_SUCH_ADDRESS: "{to} doesn't exist",
    MailTrouble.INBOX_FULL: "The inbox of {to} is full",
    MailTrouble.TURNED_AWAY: "The mail server of {to} refused it",
    MailTrouble.TOO_LARGE: "It's too large to send",
    MailTrouble.LIMIT: "Gmail sends no more for you today",
    MailTrouble.SIGNED_OUT: "Gmail is signed out",
    MailTrouble.CHANGED: "The draft changed after you said yes",
    MailTrouble.UNSURE: "Gmail never said if it went out, so look in Sent first",
}
_SAID: Final[dict[MailTrouble, str]] = {
    MailTrouble.NO_SUCH_ADDRESS: NO_SUCH_ADDRESS,
    MailTrouble.INBOX_FULL: "Their inbox is full.",
    MailTrouble.TURNED_AWAY: "Their mail server refused it.",
}
#: What is known of one nobody gave a reason for.
_NO_REASON: Final[dict[MailFate, str]] = {
    MailFate.RETURNED: "It came back",
    MailFate.REFUSED: "Gmail didn't send it",
}
#: What some of them did, said of one or of several.
_DID: Final[dict[MailFate, str]] = {
    MailFate.RETURNED: "came back",
    MailFate.REFUSED: "didn't go out",
    MailFate.UNSURE: "may not have gone out",
}
_FOUND_ANOTHER: Final = "I found another address."
_AGAIN: Final = "Send again"
_THERE, _TO_EACH = "Send it to {to}?", "Send them to these addresses?"


async def asks_about_mails(
    user_id: str, pending: Mapping[str, Sequence[ApprovalLedgerDocument]]
) -> dict[str, TaskAsk]:
    """Return what each task with a mail that reached nobody asks, with its whole list, by task.

    One whose approvals are about something else asks those first, so it has none.
    """
    asks: dict[str, TaskAsk] = {}
    for task_id, rows in (
        await approval_ledger_repository.mails_of_tasks_with_trouble(user_id)
    ).items():
        again = {row.replaces_id: row for row in pending.get(task_id, []) if row.replaces_id}
        waiting = pending.get(task_id, [])
        if len(again) == len(waiting):
            asks[task_id] = await _ask_of(task_id, _asked_together(rows), again)
    return asks


def _asked_together(rows: Sequence[ApprovalLedgerDocument]) -> list[ApprovalLedgerDocument]:
    """Leave the mails one run asked for that has one nobody got, so a weekly round is not told with all before it.

    One sent again belongs with the round of the one it stands in for.
    """
    known = {row.approval_id: row for row in rows}

    def round_of(row: ApprovalLedgerDocument) -> str | None:
        while row.replaces_id is not None and row.replaces_id in known:
            row = known[row.replaces_id]
        return row.proposing_run_id

    left = [row for row in rows if row.undelivered_settled_at is None]
    lost = {round_of(row) for row in left if row.undelivered_at is not None}
    return [row for row in left if round_of(row) in lost]


def sent_again(ask: TaskAsk, mails: TaskAsk) -> TaskAsk:
    """Ask for a yes to sending mails that reached nobody somewhere else, with what became of the first try."""
    [first, *others] = ask.actions
    return ask.model_copy(
        update={
            "happened": mails.happened,
            "because": mails.because,
            "prompt": _TO_EACH if others or first.to is None else _THERE.format(to=first.to),
            "mails": mails.mails,
        }
    )


async def _ask_of(
    task_id: str,
    rows: Sequence[ApprovalLedgerDocument],
    again: Mapping[str, ApprovalLedgerDocument],
) -> TaskAsk:
    asked: dict[str, ApprovalRequested] = {}
    for chat_id in {row.conversation_id for row in rows}:
        ids = [row.approval_id for row in rows if row.conversation_id == chat_id]
        asked |= await logged_requests(chat_id, rows[0].user_id, ids)
    mails = [_mail(row, asked.get(row.approval_id), again.get(row.approval_id)) for row in rows]
    lost = [mail for mail in mails if mail.trouble is not None]
    whys = {row.undelivered_why for row in rows if row.undelivered_at is not None}
    needs_address = all(_needs_address(row) for row in rows if row.undelivered_at is not None)
    return TaskAsk(
        task_id=task_id,
        kind=TaskNeed.UNDELIVERED,
        id=lost[0].id,
        happened=_what_happened(lost, arrived=len(mails) - len(lost)),
        prompt=_question(lost, needs_address=needs_address),
        # Only sending it again puts the others right, so that is an answer to press.
        choices=[] if needs_address else [_AGAIN],
        app=GMAIL_INTEGRATION_ID,
        because=_because(whys, has_another=bool(again)),
        asked_at=max(row.undelivered_at for row in rows if row.undelivered_at is not None),
        mails=[*lost, *(mail for mail in mails if mail.trouble is None)],
    )


def _fate(row: ApprovalLedgerDocument) -> MailFate:
    if row.undelivered_at is None:
        return MailFate.WENT_OUT
    if row.action is ActionResult.EXECUTED:
        return MailFate.RETURNED
    return MailFate.UNSURE if row.action is ActionResult.UNKNOWN else MailFate.REFUSED


def _needs_address(row: ApprovalLedgerDocument) -> bool:
    """Whether another address puts it right; anything else is only a matter of sending it again."""
    if row.undelivered_why is None:
        return _fate(row) is MailFate.RETURNED
    return row.undelivered_why is MailTrouble.NO_SUCH_ADDRESS


def _mail(
    row: ApprovalLedgerDocument,
    asked: ApprovalRequested | None,
    again: ApprovalLedgerDocument | None,
) -> AskSentMail:
    to = (asked.description.to if asked is not None else None) or row.summary
    fate = _fate(row)
    why = row.undelivered_why
    return AskSentMail(
        id=row.approval_id,
        name=name_on(asked.description) if asked is not None else None,
        to=to,
        fate=fate,
        sent_at=row.executing_started_at if row.action is ActionResult.EXECUTED else None,
        trouble=_BESIDE[why].format(to=to) if why is not None else _NO_REASON.get(fate),
        again_id=again.approval_id if again is not None else None,
    )


def _what_happened(lost: Sequence[AskSentMail], *, arrived: int) -> str:
    """Say how many went out and which did not: "4 went out. Jonas's came back."."""
    fates = {mail.fate for mail in lost}
    # Of several kinds, the one that claims least is true of all of them.
    fate = next(each for each in (MailFate.UNSURE, MailFate.REFUSED, *fates) if each in fates)
    what = _DID[fate]
    if len(lost) == 1:
        [mail] = lost
        whose = f"{mail.name}'s" if mail.name is not None else f"The one to {mail.to}"
        # With no other beside it, "Jonas's" is not yet said to be a mail.
        whole = whose if arrived else whose.replace("The one", "The email")
        email = " email" if mail.name is not None and not arrived else ""
        said = f"{whole}{email} {what}."
    else:
        said = f"{len(lost)} {what}."
    return f"{arrived} went out. {said}" if arrived else said


def _question(lost: Sequence[AskSentMail], *, needs_address: bool) -> str:
    """Ask for what puts it right: the address it should have had, or a yes to sending it again."""
    if len(lost) > 1:
        return "Where should they go instead?" if needs_address else "Send them again?"
    if not needs_address:
        return "Send it again?"
    name = lost[0].name
    return f"What's {name}'s right address?" if name is not None else "What's the right address?"


def _because(whys: set[MailTrouble | None], *, has_another: bool) -> str | None:
    """Say why nobody has it, when they all share one reason, and that GAIA found where it can go."""
    [why, *others] = whys
    said = _SAID.get(why, f"{_BESIDE[why]}.") if why is not None and not others else None
    parts = [part for part in (said, _FOUND_ANOTHER if has_another else None) if part]
    return " ".join(parts) or None
