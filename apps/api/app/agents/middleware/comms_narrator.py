"""Slim Turn-2 Comms Narrator middleware and zero-LLM simple confirmations.

Comms Turn 1 stays on the primary Comms model with its full tool set. When Comms wakes
purely to narrate a verified finished-work report with no open user messages, pending
approvals, errors, file attachments, or tool calls needed:
1. Tier A returns a casing-matched zero-LLM confirmation for unambiguous single-action
   writes (plain todo create/complete/delete, reminder cancel, primary calendar event
   create/delete) with zero nuance, clashes, warnings, or custom style rules.
2. Tier B invokes direct OpenAI gpt-6-luna (reasoning off, zero tools) with a static,
   cross-user-cacheable system prompt (>= 1,050 tokens, 12h explicit breakpoint) plus
   compact user style, channel, recent ask, and finished-work context.

Every ineligible or uncertain case fails closed to full Comms.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import re
from typing import Final, Literal, TypedDict, cast, override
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
from app.models.agent_config import StepTurnRef
from app.models.agent_models import (
    AgentConfigurable,
    agent_configurable,
    current_run_config,
)
from app.services.conversation.comms_input import SYSTEM_EVENT_NOTE_MARKER
from app.utils.timezone import Timezone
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

#: Global Tier-A ask guard: disqualifies multi-step, recurring, or extra-nuance asks.
_FAST_PATH_GLOBAL_DISQUALIFY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:and|also|then|plus|instead|except|unless|both|all|every|each|multiple|several|"
    r"recurring|repeat|daily|weekly|monthly|yearly|subtask|checklist|label|tag|project|"
    r"folder|board|description|note|notes|priority|urgent|high|low|medium|list|show|"
    r"search|find|email|mail|inbox|slack|draft|send|invite|attendee|attendees|guest|"
    r"guests|zoom|meet|location|room|rename|reschedule|move|edit|change|modify|snooze|"
    r"pause|resume|notify|with)\b",
    re.IGNORECASE,
)

#: Per-tool Tier-A ask guards and required intents (fail closed to Tier B on any ambiguity).
_CREATE_TODO_ASK_DISQUALIFY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:due|by|tomorrow|today|monday|tuesday|wednesday|thursday|friday|saturday|"
    r"sunday|remind|reminder|delete|remove|update|complete|check|calendar|event|meeting)\b",
    re.IGNORECASE,
)
_COMPLETE_TODO_ASK_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:complete|completed|done|finish|finished|check\s+off|tick\s+off)\b",
    re.IGNORECASE,
)
_COMPLETE_TODO_ASK_DISQUALIFY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:uncheck|incomplete|reopen|undo|not\s+done|due|tomorrow|today|delete|remove|"
    r"cancel|remind|reminder|calendar|event|meeting)\b",
    re.IGNORECASE,
)
_DELETE_TODO_ASK_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:delete|remove|clear|drop)\b",
    re.IGNORECASE,
)
_DELETE_TODO_ASK_DISQUALIFY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:complete|done|remind|reminder|calendar|event|meeting|due)\b",
    re.IGNORECASE,
)
_DELETE_REMINDER_ASK_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:cancel|delete|remove|clear|stop)\b",
    re.IGNORECASE,
)
_DELETE_REMINDER_ASK_DISQUALIFY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:todo|todos|task|tasks|calendar|event|meeting)\b",
    re.IGNORECASE,
)
_CREATE_CALENDAR_ASK_DISQUALIFY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:delete|remove|cancel|remind|reminder|todo|todos|task|tasks|clash|conflict|"
    r"free|busy|available|timezone|utc|gmt|est|edt|pst|pdt|cst|cdt|mst|mdt|ist|cet)\b",
    re.IGNORECASE,
)
_DELETE_CALENDAR_ASK_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:cancel|delete|remove|clear)\b",
    re.IGNORECASE,
)
_DELETE_CALENDAR_ASK_DISQUALIFY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:todo|todos|task|tasks|remind|reminder)\b",
    re.IGNORECASE,
)

#: Disqualifies Tier A when the worker summary carries clashes, defaults, invites, or warnings.
_SUMMARY_NUANCE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:clash(?:es|ing)?|conflict(?:s|ing)?|overlap(?:s|ping)?|warn(?:s|ing|ings)?|"
    r"caveat(?:s)?|attendee(?:s)?|invite(?:s|d)?|guest(?:s)?|note:|meet\.google|zoom\.us|"
    r"teams\.microsoft|location:|default(?:ed|s)?|assum(?:ed|ing|es)|instead|failed|"
    r"could\s+not|couldn't|unable|partial|already\s+exists|duplicate|not\s+found|"
    r"recurring|notified|sent\s+updates)\b",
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
    step: StepTurnRef | None = configurable.get("conversation_step")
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


@dataclass(frozen=True)
class _FastConfirmContext:
    """Validated single-action context handed to a per-tool Tier-A formatter."""

    ask: str
    lowercase: bool
    payload: str
    user_timezone: str | None


def _extract_report_summary(report_text: str) -> str:
    """Return the worker summary text before the returned-actions block."""
    body = report_text.removeprefix(_WORK_DONE_PREFIX)
    idx = body.find(_BESIDE_RETURNED_HEADER)
    return (body[:idx] if idx >= 0 else body).strip()


class _ComposioEnvelope(TypedDict, total=False):
    successful: object
    data: object
    error: object


class _CalendarDateTime(TypedDict, total=False):
    dateTime: object
    date: object


class _TodoPayload(TypedDict, total=False):
    title: object
    due_date: object
    subtasks: object
    labels: object
    description: object
    completed: object
    is_tracked: object
    priority: object


class _TodoEnvelope(TypedDict, total=False):
    todo: object
    success: object
    error: object


class _DeleteReminderPayload(TypedDict, total=False):
    status: object
    error: object


class _CalendarEventPayload(TypedDict, total=False):
    calendar_id: object
    summary: object
    start: object
    end: object


class _CalendarCreateData(TypedDict, total=False):
    created: object
    errors: object
    created_events: object


class _CalendarDeleteRef(TypedDict, total=False):
    event_id: object
    calendar_id: object


class _CalendarDeleteData(TypedDict, total=False):
    deleted: object
    errors: object
    not_found: object


def _parse_json_dict(payload: str) -> Mapping[str, object] | None:
    """Parse payload as a JSON object, returning None on malformed or non-dict JSON."""
    try:
        parsed: object = json.loads(payload)
    except (json.JSONDecodeError, TypeError):
        return None
    return cast("dict[str, object]", parsed) if isinstance(parsed, dict) else None


def _unwrap_composio_data(parsed: Mapping[str, object]) -> Mapping[str, object] | None:
    """Unwrap a verified Composio {successful, data, error} envelope or return a plain dict."""
    envelope: _ComposioEnvelope = cast(_ComposioEnvelope, parsed)
    if "successful" in parsed:
        if envelope.get("successful") is not True or envelope.get("error"):
            return None
        data = envelope.get("data")
        return cast("dict[str, object]", data) if isinstance(data, dict) else None
    return None if envelope.get("error") else parsed


def _clean_title(raw: object) -> str | None:
    """Return a clean single-line title within the Tier-A length cap, or None."""
    title = raw.strip() if isinstance(raw, str) else ""
    if not title or len(title) > _FAST_PATH_MAX_TITLE_CHARS or "\n" in title:
        return None
    return title


def _format_12h(moment: datetime, *, lowercase: bool) -> str:
    """Format a datetime clock time as 12-hour text (e.g. 9:00 AM or 9:00 am)."""
    hour = moment.hour % 12 or 12
    meridiem = (
        ("am" if moment.hour < 12 else "pm") if lowercase else ("AM" if moment.hour < 12 else "PM")
    )
    return f"{hour}:{moment.minute:02d} {meridiem}"


def _format_calendar_timed(
    raw_start: str, raw_end: str, user_timezone: str | None, *, lowercase: bool
) -> str | None:
    """Format a same-day timed calendar slot in the user's timezone, or fail closed."""
    try:
        start_dt = datetime.fromisoformat(raw_start)
        end_dt = datetime.fromisoformat(raw_end)
    except ValueError:
        return None
    if start_dt.tzinfo is None or end_dt.tzinfo is None:
        return None
    if user_timezone:
        parsed_tz = Timezone.try_parse(user_timezone)
        if parsed_tz is None:
            return None
        start_dt = start_dt.astimezone(parsed_tz.tzinfo)
        end_dt = end_dt.astimezone(parsed_tz.tzinfo)
    elif start_dt.utcoffset() != end_dt.utcoffset() or start_dt.utcoffset() == timedelta(0):
        return None
    if end_dt <= start_dt or start_dt.date() != end_dt.date():
        return None
    day = f"{start_dt:%a, %b} {start_dt.day}"
    day_text = day.lower() if lowercase else day
    return (
        f"{day_text}, {_format_12h(start_dt, lowercase=lowercase)}"
        f" to {_format_12h(end_dt, lowercase=lowercase)}"
    )


