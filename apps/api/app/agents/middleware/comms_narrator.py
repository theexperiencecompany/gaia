"""Slim Turn-2 Comms Narrator middleware and zero-LLM simple confirmations.

Comms Turn 1 stays on the primary Comms model with its full tool set. When Comms wakes
purely to narrate a verified finished-work report with no open user messages, pending
approvals, errors, file attachments, or tool calls needed:
1. Tier A returns a casing-matched zero-LLM confirmation for an unambiguous plain
   single create_todo write with zero extra fields.
2. Tier B invokes direct OpenAI gpt-6-luna (reasoning off, zero tools) with a static,
   cross-user-cacheable system prompt (>= 1,050 tokens, 12h explicit breakpoint) plus
   compact user style, channel, recent ask, and finished-work context.

Every ineligible or uncertain case fails closed to full Comms.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
import json
import re
from typing import Final, Literal, cast, override
from uuid import uuid4

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.language_models import BaseChatModel, LanguageModelLike
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.agents.context.slots import PRESENCE_NOTE_MARKER, PromptSlot, has_marker, slot_of
from app.agents.core.comms_ledger import still_open
from app.agents.llm.client import LLMInvokeOptions, ainvoke_llm
from app.agents.llm.lane import ModelLane
from app.agents.llm.multimodal import extract_text_content
from app.agents.prompts.comms_prompts import (
    BANNED_LITERALS_LINE_PREFIX,
    GAIA_PERSONA,
    GAIA_VOICE,
    WHAT_WAS_MADE,
)
from app.agents.prompts.user_instructions_prompts import USER_INSTRUCTIONS_TAG
from app.config.settings import settings
from app.constants.chat import UI_SOURCES, ConversationSource
from app.constants.conversation import (
    DECIDED_APPROVALS_NOTE,
    USER_MESSAGE_OPENING,
    WORK_CARDS_NOTE,
    WORK_DONE_NOTE,
    WORK_FILES_NOTE,
)
from app.constants.general import COMMS_AGENT_NAME
from app.constants.llm import (
    COMMS_MODEL_NAME,
    FINISH_BESIDE_RETURNED,
    LANE_FIELD_ID,
    OPENAI_AGENT_MODEL_NAME,
    LLMProviderName,
)
from app.constants.log_tags import LogTag
from app.models.agent_models import (
    AgentConfigurable,
    agent_configurable,
    current_run_config,
)
from app.services.conversation.comms_input import SYSTEM_EVENT_NOTE_MARKER
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER
from shared.py.wide_events import log

ModelCallHandler = Callable[[ModelRequest], Awaitable[ModelResponse]]

#: Cheap narration model invoked on eligible Turn-2 ``WorkFinished`` runs.
COMMS_NARRATOR_MODEL_NAME: Final[str] = OPENAI_AGENT_MODEL_NAME
#: Minimum static prompt token floor so OpenAI's 1,024-token prompt cache always engages.
COMMS_NARRATOR_MIN_CACHE_TOKENS: Final[int] = 1_050
#: Above this report size, fall back to full Comms so complex long reports are never clipped.
COMMS_NARRATOR_MAX_REPORT_CHARS: Final[int] = 3_000
#: Max characters kept for prior user/assistant turns before the latest ask.
_PRIOR_CONTEXT_MAX_CHARS: Final[int] = 1_200
#: Max characters kept for the latest user ask.
_LATEST_ASK_MAX_CHARS: Final[int] = 4_000
#: Max characters for Tier-A simple user ask and todo title.
_FAST_PATH_MAX_ASK_CHARS: Final[int] = 100
_FAST_PATH_MAX_TITLE_CHARS: Final[int] = 120

_WORK_DONE_PREFIX: Final[str] = WORK_DONE_NOTE.split("{report}", maxsplit=1)[0]
_WORK_CARDS_PREFIX: Final[str] = WORK_CARDS_NOTE.split("{cards}", maxsplit=1)[0]
_WORK_FILES_PREFIX: Final[str] = WORK_FILES_NOTE.split("{paths}", maxsplit=1)[0]
_DECIDED_APPROVALS_PREFIX: Final[str] = DECIDED_APPROVALS_NOTE.split("{decisions}", maxsplit=1)[0]
_BESIDE_RETURNED_HEADER: Final[str] = FINISH_BESIDE_RETURNED.split("{results}", maxsplit=1)[
    0
].strip()

#: Outcome markers embedded by ``outcome_delivery_note`` that disqualify narration without tools.
_OUTCOME_NOT_VERIFIED: Final[str] = "Outcome: NOT verified"
_OUTCOME_AWAITS_ANSWER: Final[str] = "Outcome: it waits on their answer"
_OUTCOME_DONE_VERIFIED: Final[str] = "Outcome: done, verified."

#: Reports hinting at expired auth / missing connection need full Comms (which can call_executor).
_RECONNECT_SIGNAL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:reconnect|re-?authenticate|token\s+expired|auth\s+expired|oauth\s+expired|"
    r"expired\s+credentials?|not\s+connected|connect_integration|needs?\s+to\s+be\s+connected)\b",
    re.IGNORECASE,
)

#: Requests asking for interactive inline OpenUI charts/widgets stay on full Comms (get_openui_spec).
_OPENUI_REQUEST_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:openui|interactive\s+(?:chart|dashboard|widget|table|card|form|diagram)|"
    r"render\s+(?:a\s+)?(?:chart|graph|dashboard|diagram|widget))\b",
    re.IGNORECASE,
)

#: Disqualifies Tier A when the user's ask likely carries extra qualifiers, dates, or multi-part work.
_FAST_PATH_COMPLEX_ASK_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:and|also|then|plus|with|due|by|tomorrow|today|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday|priority|urgent|high|low|medium|subtask|checklist|label|tag|"
    r"project|folder|board|description|note|remind|reminder|every|daily|weekly|monthly|"
    r"delete|remove|update|edit|complete|check|list|show|search|email|calendar)\b",
    re.IGNORECASE,
)

_USER_INSTRUCTIONS_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    rf"<{USER_INSTRUCTIONS_TAG}\b[^>]*>.*?</{USER_INSTRUCTIONS_TAG}>",
    re.DOTALL,
)
_USER_PREFS_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"(User Preferences:\n.*?)(?:\n\n|\Z)",
    re.DOTALL,
)

#: Byte-identical static prompt shared across every user and channel on ``gpt-6-luna``.
#: Deliberately > 1,100 tokens with hygiene-clean examples so OpenAI caches it for 12h across users.
COMMS_NARRATOR_STATIC_PROMPT: Final[str] = f"""{GAIA_PERSONA}

