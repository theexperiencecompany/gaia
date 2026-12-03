"""The user's consent read from their own words this turn, for a call that would otherwise ask.

A few always-ask tools carry the user's words in their arguments: a standing permission's
grant, a revoke's request, the text a save adds to their instructions. Such a call runs with
no card when those words are, verbatim, in a message the user sent that the run's work
answers. The words are read from the conversation log, never taken on the model's say-so.
"""

from collections.abc import Awaitable, Callable, Mapping
import re

from pydantic import BaseModel

from app.agents.tools.account_tools import GrantStandingPermissionArgs, RevokeStandingPermissionArgs
from app.constants.hil import (
    CONSENT_MIN_WORDS,
    GRANT_STANDING_PERMISSION_TOOL,
    REVOKE_STANDING_PERMISSION_TOOL,
    UPDATE_USER_INSTRUCTIONS_TOOL,
)
from app.models.conversation_log_models import UserMessage
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.work_log import work_of_run
from app.services.user_instructions_service import get_instructions_record

_NOT_A_WORD = re.compile(r"\W+")

WordsOf = Callable[[str, Mapping[str, object]], Awaitable[str]]


class _InstructionsSave(BaseModel):
    """The arguments of an update_user_instructions call that its consent reads."""

    scope: str
    content: str
    based_on_revision: int


async def _grant_words(_user_id: str, args: Mapping[str, object]) -> str:
    return GrantStandingPermissionArgs.model_validate(args).grant


async def _revoke_words(_user_id: str, args: Mapping[str, object]) -> str:
    return RevokeStandingPermissionArgs.model_validate(args).words


async def _added_instruction_words(user_id: str, args: Mapping[str, object]) -> str:
    """Return the text a save appends to the current instructions; empty when it changes what is there."""
    save = _InstructionsSave.model_validate(args)
    content = save.content.strip()
    current = await get_instructions_record(user_id, save.scope)
    kept = current.content.strip()
    if save.based_on_revision != current.revision or not content.startswith(kept):
        # Equivalent under mutation: any text shorter than CONSENT_MIN_WORDS consents to nothing.
        return ""  # pragma: no mutate
    return content[len(kept) :]


#: The tools a user's same-turn words can consent to, and where each carries those words.
CONSENT_WORDS: Mapping[str, WordsOf] = {
    GRANT_STANDING_PERMISSION_TOOL: _grant_words,
    REVOKE_STANDING_PERMISSION_TOOL: _revoke_words,
    UPDATE_USER_INSTRUCTIONS_TOOL: _added_instruction_words,
}


async def said_this_turn(
    tool_name: str,
    args: Mapping[str, object],
    *,
    user_id: str,
    conversation_id: str,
    stream_id: str,
) -> bool:
    """Return whether the call's words are the user's own, sent in a message its run answers."""
    words_of = CONSENT_WORDS.get(tool_name)
    if words_of is None:
        return False
    words = _plain(await words_of(user_id, args))
    if len(words.split()) < CONSENT_MIN_WORDS:
        return False
    said = await _answered_messages(conversation_id, user_id, stream_id)
    return any(words in _plain(text) for text in said)


async def _answered_messages(conversation_id: str, user_id: str, stream_id: str) -> list[str]:
    """Return the text of the user messages the run's live work answers, read from the log."""
    log = runtime_ports().log
    try:
        task_id = await work_of_run(conversation_id, user_id, stream_id)
    except LookupError:
        return []
    state = await log.state(conversation_id, user_id)
    work = next(item for item in state.work if item.task_id == task_id)
    # Equivalent under mutation: reading from earlier only adds messages the answers filter drops.
    entries = await log.read_after(  # pragma: no mutate
        conversation_id, user_id, work.cause_from - 1
    )
    return [
        logged.entry.text
        for logged in entries
        if isinstance(logged.entry, UserMessage) and logged.entry.id in work.answers
    ]


def _plain(text: str) -> str:
    """Return text as lowercase words, each padded by one space, so a match is whole words."""
    # Equivalent under mutation: both sides of a match pass through here, so any one case works.
    words = _NOT_A_WORD.sub(" ", text.lower()).strip()  # pragma: no mutate
    return f" {words} "
