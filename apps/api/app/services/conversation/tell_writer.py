"""Write a tell's message from its facts, and report one that could not be written.

The send job (app.services.conversation.tell) and a caller that delivers the words itself
(a budget stop, a refused message) both write through here; this module never sends.
"""

from app.agents.llm.client import ainvoke_structured, metered_config
from app.agents.prompts.comms_prompts import tell_prompt
from app.constants.notifications import TELL_TASK
from app.models.message_models import CHAT_TURNS, MessageDict
from app.models.tell_models import Tell, WrittenTell
from app.services.conversation.metrics import TellOutcome, count_tell
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.turns_before import turns_before
from app.services.notification.link_buttons import link_button
from shared.py.wide_events import log


def report_tell_failed(tell: Tell, cause: BaseException) -> None:
    """Report, loudly, a message that could not be written: the user gets nothing and the team is alerted."""
    count_tell(TellOutcome.FAILED)
    log.error(
        "tell: the message could not be written and sent; nothing reached the user",
        tell_id=tell.id,
        user_id=tell.user_id,
        conversation_id=tell.conversation_id,
        facts=[fact.kind for fact in tell.facts],
        error=str(cause),
        error_type=type(cause).__name__,
    )


async def write_tell(tell: Tell) -> WrittenTell:
    """Have the comms voice write the message from the facts, for a caller that delivers it itself."""
    return await ainvoke_structured(
        WrittenTell,
        await _prompt(tell),
        label=TELL_TASK,
        config=metered_config(tell.user_id),
    )


async def _prompt(tell: Tell) -> str:
    """Render the facts, the buttons under the message and the chat they come from for the writer."""
    turns = await _recent_turns(tell.conversation_id, tell.user_id) if tell.conversation_id else []
    return tell_prompt(
        facts="\n".join(fact.model_dump_json() for fact in tell.facts),
        buttons=[link_button(link).label for link in tell.links],
        conversation="\n".join(
            f"{turn.role}: {turn.content}" for turn in CHAT_TURNS.validate_python(turns)
        ),
    )


async def _recent_turns(conversation_id: str, user_id: str) -> list[MessageDict]:
    """Return the conversation's recent turns, newest last."""
    log_port = runtime_ports().log
    state = await log_port.state(conversation_id, user_id)
    return await turns_before(log_port, conversation_id, user_id, state.head + 1)