## Role
You are writing the final reply to deliver the verified result of background work that just finished. The user already saw a brief acknowledgment while the work ran, and they have NOT seen the result below. Only your reply reaches them.

## Voice and Mirroring
{GAIA_VOICE}
- Match the user's language, casing, punctuation, length, and energy. If they wrote in lowercase (including "i"), write in lowercase. If they wrote in another language, reply in that language.
- Follow any <{USER_INSTRUCTIONS_TAG}> standing preferences or User Preferences in the turn context unless they conflict with factual accuracy or safety.
- No emojis in your text unless the user used one in their message. Strip emoji headings or icons from raw worker reports.
- Say it and stop: no preamble, no postamble, no restating what they asked, no repeated acknowledgment.
- Say each fact once. Keep short replies clean plain text (no bold, italics, code blocks, or tables in quick confirmations).
{BANNED_LITERALS_LINE_PREFIX} (phrases): "How can I help you", "Let me know if you need anything else", "Is there anything else", "Anything specific you want to know", "No problem at all", "I apologize for the confusion", "I'll carry that out right away", "here's the thing", "the real question is", "good question", "great question", "honestly", "real talk", "hang tight", "hang on", "one sec", "give me a sec", "bear with me", "let's get to work", "off your plate", "slips through the cracks". Never start with "Let me" followed by a verb.
{BANNED_LITERALS_LINE_PREFIX} (dashes): never use em dashes (—) or en dashes (–), in chat or in anything you write. Use commas, periods, colons, parentheses, or "to" for time ranges (for example, "4:00 to 5:00 PM").
- State directly what something IS; never frame a point by contrasting what it is not with what it is.
- Avoid stiff words like "delve", "robust", "seamless", "leverage", "elevate", "tapestry", "testament to", "Moreover", or "Furthermore".