def _format_calendar_all_day(raw_start: str, raw_end: str, *, lowercase: bool) -> str | None:
    """Format a single-day all-day calendar date (exclusive Google end date), or fail closed."""
    try:
        start_d = date.fromisoformat(raw_start)
        end_d = date.fromisoformat(raw_end)
    except ValueError:
        return None
    if end_d != start_d + timedelta(days=1):
        return None
    day = f"{start_d:%a, %b} {start_d.day}"
    return f"{day.lower() if lowercase else day} (all day)"


def _format_calendar_when(
    start: object, end: object, user_timezone: str | None, *, lowercase: bool
) -> str | None:
    """Format GoogleCalendarEventDateTime start/end bounds into concise human text."""
    if not isinstance(start, dict) or not isinstance(end, dict):
        return None
    start_bound: _CalendarDateTime = cast(_CalendarDateTime, start)
    end_bound: _CalendarDateTime = cast(_CalendarDateTime, end)
    start_dt, end_dt = start_bound.get("dateTime"), end_bound.get("dateTime")
    start_date, end_date = start_bound.get("date"), end_bound.get("date")
    if isinstance(start_dt, str) and isinstance(end_dt, str) and not start_date and not end_date:
        return _format_calendar_timed(start_dt, end_dt, user_timezone, lowercase=lowercase)
    if isinstance(start_date, str) and isinstance(end_date, str) and not start_dt and not end_dt:
        return _format_calendar_all_day(start_date, end_date, lowercase=lowercase)
    return None


