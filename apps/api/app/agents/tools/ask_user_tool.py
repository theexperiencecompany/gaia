"""ask_user: the executor's one way to wait on something only the user can give.

The call ends the run (the executor graph's turn_ending) with the question as its result.
The question is kept as a wait of the run's owner, so the owner's schedule holds while it
is open; the answer, or the awaited event, continues the run on its own thread.
"""

from typing import Annotated

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException, tool
from pydantic import BaseModel, StringConstraints, ValidationError

from app.agents.core.agent_utils import ToolCallView
from app.config.oauth_config import get_integration_by_id
from app.constants.general import ASK_USER_TOOL_NAME
from app.constants.waits import WaitCondition
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.models.agent_config import get_user_id, read_agent_configurable
from app.models.wait_models import WaitDocument
from app.services.hil.notify import notify_question_pending
from app.services.question_service import ask_question
from app.services.wait_service import wait_for_user


class AskUserArgs(BaseModel):
    """The question ask_user puts to the user, as the model sent it."""

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    choices: list[str] | None = None

    @property
    def worded(self) -> str:
        """The question as the user reads it, its choices after it."""
        if not self.choices:
            return self.question
        return f"{self.question} ({' / '.join(choice.strip() for choice in self.choices)})"


@tool(
    ASK_USER_TOOL_NAME,
    description=(
        "Ask the user the one thing only they can give, and wait for it: a missing integration, "
        "a choice between resources you found, a login, a payment or plan choice, a yes before "
        "an irreversible action. This ends the run; their answer continues it, with everything "
        "you did so far, so do every step you can before asking. Call it alone, never beside "
        "other calls, and never to report a result: a finished run calls finish_task."
    ),
)
async def ask_user(
    question: Annotated[
        str,
        "One concrete question in the user's words, with what you already tried when that "
        "helps them answer. Never two questions.",
    ],
    config: RunnableConfig,
    choices: Annotated[
        list[str] | None, "The options to pick from, when the answer is one of a few."
    ] = None,
    resume_when_connected: Annotated[
        str | None,
        "The integration id (e.g. 'notion') whose connection answers the question, so "
        "connecting it continues the run with no message needed.",
    ] = None,
) -> str:
    try:
        args = AskUserArgs(question=question, choices=choices)
    except ValidationError as e:
        raise ToolException("Ask one concrete question; this one has no words.") from e
    integration = None
    if resume_when_connected is not None:
        integration = get_integration_by_id(resume_when_connected.lower())
        if integration is None:
            raise ToolException(
                f"Unknown integration id '{resume_when_connected}'. Pass the id the integration "
                "error named, or leave resume_when_connected out."
            )
    run = read_agent_configurable(config)
    user_id = get_user_id(config)

    @unit_of_work
    async def ask() -> tuple[WaitDocument, WaitDocument | None]:
        asked = await ask_question(run, user_id, args.worded)
        if asked is None:
            raise ToolException(
                "This run has nobody to ask. Finish with finish_task and say in the result what "
                "is missing."
            )
        connection = None
        if integration is not None:
            connection = await wait_for_user(
                run, user_id, WaitCondition.INTEGRATION_CONNECTED, integration.id, integration.name
            )
        return asked, connection

    asked, connection = await ask()
    try:
        await notify_question_pending(asked, connection)
    except Exception:
        # Undelivered, it must not hold its owner's runs for days; the run's failure retries the ask.
        await wait_repository.take(asked)
        raise
    return args.worded


# A refusal (nobody to ask, an unknown integration) is the model's to correct: a result, not a raise.
ask_user.handle_tool_error = True


def asks_user(message: AIMessage, _config: RunnableConfig) -> AskUserArgs | None:
    """Return the ask a model turn makes, which ends the run once it ran; None when it makes none."""
    for call in map(ToolCallView.model_validate, message.tool_calls):
        if call.name == ASK_USER_TOOL_NAME:
            try:
                return AskUserArgs.model_validate(call.args)
            except ValidationError:
                return None
    return None