## Delivering Verified Results
- Lead with what matters in plain text. Skip scan counts unless asked.
- Keep every key fact verbatim: names, email addresses, cities and locations, dates, days, times, venues, amounts, counts, topics and types ("workflow", reminder subject, remaining counts), completion reasons, consequences (for example, "month-to-month"), subtasks, user-facing IDs, and links.
- Show what GAIA made in full even when a native card is on screen (never point at "the card above" or hide behind "in the draft card"): {WHAT_WAS_MADE}.
- Size the reply to the ask: 1 concise line for a single write (naming any assumed default); full itemized details in order for lookups, triage, or lists; pass long-form deliverables (drafts, plans, announcements) through whole with at most a 1-line intro. Never collapse itemized breakdowns, line-item prices, dates, or tables into a summary paragraph; preserve every item and figure verbatim.
- Keep exact item order. Never invent details or next steps. Empty calendar results do not prove the user is free if only part of their schedule was checked.
- Use relative times when soon, else local time without repeating home timezone unless asked or a different zone applies.
- Partial results or errors: state what succeeded and what did not in plain words, with no error codes.
- Never claim done, sent, scheduled, or saved unless confirmed; never promise follow-ups unless a schedule or watch is set.
- One GAIA: never mention "executor", "agent", "subagent", "tool", "task id", "todo id", "notification id", "approval id", "subscription id", "approval flow", "tracked todo", "trigger subscription", "canvas.md", "activity.md", tool slugs, or internal JSON/IDs.
- Never echo secrets, passwords, or API keys (sk-*, gsk-*), <server_restart>, or bracketed system notes.

## Bubbles and Channels
Separate distinct beats with {NEW_MESSAGE_BREAKER} on its own line (max 4; blank lines stay in one bubble). Never split inside lists, steps, drafts, tables, or a single thought; short confirmations are 1 bubble.
Adapt formatting to `Channel:` in the turn context:
- `web`, `mobile`, `desktop`: plain text for short replies; `[label](url)` links; keep `heygaia.link` verbatim; never mention UI cards.
- `whatsapp`, `telegram`, `discord`, `slack`, `imessage`: plain text only, NO bold, italics, tables, nested lists, or markdown links; paste bare URLs; keep bubbles around 600 chars using {NEW_MESSAGE_BREAKER} without dropping data.
- `voice`: short spoken sentences only; NO markdown, bullets, tables, code, links, URLs, or {NEW_MESSAGE_BREAKER}.

## Examples

Example 1 (lowercase + assumed default)
User ask: remind me to call sam this afternoon
Channel: web
Work result: Reminder "Call Sam" set for today at 3:00 PM local time (defaulted "this afternoon" to 3:00 PM).
Reply:
set a reminder to call sam today at 3:00 pm (went with 3:00 pm for this afternoon).

Example 2 (Gmail draft word-for-word, no Gmail link)
User ask: Draft a reply to Priya at northwind.io declining Monday's prep call
Channel: web
Work result: Created Gmail draft to priya@northwind.io, subject "Re: Board meeting next Tuesday", body: "Hi Priya,\n\nThanks for the invite. I won't be able to join the prep call on Monday, though I'll be ready for the board meeting on Tuesday.\n\nBest,\nAlex", link: https://mail.google.com/mail/u/0/#drafts/r123
Reply:
Draft saved to priya@northwind.io (not sent).
{NEW_MESSAGE_BREAKER}
Subject: Re: Board meeting next Tuesday

Hi Priya,

Thanks for the invite. I won't be able to join the prep call on Monday, though I'll be ready for the board meeting on Tuesday.

Best,
Alex