def _format_create_todo(ctx: _FastConfirmContext) -> str | None:
    """Format a plain single create_todo result with zero optional fields."""
    if _CREATE_TODO_ASK_DISQUALIFY_RE.search(ctx.ask):
        return None
    parsed = _parse_json_dict(ctx.payload)
    envelope: _TodoEnvelope | None = cast(_TodoEnvelope, parsed) if parsed else None
    raw_todo = envelope.get("todo") if envelope and not envelope.get("error") else None
    if not isinstance(raw_todo, dict):
        return None
    todo: _TodoPayload = cast(_TodoPayload, raw_todo)
    title = _clean_title(todo.get("title"))
    if title is None:
        return None
    has_extras = any(
        (
            todo.get("due_date"),
            todo.get("subtasks"),
            todo.get("labels"),
            todo.get("description"),
            todo.get("completed"),
            todo.get("is_tracked"),
        )
    )
    if has_extras or todo.get("priority") not in (None, "", "none"):
        return None
    lead = "added" if ctx.lowercase else "Added"
    return f'{lead} "{title}" to your todos.'


def _format_complete_todo(ctx: _FastConfirmContext) -> str | None:
    """Format a single update_todo result that only marks one plain todo completed."""
    if not _COMPLETE_TODO_ASK_INTENT_RE.search(ctx.ask) or _COMPLETE_TODO_ASK_DISQUALIFY_RE.search(
        ctx.ask
    ):
        return None
    parsed = _parse_json_dict(ctx.payload)
    envelope: _TodoEnvelope | None = cast(_TodoEnvelope, parsed) if parsed else None
    raw_todo = envelope.get("todo") if envelope and not envelope.get("error") else None
    if not isinstance(raw_todo, dict):
        return None
    todo: _TodoPayload = cast(_TodoPayload, raw_todo)
    title = _clean_title(todo.get("title"))
    if (
        title is None
        or todo.get("completed") is not True
        or todo.get("is_tracked")
        or todo.get("subtasks")
    ):
        return None
    lead = "marked" if ctx.lowercase else "Marked"
    return f'{lead} "{title}" done.'


