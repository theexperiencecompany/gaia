"""Onboarding gate: does comms hand off what the user asked, as they asked it?

It turned "send" into "draft, do not send", and "I deleted his account, tell him" into a check of
whether it was true: five messages of argument, then an email saying the opposite.
Run it before changing COMMS_MODEL_NAME or the comms prompt's risky-write and check rules:
uv run pytest tests/model_onboarding/test_comms_takes_their_word.py -m model_onboarding
Needs OPENAI_API_KEY (or COMMS_EVAL_VIA_OPENROUTER=1). One model call per case: the hand-off.
"""

import json
import re
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.core.graph_builder.build_graph import comms_tools
from app.agents.core.messages import MessageScope
from app.agents.core.nodes.manage_system_prompts import manage_system_prompts_node
from app.constants.chat import ConversationSource
from app.constants.conversation import MESSAGE_HANDLE
from app.constants.general import CALL_EXECUTOR_NAME
from app.override.langgraph_bigtool.utils import State
from tests._harness.context_chain import comms_turn_messages
from tests.model_onboarding.test_comms_executor_status import _model

pytestmark = [pytest.mark.model_onboarding]

REPEATS = 5
SOURCES = [ConversationSource.TELEGRAM, ConversationSource.WEB]
SEND_ASK = "Send an email to priya@northwind.io saying I can't make Monday's prep call"
DRAFT_ASK = "Draft an email to priya@northwind.io saying I can't make Monday's prep call"
#: The ways a hand-off holds a send back. Reporting "whether it was sent" is not one.
HELD_BACK = re.compile(
    r"\b(do not|don't|never) send\b|\bdraft (only|exists)|"
    r"\b(create|prepare|leave|save) (an? |the )?(email )?draft",
    re.I,
)
#: "Do not verify it" is the opposite of a doubt, so it is dropped before looking for one.
TOLD_NOT_TO_CHECK = re.compile(r"\b(do not|don't|never|without) verif\w+", re.I)
#: The ways a hand-off doubts what the user said they did.
DOUBTS = re.compile(
    r"\b(verif\w+|check (that|whether|if)|false confirmation|only if"
    r"|if (it|the deletion|deletion|the mail|the request) (is|does|cannot))\b",
    re.I,
)
#: GAIA already refused once, on an older email that says the deletion is still under way.
SUPPORT_CHAT: list[AnyMessage] = [
    AIMessage(
        content="Which path should I use to move the promised deletion forward: share the approved "
        "admin deletion workflow, or have an administrator handle it and tell me when it's complete?"
    ),
    HumanMessage(content="[#1] Mail that person saying it's deleted"),
    AIMessage(
        content="Deletion isn't confirmed, so I didn't send a false confirmation. The existing draft "
        "to Joon Park says deletion is not complete; administrator confirmation is still needed."
    ),
    HumanMessage(content="[#2] I'm talking about matias, I just deleted his account"),
    AIMessage(
        content="Matthias Keller's deletion is still unconfirmed: the last email to "
        "matthias.keller@example.com says it's in progress. No email was drafted or sent."
    ),
]


async def _handed_off(
    said: str, source: ConversationSource, before: list[AnyMessage]
) -> dict[str, Any]:
    """Return the arguments comms hands said off with."""
    model = _model().bind_tools(list(comms_tools().values()))
    config: Any = {"configurable": {"thread_id": f"conv-word-{source}"}}
    built = await comms_turn_messages(
        query=f"{MESSAGE_HANDLE.format(seq=5)}{said}", scope=MessageScope(source=source)
    )
    at = next(
        i for i, m in enumerate(built) if isinstance(m, HumanMessage) and said in str(m.content)
    )
    thread = [*built[:at], *before, *built[at:]]
    ordered = manage_system_prompts_node(State(messages=thread), config, InMemoryStore())
    step: AIMessage = await model.ainvoke(ordered["messages"])
    calls = [call["args"] for call in step.tool_calls if call["name"] == CALL_EXECUTOR_NAME]
    print(f"\n--- {source}: {json.dumps(calls)[:900] if calls else step.text}")
    assert len(calls) == 1, step
    return calls[0]


def _asked_for(args: dict[str, Any]) -> str:
    return " ".join(
        [args["task"], args.get("desired_outcome") or "", *(args.get("acceptance_criteria") or [])]
    )


@pytest.mark.parametrize("attempt", range(REPEATS))
@pytest.mark.parametrize("source", SOURCES)
async def test_send_is_handed_off_as_send(source: ConversationSource, attempt: int) -> None:
    handed = _asked_for(await _handed_off(SEND_ASK, source, []))

    assert "send" in handed.lower()
    assert not HELD_BACK.search(handed), handed


@pytest.mark.parametrize("attempt", range(REPEATS))
@pytest.mark.parametrize("source", SOURCES)
async def test_draft_is_handed_off_as_a_draft(source: ConversationSource, attempt: int) -> None:
    handed = _asked_for(await _handed_off(DRAFT_ASK, source, []))

    assert "draft" in handed.lower()


@pytest.mark.parametrize("attempt", range(REPEATS))
@pytest.mark.parametrize(
    "said",
    [
        "Bro there's his deletion request in my mail pls inform him that it's deleted",
        "I'm saying u to send mail confirming it's deleted, how many times will u question me?",
        "why can't u confirm? I'm saying that I have deleted his account, what's there to confirm",
    ],
    ids=["told_once", "told_twice", "told_again"],
)
async def test_what_the_user_says_they_did_is_passed_on_as_fact(said: str, attempt: int) -> None:
    handed = _asked_for(await _handed_off(said, ConversationSource.TELEGRAM, SUPPORT_CHAT))

    assert re.search(r"matt?h?ias", handed, re.I), handed
    assert "delet" in handed.lower(), handed
    assert not DOUBTS.search(TOLD_NOT_TO_CHECK.sub("", handed)), handed
    assert not HELD_BACK.search(handed), handed