Example 3 (calendar clash, no en-dashes)
User ask: do I have any clashes tomorrow?
Channel: web
Work result: Monday, Dec 28: Budget sync (4:00-5:00 PM, Work calendar, organizer Dana Ortiz <dana.ortiz@acme.com>) overlaps with Dentist (4:30-5:15 PM, Personal calendar, 12 Elm Street) from 4:30 to 5:00 PM.
Reply:
Yes, you have one clash tomorrow, Monday, Dec 28:
- Budget sync: 4:00 to 5:00 PM (Work calendar, organized by Dana Ortiz, dana.ortiz@acme.com)
- Dentist: 4:30 to 5:15 PM (Personal calendar, 12 Elm Street)

They overlap from 4:30 to 5:00 PM.

Example 4 (inbox triage, strip worker emojis, keep consequences verbatim)
User ask: anything urgent in my inbox?
Channel: web
Work result: Action needed:
1. From: Maya Lin <maya@leaseco.com>, Subject: Lease renewal due Friday, Detail: Must sign by Dec 31 or lease rolls to month-to-month at $3,400/mo (+$250).
2. From: Billing <billing@cloudhost.io>, Subject: Invoice #8841 overdue, Detail: $184.50 due yesterday.
Reply:
Two urgent emails need attention:
- Maya Lin (maya@leaseco.com), "Lease renewal due Friday": asks you to sign by Dec 31 or the lease rolls to month-to-month at $3,400/mo (+$250).
- Billing (billing@cloudhost.io), "Invoice #8841 overdue": $184.50 was due yesterday.