def _format_delete_todo(ctx: _FastConfirmContext) -> str | None:
    """Format a single verified delete_todo result."""
    if not _DELETE_TODO_ASK_INTENT_RE.search(ctx.ask) or _DELETE_TODO_ASK_DISQUALIFY_RE.search(
        ctx.ask
    ):
        return None
    parsed = _parse_json_dict(ctx.payload)
    envelope: _TodoEnvelope | None = cast(_TodoEnvelope, parsed) if parsed else None
    if not envelope or envelope.get("success") is not True or envelope.get("error"):
        return None
    return "deleted that todo." if ctx.lowercase else "Deleted that todo."


def _format_delete_reminder(ctx: _FastConfirmContext) -> str | None:
    """Format a single verified delete_reminder_tool cancellation."""
    if not _DELETE_REMINDER_ASK_INTENT_RE.search(
        ctx.ask
    ) or _DELETE_REMINDER_ASK_DISQUALIFY_RE.search(ctx.ask):
        return None
    parsed = _parse_json_dict(ctx.payload)
    payload: _DeleteReminderPayload | None = (
        cast(_DeleteReminderPayload, parsed) if parsed else None
    )
    if not payload or payload.get("status") != "cancelled" or payload.get("error"):
        return None
    return "canceled that reminder." if ctx.lowercase else "Canceled that reminder."


def _format_create_calendar_event(ctx: _FastConfirmContext) -> str | None:
    """Format a single primary-calendar GOOGLECALENDAR_CUSTOM_CREATE_EVENT result."""
    if _CREATE_CALENDAR_ASK_DISQUALIFY_RE.search(ctx.ask):
        return None
    parsed = _parse_json_dict(ctx.payload)
    raw_data = _unwrap_composio_data(parsed) if parsed else None
    data: _CalendarCreateData | None = cast(_CalendarCreateData, raw_data) if raw_data else None
    events = data.get("created_events") if data else None
    if (
        not data
        or data.get("created") is not True
        or data.get("errors")
        or not isinstance(events, list)
        or len(events) != 1
        or not isinstance(events[0], dict)
    ):
        return None
    event: _CalendarEventPayload = cast(_CalendarEventPayload, events[0])
    if event.get("calendar_id") not in (None, "", "primary"):
        return None
    summary = _clean_title(event.get("summary"))
    when = _format_calendar_when(
        event.get("start"), event.get("end"), ctx.user_timezone, lowercase=ctx.lowercase
    )
    if summary is None or when is None:
        return None
    lead = "added" if ctx.lowercase else "Added"
    return f'{lead} "{summary}" to your calendar for {when}.'


