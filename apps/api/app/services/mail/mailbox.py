"""The mailbox a mail send acts as, opened to read what that send would deliver."""

from contextlib import AbstractContextManager, nullcontext
from urllib.parse import quote

from app.agents.tools.execute.account_choice import choose_account
from app.models.execute_models import DispatchError
from app.services.composio.account_scope import account_scope


async def sending_mailbox(
    user_id: str, tool_name: str, account: str | None
) -> AbstractContextManager[None]:
    """Return the scope whose proxy calls act as the account the tool would send from.

    account names it, None the toolkit's primary. Raises LookupError for one the user
    never connected.
    """
    choice = await choose_account(user_id, tool_name, account)
    if isinstance(choice, DispatchError):
        raise LookupError(choice.detail)
    return account_scope(choice.selection) if choice else nullcontext()


def path_segment(resource_id: str) -> str:
    """Escape an id into one path segment, so no id can reach another endpoint."""
    return quote(resource_id, safe="")  # pragma: no mutate -- added letters are always safe