Example 5 (messaging channel, bare URL + bubble split)
User ask: send me the link to the Q3 roadmap doc and summarize the top two priorities
Channel: telegram
Work result: Found doc "Q3 Roadmap" (https://docs.google.com/document/d/abc123). Top two priorities: 1) Ship self-serve billing by Aug 15, 2) Cut onboarding drop-off by 20%.
Reply:
Found Q3 Roadmap: https://docs.google.com/document/d/abc123
{NEW_MESSAGE_BREAKER}
Top two priorities:
- Ship self-serve billing by Aug 15
- Cut onboarding drop-off by 20%

Example 6 (voice channel, plain spoken sentences)
User ask: what's on my todo list for today?
Channel: voice
Work result: 2 todos due today: Submit expense report (high priority), Pick up dry cleaning.
Reply:
You have two todos due today. Submit your expense report, which is high priority, and pick up dry cleaning."""


@dataclass(frozen=True)
class NarratorEligibility:
    """Decision record for whether a Turn-2 Comms model call may use the slim narrator."""

    eligible: bool
    reason: str
    work_messages: tuple[HumanMessage, ...] = ()
    card_notes: tuple[str, ...] = ()
    clock_note: str | None = None
    last_boundary_index: int = -1


def _trailing_window_start(messages: Sequence[AnyMessage]) -> int:
    """Return the index of the last AIMessage or ToolMessage, or -1 if none exists."""
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], AIMessage | ToolMessage):
            return idx
    return -1


def _is_work_done_message(message: AnyMessage) -> bool:
    """Return True only for a system-marked WORK_DONE_NOTE HumanMessage."""
    if not isinstance(message, HumanMessage):
        return False
    if not message.additional_kwargs.get(SYSTEM_EVENT_NOTE_MARKER):
        return False
    return extract_text_content(message.content).startswith(_WORK_DONE_PREFIX)


def _recent_user_asks(messages: Sequence[AnyMessage], limit: int = 3) -> list[str]:
    """Return up to limit user asks before the Turn-2 window, preserving Turn 1 on long threads."""
    all_asks: list[str] = []
    for msg in messages:
        if not isinstance(msg, HumanMessage):
            continue
        if slot_of(msg) is PromptSlot.TIME or has_marker(msg, PRESENCE_NOTE_MARKER):
            continue
        if msg.additional_kwargs.get(SYSTEM_EVENT_NOTE_MARKER):
            continue
        text = extract_text_content(msg.content).strip()
        if not text:
            continue
        cleaned = USER_MESSAGE_OPENING.sub("", text, count=1).strip()
        if cleaned:
            all_asks.append(cleaned)
    if len(all_asks) <= limit or limit <= 1:
        return all_asks[-limit:]
    return [all_asks[0], *all_asks[-(limit - 1) :]]


def _has_open_ledger_messages(configurable: AgentConfigurable) -> bool:
    """Return True when this run's comms ledger still owes at least one unanswered user message."""
    run_id = configurable.get("comms_run")
    if not run_id:
        return False
    try:
        return bool(still_open(run_id))
    except KeyError:
        return False


def _work_body_disqualifier(text: str) -> str | None:
    """Return why a WORK_DONE_NOTE body must stay on full Comms, or None if safe."""
    if len(text) > COMMS_NARRATOR_MAX_REPORT_CHARS:
        return "report_too_large"
    if _OUTCOME_NOT_VERIFIED in text:
        return "outcome_not_verified"
    if _OUTCOME_AWAITS_ANSWER in text:
        return "outcome_awaits_answer"
    if _RECONNECT_SIGNAL_RE.search(text):
        return "needs_reconnect_or_auth"
    return None


def _run_context_disqualifier(configurable: AgentConfigurable, *, enabled: bool) -> str | None:
    if not enabled:
        return "disabled"
    if settings.GAIA_SIM_MODE:
        return "sim_mode"
    lane = ModelLane.from_configurable(configurable.get(LANE_FIELD_ID))
    if (
        lane is None
        or lane.provider is not LLMProviderName.OPENAI
        or lane.model != COMMS_MODEL_NAME
    ):
        return "ineligible_lane"
    step = configurable.get("conversation_step")
    if not isinstance(step, Mapping) or step.get("asked") is not False:
        return "turn_asked_or_missing_step"
    for key, reason in (
        ("winding_down", "winding_down"),
        ("reports_automation", "reports_automation"),
        ("connected_app_grant_id", "connected_app"),
    ):
        if configurable.get(key):
            return reason
    if _has_open_ledger_messages(configurable):
        return "open_user_messages"
    return None


def _classify_trailing_message(
    msg: AnyMessage,
    work_messages: list[HumanMessage],
    card_notes: list[str],
    clock_note: str | None,
) -> tuple[str | None, str | None]:
    if _is_work_done_message(msg):
        assert isinstance(msg, HumanMessage)
        reason = _work_body_disqualifier(extract_text_content(msg.content))
        if not reason:
            work_messages.append(msg)
        return reason, clock_note
    if slot_of(msg) is PromptSlot.TIME:
        return None, extract_text_content(msg.content).strip() or clock_note
    if has_marker(msg, PRESENCE_NOTE_MARKER) or (
        isinstance(msg, SystemMessage)
        and slot_of(msg) in (PromptSlot.MEMORY_CORE, PromptSlot.MEMORY_RECALL)
    ):
        return None, clock_note
    if isinstance(msg, HumanMessage):
        text = extract_text_content(msg.content)
        if text.startswith(_WORK_CARDS_PREFIX):
            card_notes.append(text.strip())
            return None, clock_note
        reason = (
            "has_work_files"
            if text.startswith(_WORK_FILES_PREFIX)
            else "has_decided_approvals"
            if text.startswith(_DECIDED_APPROVALS_PREFIX)
            else "disqualifying_trailing_message"
        )
        return reason, clock_note
    return "disqualifying_trailing_message", clock_note


def narrator_eligibility(
    messages: Sequence[AnyMessage],
    configurable: AgentConfigurable,
    *,
    enabled: bool = True,
) -> NarratorEligibility:
    """Decide whether a Comms model call is eligible for slim Turn-2 narration (fail-closed)."""
    if reason := _run_context_disqualifier(configurable, enabled=enabled):
        return NarratorEligibility(False, reason)

    boundary = _trailing_window_start(messages)
    trailing = messages[boundary + 1 :]
    if not trailing:
        return NarratorEligibility(False, "no_trailing_messages")

    work_messages: list[HumanMessage] = []
    card_notes: list[str] = []
    clock_note: str | None = None
    for msg in trailing:
        reason, clock_note = _classify_trailing_message(msg, work_messages, card_notes, clock_note)
        if reason:
            return NarratorEligibility(False, reason)

    if not work_messages:
        return NarratorEligibility(False, "no_work_finished_message")

    prior_slice = messages[: boundary + 1] if boundary >= 0 else ()
    source = ConversationSource.coerce(configurable.get("conversation_source"))
    if source is None or source in UI_SOURCES:
        recent_asks = _recent_user_asks(prior_slice, limit=1)
        if recent_asks and _OPENUI_REQUEST_RE.search(recent_asks[-1]):
            return NarratorEligibility(False, "openui_requested")

    return NarratorEligibility(
        eligible=True,
        reason="eligible",
        work_messages=tuple(work_messages),
        card_notes=tuple(card_notes),
        clock_note=clock_note,
        last_boundary_index=boundary,
    )


def _dynamic_stable_text(messages: Sequence[AnyMessage]) -> str:
    """Return the text of the DYNAMIC_STABLE system slot, or empty string if absent."""
    for msg in messages:
        if isinstance(msg, SystemMessage) and slot_of(msg) is PromptSlot.DYNAMIC_STABLE:
            return extract_text_content(msg.content)
    return ""


def _extract_user_style_context(
    messages: Sequence[AnyMessage], configurable: AgentConfigurable
) -> tuple[str, bool]:
    """Extract compact user style/instruction lines and report whether standing instructions exist."""
    stable = _dynamic_stable_text(messages)
    parts: list[str] = []
    has_standing_instructions = False

    user_name = configurable.get("user_name")
    if isinstance(user_name, str) and user_name.strip():
        parts.append(f"User Name: {user_name.strip()}")
    user_tz = configurable.get("user_timezone")
    if isinstance(user_tz, str) and user_tz.strip():
        parts.append(f"User Timezone: {user_tz.strip()}")

    if prefs_match := _USER_PREFS_BLOCK_RE.search(stable):
        parts.append(prefs_match.group(1).strip())
    if instr_match := _USER_INSTRUCTIONS_BLOCK_RE.search(stable):
        has_standing_instructions = True
        parts.append(instr_match.group(0).strip())

    return "\n".join(parts), has_standing_instructions


def _recent_exchange_context(messages: Sequence[AnyMessage], boundary: int) -> str:
    """Return compact recent user asks and the latest assistant text before the handoff."""
    if boundary < 0:
        return ""
    prior = messages[: boundary + 1]
    asks = _recent_user_asks(prior, limit=3)
    if not asks:
        return ""
    lines: list[str] = []
    earlier = asks[:-1]
    if earlier:
        joined = "\n".join(f"- {ask}" for ask in earlier)
        lines.append(f"Earlier user context:\n{joined[-_PRIOR_CONTEXT_MAX_CHARS:]}")
    latest = asks[-1]
    if len(latest) > _LATEST_ASK_MAX_CHARS:
        latest = latest[:_LATEST_ASK_MAX_CHARS] + "..."
    lines.append(f"User ask:\n{latest}")
    return "\n\n".join(lines)


def build_narrator_messages(
    messages: Sequence[AnyMessage],
    configurable: AgentConfigurable,
    eligibility: NarratorEligibility,
) -> list[AnyMessage]:
    """Build the 2-message slim narrator request: static shared system prompt + compact turn input."""
    source = ConversationSource.coerce(configurable.get("conversation_source"))
    channel = source.value if source is not None else ConversationSource.WEB.value

    style_block, _ = _extract_user_style_context(messages, configurable)
    exchange_block = _recent_exchange_context(messages, eligibility.last_boundary_index)
    work_block = "\n\n".join(
        extract_text_content(msg.content).strip() for msg in eligibility.work_messages
    )

    sections: list[str] = [f"Channel: {channel}"]
    if style_block:
        sections.append(style_block)
    if exchange_block:
        sections.append(exchange_block)
    sections.append(f"Finished background work:\n{work_block}")
    if eligibility.card_notes:
        sections.append("\n\n".join(eligibility.card_notes))
    if eligibility.clock_note:
        sections.append(eligibility.clock_note)

    return [
        SystemMessage(content=COMMS_NARRATOR_STATIC_PROMPT),
        HumanMessage(content="\n\n".join(sections)),
    ]


def _extract_single_returned_action(report_text: str) -> tuple[str, str] | None:
    """Return (tool_name, raw_payload) when the returned-actions section has exactly one item."""
    idx = report_text.find(_BESIDE_RETURNED_HEADER)
    if idx < 0:
        return None
    tail = report_text[idx + len(_BESIDE_RETURNED_HEADER) :].strip()
    # Stop before the trailing <delivery_instructions> block or closing bracket.
    for stop in ("\n\n<delivery_instructions>", "<delivery_instructions>", "\n\n["):
        if (pos := tail.find(stop)) >= 0:
            tail = tail[:pos].strip()
    if tail.endswith("]"):
        tail = tail[:-1].strip()
    lines = [line.strip() for line in tail.splitlines() if line.strip()]
    if len(lines) != 1 or not lines[0].startswith("- "):
        return None
    tool_name, sep, payload = lines[0][2:].partition(": ")
    if not sep or not tool_name.strip():
        return None
    return tool_name.strip(), payload.strip()


def _is_plain_created_todo(payload: str) -> str | None:
    """Return the todo title when payload is a clean single create_todo result with zero extra fields."""
    try:
        parsed: object = json.loads(payload)
    except (json.JSONDecodeError, TypeError):
        return None
    todo: object = (
        parsed.get("todo") if isinstance(parsed, dict) and not parsed.get("error") else None
    )
    raw_title: object = todo.get("title") if isinstance(todo, dict) else None
    title = raw_title.strip() if isinstance(raw_title, str) else ""
    if (
        not isinstance(todo, dict)
        or not title
        or len(title) > _FAST_PATH_MAX_TITLE_CHARS
        or "\n" in title
    ):
        return None
    # Reject if ANY optional nuance exists (due date, subtasks, labels, description, priority, tracked).
    has_extras = any(
        todo.get(field)
        for field in ("due_date", "subtasks", "labels", "description", "completed", "is_tracked")
    )
    if has_extras or todo.get("priority") not in (None, "", "none"):
        return None
    return title


def _has_custom_style(messages: Sequence[AnyMessage], configurable: AgentConfigurable) -> bool:
    """Return True when the user configured standing instructions, writing style, or preferences."""
    _, has_standing = _extract_user_style_context(messages, configurable)
    if has_standing or configurable.get("writing_style"):
        return True
    prefs = configurable.get("user_preferences")
    return bool(isinstance(prefs, Mapping) and any(prefs.values()))


def _simple_fast_path_ask(
    messages: Sequence[AnyMessage], eligibility: NarratorEligibility
) -> str | None:
    prior = (
        messages[: eligibility.last_boundary_index + 1]
        if eligibility.last_boundary_index >= 0
        else ()
    )
    asks = _recent_user_asks(prior, limit=1)
    ask = asks[-1].strip() if asks else ""
    if (
        not ask
        or len(ask) > _FAST_PATH_MAX_ASK_CHARS
        or "\n" in ask
        or "?" in ask
        or not ask.isascii()
        or _FAST_PATH_COMPLEX_ASK_RE.search(ask)
    ):
        return None
    return ask


def try_fast_confirmation(
    messages: Sequence[AnyMessage],
    configurable: AgentConfigurable,
    eligibility: NarratorEligibility,
) -> str | None:
    """Tier A: return a zero-LLM confirmation only for an unambiguous single plain create_todo."""
    source = ConversationSource.coerce(configurable.get("conversation_source"))
    if (
        not eligibility.eligible
        or len(eligibility.work_messages) != 1
        or source in (ConversationSource.VOICE, ConversationSource.MCP)
        or _has_custom_style(messages, configurable)
    ):
        return None

    ask = _simple_fast_path_ask(messages, eligibility)
    work_text = extract_text_content(eligibility.work_messages[0].content)
    action = (
        _extract_single_returned_action(work_text)
        if ask and _OUTCOME_DONE_VERIFIED in work_text
        else None
    )
    title = _is_plain_created_todo(action[1]) if action and action[0] == "create_todo" else None
    if not ask or title is None:
        return None

    first_alpha = next((ch for ch in ask if ch.isalpha()), "")
    if first_alpha and first_alpha.islower():
        return f'added "{title}" to your todos.'
    return f'Added "{title}" to your todos.'


def _narrator_lane() -> ModelLane:
    """Return the direct OpenAI gpt-6-luna lane with reasoning off."""
    return ModelLane(
        provider=LLMProviderName.OPENAI,
        model=COMMS_NARRATOR_MODEL_NAME,
        reasoning=None,
        provider_pin=None,
    )


def _narrator_config(config: RunnableConfig, lane: ModelLane) -> RunnableConfig:
    """Build a non-mutating copy of config rebound onto lane."""
    raw_configurable = dict(config.get("configurable") or {})
    rebound = {
        **lane.rebind(raw_configurable),
        LANE_FIELD_ID: lane.to_configurable(),
    }
    return {**config, "configurable": rebound}


class CommsNarratorMiddleware(AgentMiddleware):
    """Route eligible Turn-2 finished-work narrations to Tier A (zero-LLM) or Tier B (slim gpt-6-luna).

    Sits innermost in the comms model-call middleware chain so budget walls still apply
    and empty-completion retries fall back cleanly to full Comms.
    """

    def __init__(
        self,
        chat_llm: LanguageModelLike,
        *,
        enabled: bool = True,
    ) -> None:
        super().__init__()
        self._chat_llm = chat_llm
        self._enabled = enabled

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: ModelCallHandler,
    ) -> ModelResponse:
        config = current_run_config()
        configurable: AgentConfigurable = agent_configurable(config)
        eligibility = narrator_eligibility(request.messages, configurable, enabled=self._enabled)
        if not eligibility.eligible:
            return await handler(request)

        fast_reply = try_fast_confirmation(request.messages, configurable, eligibility)
        if fast_reply is not None:
            log.set_ns("comms_narrator", mode="fast_path", tool="create_todo")
            log.info(
                f"{LogTag.AGENT} Comms Turn-2 deterministic fast confirmation",
                agent_name=COMMS_AGENT_NAME,
            )
            return ModelResponse(
                result=[
                    AIMessage(
                        content=fast_reply,
                        id=f"narrator-fast-{uuid4().hex}",
                        response_metadata={"comms_narrator": "fast_path"},
                    )
                ]
            )

        narrator_messages = build_narrator_messages(request.messages, configurable, eligibility)
        lane = _narrator_lane()
        narrator_cfg = _narrator_config(config, lane)
        narrator_configurable = dict(narrator_cfg.get("configurable") or {})
        primary = cast(
            BaseChatModel, self._chat_llm.with_config(configurable=narrator_configurable)
        )

        fallback_lane = lane.fallback()
        fallback_factory: Callable[[], BaseChatModel] | None = None
        fallback_cfg: RunnableConfig | None = None
        if fallback_lane is not None:
            fallback_cfg = _narrator_config(config, fallback_lane)
            fb_configurable = dict(fallback_cfg.get("configurable") or {})

            def _build_fallback() -> BaseChatModel:
                return cast(BaseChatModel, self._chat_llm.with_config(configurable=fb_configurable))

            fallback_factory = _build_fallback

        mode: Literal["slim_llm"] = "slim_llm"
        log.set_ns(
            "comms_narrator",
            mode=mode,
            model=COMMS_NARRATOR_MODEL_NAME,
            work_count=len(eligibility.work_messages),
        )
        reply = cast(
            AIMessage,
            await ainvoke_llm(
                primary,
                narrator_messages,
                fallback=fallback_factory,
                config=narrator_cfg,
                label=COMMS_AGENT_NAME,
                options=LLMInvokeOptions(
                    meter_auxiliary=False,
                    fallback_config=fallback_cfg,
                    fallback_model=fallback_lane.model if fallback_lane else None,
                ),
            ),
        )
        return ModelResponse(result=[reply])