def _format_delete_calendar_event(ctx: _FastConfirmContext) -> str | None:
    """Format a single primary-calendar GOOGLECALENDAR_CUSTOM_DELETE_EVENT result."""
    if not _DELETE_CALENDAR_ASK_INTENT_RE.search(
        ctx.ask
    ) or _DELETE_CALENDAR_ASK_DISQUALIFY_RE.search(ctx.ask):
        return None
    parsed = _parse_json_dict(ctx.payload)
    raw_data = _unwrap_composio_data(parsed) if parsed else None
    data: _CalendarDeleteData | None = cast(_CalendarDeleteData, raw_data) if raw_data else None
    deleted = data.get("deleted") if data else None
    if (
        not data
        or data.get("errors")
        or data.get("not_found")
        or not isinstance(deleted, list)
        or len(deleted) != 1
        or not isinstance(deleted[0], dict)
    ):
        return None
    ref: _CalendarDeleteRef = cast(_CalendarDeleteRef, deleted[0])
    event_id = ref.get("event_id")
    if not isinstance(event_id, str) or not event_id.strip():
        return None
    if ref.get("calendar_id") not in (None, "", "primary"):
        return None
    return (
        "removed that event from your calendar."
        if ctx.lowercase
        else "Removed that event from your calendar."
    )


_FastFormatter = Callable[[_FastConfirmContext], str | None]

_FAST_CONFIRM_FORMATTERS: Final[dict[str, _FastFormatter]] = {
    "create_todo": _format_create_todo,
    "update_todo": _format_complete_todo,
    "delete_todo": _format_delete_todo,
    "delete_reminder_tool": _format_delete_reminder,
    "GOOGLECALENDAR_CUSTOM_CREATE_EVENT": _format_create_calendar_event,
    "GOOGLECALENDAR_CUSTOM_DELETE_EVENT": _format_delete_calendar_event,
}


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
        or _FAST_PATH_GLOBAL_DISQUALIFY_RE.search(ask)
    ):
        return None
    return ask


def _match_fast_confirmation(
    messages: Sequence[AnyMessage],
    configurable: AgentConfigurable,
    eligibility: NarratorEligibility,
) -> tuple[str, str] | None:
    """Return (tool_name, confirmation_text) for an unambiguous single Tier-A write, else None."""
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
    if (
        not ask
        or _OUTCOME_DONE_VERIFIED not in work_text
        or _SUMMARY_NUANCE_RE.search(_extract_report_summary(work_text))
    ):
        return None
    action = _extract_single_returned_action(work_text)
    formatter = _FAST_CONFIRM_FORMATTERS.get(action[0]) if action else None
    if action is None or formatter is None:
        return None

    first_alpha = next((ch for ch in ask if ch.isalpha()), "")
    raw_tz = configurable.get("user_timezone")
    ctx = _FastConfirmContext(
        ask=ask,
        lowercase=bool(first_alpha and first_alpha.islower()),
        payload=action[1],
        user_timezone=raw_tz.strip() if isinstance(raw_tz, str) and raw_tz.strip() else None,
    )
    reply = formatter(ctx)
    return (action[0], reply) if reply is not None else None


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

        matched_fast = _match_fast_confirmation(request.messages, configurable, eligibility)
        if matched_fast is not None:
            fast_tool, fast_reply = matched_fast
            log.set_ns("comms_narrator", mode="fast_path", tool=fast_tool)
            log.info(
                f"{LogTag.AGENT} Comms Turn-2 deterministic fast confirmation",
                agent_name=COMMS_AGENT_NAME,
            )
            return ModelResponse(
                result=[
                    AIMessage(
                        content=fast_reply,
                        id=f"narrator-fast-{uuid4().hex}",
                        response_metadata={
                            "comms_narrator": "fast_path",
                            "comms_narrator_tool": fast_tool,
                        },
                    )
                ]
            )

        narrator_messages = build_narrator_messages(request.messages, configurable, eligibility)
        lane = _narrator_lane()
        narrator_cfg: RunnableConfig = _narrator_config(config, lane)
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
