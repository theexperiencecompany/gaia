"""ask_user: the executor's one way to wait on something only the user can give.

The call ends the run (the executor graph's turn_ending) with what it has so far and the
question as its result.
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
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.models.agent_config import get_user_id, read_agent_configurable
from app.models.task_ask_models import AskMail, AskOption
from app.models.wait_models import WaitDocument
from app.services.hil.notify import notify_question_pending
from app.services.question_service import ask_question, list_in_short
from app.services.wait_service import wait_for_user

#: What an ask is about, when GAIA did not say what came up.
_ABOUT = "This is about {about}."


class AskUserArgs(BaseModel):
    """The question ask_user puts to the user, as the model sent it."""

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    #: What came up; None when the question says it all.
    happened: Annotated[str, StringConstraints(strip_whitespace=True)] | None = None
    about: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    choices: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] | None = (
        None
    )

    @property
    def worded(self) -> str:
        """The question as the user reads it: what came up, then its choices as one: "Work, Personal or Family?"."""
        asked = f"{self.happened} {self.question}" if self.happened else self.question
        if not self.choices:
            return asked
        *rest, last = self.choices
        offered = f"{', '.join(rest)} or {last}" if rest else last
        return f"{asked} {offered}?"


@tool(
    ASK_USER_TOOL_NAME,
    description=(
        "Ask the user the one thing only they can give, and wait for it: a missing integration, "
        "a choice between resources you found, a login, a payment or plan choice. This ends "
        "the run; their answer continues it, with everything you did so far, so do every step "
        "you can before asking. Call it alone, never beside other calls, and never to report a "
        "result: a finished run calls finish_task. An app that would only add to an answer you "
        "already have is not worth waiting for: finish with what you have and say what is left out."
    ),
)
async def ask_user(
    so_far: Annotated[
        str,
        "What the request asked for that you already have or did, in full, as finish_task's "
        "result would give it: the answer, the list, what you created. In a chat the user reads it "
        "before the question, and what you leave out is lost. Empty only when there is nothing yet.",
    ],
    question: Annotated[
        str,
        "One concrete question in the user's words, 120 characters at most. It must make sense read "
        "alone: a run nobody is watching sends only the question. Never two questions.",
    ],
    about: Annotated[
        str,
        "The one name the question is about, as the user would say it: 'WHOOP', 'Snapchat', "
        "'the dentist booking'. A reply naming it answers this question.",
    ],
    config: RunnableConfig,
    happened: Annotated[
        str | None,
        "What came up, as one short sentence read right before the question: 'Notion has two "
        "workspaces called Acme.' Say it to them, never about runs, notes or searches of yours: "
        "'I found no dates for the visit.' Leave it out when the question says it all.",
    ] = None,
    choices: Annotated[
        list[str] | None, "The options to pick from, when the answer is one of a few."
    ] = None,
    compare: Annotated[
        list[AskOption] | None,
        "The same choices side by side, when facts tell them apart: each with the 2 to 4 facts that "
        "decide it, the same ones in the same order for every choice, a few words each: name "
        "'Riverside', facts Price: $2,100 and From the hotel: 6 min walk.",
    ] = None,
    heard: Annotated[
        AskMail | None,
        "When somebody's message raised this: who wrote it (from_name), in which app (app, its "
        "integration id, like 'slack'), the few words that ask (said) and the whole message (body), "
        "both copied letter for letter. The user reads it before the question.",
    ] = None,
    resume_when_connected: Annotated[
        str | None,
        "The integration id (e.g. 'notion') whose connection answers the question, so "
        "connecting it continues the run with no message needed.",
    ] = None,
) -> str:
    """Keep the question as what the run waits on, and return it after what the run already has."""
    if choices is not None and not all(choice.strip() for choice in choices):
        raise ToolException("Each choice needs words; leave out the blank one.")
    try:
        args = AskUserArgs(question=question, happened=happened, about=about, choices=choices)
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
    if run.conversation_id and run.stream_id:
        waiting = await approval_ledger_repository.find_waiting_from_run(
            run.conversation_id, run.stream_id
        )
        if waiting is not None:
            raise ToolException(
                f"The user was already asked to approve {waiting.summary}; that ask is this "
                "run's question. Do not ask about it again: finish, saying the run waits on it."
            )

    @unit_of_work
    async def ask() -> tuple[WaitDocument, WaitDocument | None]:
        """Keep the question, and the wait for its integration to connect, in one commit."""
        asked = await ask_question(
            run,
            user_id,
            args.worded,
            about=args.about,
            choices=args.choices or (),
            connects_integration=integration.id if integration is not None else None,
        )
        if asked is None:
            raise ToolException(
                "This run has nobody to ask. Finish with finish_task and say in the result what "
                "is missing."
            )
        if args.happened or so_far.strip() or heard is not None or compare:
            await list_in_short(
                asked,
                happened=args.happened or _ABOUT.format(about=args.about),
                question=args.question,
                found=so_far.strip() or None,
                heard=heard,
                options=compare or (),
            )
        connection = None
        if integration is not None:
            connection = await wait_for_user(
                run, user_id, WaitCondition.INTEGRATION_CONNECTED, integration.id, integration.name
            )
        return asked, connection

    asked, connection = await ask()
    try:
        await notify_question_pending(asked, connection, task_run_id=run.task_run_id)
    except Exception:
        # Undelivered, it must not hold its owner's runs for days; the run's failure retries the ask.
        await _withdraw(asked, connection)
        raise
    done = so_far.strip()
    return f"{done}\n\n{args.worded}" if done else args.worded


@unit_of_work
async def _withdraw(asked: WaitDocument, connection: WaitDocument | None) -> None:
    """Take back the question and the connection wait this call kept for it."""
    await wait_repository.take(asked)
    if connection is not None:
        await wait_repository.take(connection)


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
