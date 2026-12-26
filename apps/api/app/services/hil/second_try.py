"""A mail sent again after one the user had allowed reached nobody: always asked, and known as that mail's second try."""

from app.constants.hil import GMAIL_SENDING_TOOLS
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.hil_models import ApprovalDescription, ApprovalProposal
from app.services.conversation.work_log import logged_requests
from app.services.mail.greeting import greeted_in


def name_on(description: ApprovalDescription) -> str | None:
    """Return who a mail greets by name; None when it greets nobody or is no mail."""
    letter = next((each.written for each in description.details if each.written), None)
    return greeted_in(letter) if letter is not None else None


async def is_a_second_try(tool_name: str, conversation_id: str) -> bool:
    """Whether a mail is sent while an earlier one of the chat's is still undelivered: its address is a new one."""
    if tool_name not in GMAIL_SENDING_TOOLS:
        return False
    return bool(await approval_ledger_repository.undelivered(conversation_id))


async def replaced_by(
    proposal: ApprovalProposal, description: ApprovalDescription, amends: str | None
) -> str | None:
    """Return the undelivered mail this call sends again; None when it is another mail altogether.

    It is the one the call names, else the one to the same person. A mail that greets nobody by name
    is only told apart when there is no other.
    """
    if proposal.owner_run_type != "task" or proposal.tool_name not in GMAIL_SENDING_TOOLS:
        # Only a task keeps what became of its mails.
        return None
    waiting = await approval_ledger_repository.undelivered(proposal.conversation_id)
    if not waiting:
        return None
    ids = [row.approval_id for row in waiting]
    if amends in ids:
        return amends
    asked = await logged_requests(proposal.conversation_id, proposal.user_id, ids)
    names = {id_: name_on(asked[id_].description) if id_ in asked else None for id_ in ids}
    name = name_on(description)
    same = [id_ for id_ in ids if name is not None and names[id_] == name]
    nameless = [id_ for id_ in ids if name is None or names[id_] is None]
    if same:
        return same[0]
    return nameless[0] if len(nameless) == 1 else None
