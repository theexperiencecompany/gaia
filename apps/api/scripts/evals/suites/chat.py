"""Chat suite: the capability cases, sent the way a user sends them.

A case enters as a chat message, so comms answers it or hands it to the executor and tells the user
what came back. The capability suite starts at the executor and so cannot see what that hand-over
costs, or whether the answer survives it. Cases and checks are the capability suite's own. What
setup.earlier_chat lists is said first, in a chat of its own.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, cast, override
import uuid

from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.providers import EvalConfig, ProviderConfig
from scripts.evals.core.runner import register_suite
from scripts.evals.core.types import Case, CaseRun
from scripts.evals.suites import capability
from scripts.evals.suites.quality import turns_for

if TYPE_CHECKING:
    from app.models.conversation_log_models import LoggedEntry
    from app.models.user_models import AuthenticatedUser
    from app.services.conversation.outcome import EntryOutcome

TURN_TIMEOUT_S = 240


def _cards(entries: Iterable[LoggedEntry]) -> list[dict[str, object]]:
    """Return every card the log shows, in order."""
    return [dict(card) for logged in entries for card in getattr(logged.entry, "tool_data", ())]


def calls_in(entries: Iterable[LoggedEntry]) -> list[dict[str, object]]:
    """Return every tool call the log shows a card for, in order, once each."""
    calls: dict[str, dict[str, object]] = {}
    for card in _cards(entries):
        announced = capability._announced_call({"tool_data": card})
        if announced is not None:
            calls.setdefault(announced[0] or uuid.uuid4().hex, announced[1])
    return list(calls.values())


def said_in(entries: Iterable[LoggedEntry]) -> list[str]:
    """Return what GAIA said after each of the user's messages: every bubble they read, not only the last."""
    from app.models.conversation_log_models import Reply, UserMessage

    said: list[list[str]] = []
    for logged in entries:
        if isinstance(logged.entry, UserMessage):
            said.append([])
        elif isinstance(logged.entry, Reply) and logged.entry.text and said:
            said[-1].append(logged.entry.text)
    return ["\n\n".join(bubbles) for bubbles in said]


class ChatTransport(capability.CapabilityTransport):
    """Sends each turn as a message and waits until everything it started has been answered."""

    @override
    async def _run_case(
        self, case: Case, tracker: EvalCostTracker, provider: ProviderConfig
    ) -> CaseRun:
        del tracker, provider
        from app.memory.chat_index import index_chat
        from app.services.conversation.runtime import runtime_ports
        from app.services.hil.preferences import update_hil_preferences
        from app.utils.auth_utils import build_user_context

        user_doc = await capability.mint_paying_user(apps=case.setup.get("apps") or ())
        await update_hil_preferences(user_doc.id, mode="always_allow")
        user = build_user_context(user_doc, auth_provider="workos")
        earlier = str(uuid.uuid4())
        for text in cast("list[str]", case.setup.get("earlier_chat") or []):
            await self._say(user, earlier, text)
        # A reply settles before its chat is searchable: index it here, or the case asks too early.
        await index_chat(earlier, user.user_id)
        conversation_id = str(uuid.uuid4())
        turns = turns_for(case)
        outcomes = [await self._say(user, conversation_id, turn) for turn in turns]
        failures = [o.settled.failure for o in outcomes if o.settled and o.settled.failure]
        entries: Sequence[LoggedEntry] = await runtime_ports().log.read_after(
            conversation_id, user.user_id, 0
        )
        answers = [
            said or f"[{outcome.failure or 'no answer'}]"
            for said, outcome in zip(said_in(entries), outcomes, strict=True)
        ]
        return CaseRun(
            case_id=case.id,
            messages=capability._to_messages(turns, answers),
            tool_calls=calls_in(entries),
            end_state=await capability._compute_end_state(
                case,
                user.user_id,
                answers[-1],
                [title for card in _cards(entries) for title in capability.events_shown(card)],
            ),
            text=answers[-1],
            # A reply the runtime could not write is an outage, not a wrong answer.
            error=failures[0].value if failures else None,
        )

    async def _say(self, user: AuthenticatedUser, conversation_id: str, text: str) -> EntryOutcome:
        """Send one message and wait for all it started to end."""
        from app.constants.chat import ConversationSource
        from app.models.conversation_send_models import SendMessageRequest
        from app.services.conversation.outcome import await_outcome
        from app.services.conversation.runtime import runtime_ports
        from app.services.conversation.send import submit_message

        accepted = await submit_message(
            conversation_id,
            user,
            SendMessageRequest(message_id=uuid.uuid4().hex, text=text),
            ConversationSource.WEB,
        )
        log = runtime_ports().log
        sent = next(
            entry
            for entry in await log.read_after(conversation_id, user.user_id, accepted.seq - 1)
            if entry.seq == accepted.seq
        )
        return await await_outcome(log, conversation_id, user.user_id, sent, TURN_TIMEOUT_S)


@register_suite("chat")
class ChatSuite(capability.CapabilitySuite):
    """The capability cases through comms."""

    name = "chat"
    project = "gaia-chat"
    label = "Chat"
    IN_A_CHAT = True

    def __init__(self, cfg: EvalConfig) -> None:
        super().__init__(cfg)
        self._transport = ChatTransport(cfg)

    @override
    def load_cases(self, cfg: EvalConfig) -> list[Case]:
        """Leave out what expects a notification: someone reading the chat is told in the reply instead."""
        return [
            case
            for case in super().load_cases(cfg)
            if "notifications" not in (case.expected.get("end_state") or {})
        ]
