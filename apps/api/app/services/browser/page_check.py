"""Decide whether a step the gate held is harmless or a final one.

The host's gate holds (needs_check) page JavaScript that changes the page and a press on a control
nothing plain settles. Jev decides: a step it is sure is harmless is permitted on the host and
goes through. A second model decides what Jev left unsure or could not answer, and words a script
for the user; a press is already worded by its own label. A final step then stops the cell until
the user approves it through browser_submit.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
import json

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, silent_metered_config
from app.agents.prompts.browser_prompts import (
    PAGE_CHANGE_CHECK,
    PAGE_STEP_QUESTIONS,
    PRESS_CHECK,
    PRESS_STEP_QUESTIONS,
    REQUEST_QUESTIONS,
)
from app.browser_host.wire import RefusalInfo
from app.constants.browser import (
    BROWSER_PAGE_CHECK_LABEL,
    BROWSER_PAGE_CHECK_TIMEOUT_SECONDS,
    BROWSER_PAGE_STEP_TIMEOUT_SECONDS,
    CHANGING_PAGE_JS,
    CONTROL_SENDS,
    ONLY_REPORTS_LINE,
    ONLY_REPORTS_QUESTION_KEY,
    PAGE_COMMITS_QUESTION_KEY,
    PAGE_PRESS_HARMLESS_LINE,
    PAGE_SECRET_QUESTION_KEY,
    PAGE_STEP_HARMLESS,
    PAGE_STEP_HARMLESS_LINE,
    PAGE_STEP_QUESTION_KEY,
    IrreversibleKind,
    PageMove,
)
from app.constants.hil import JevFailure
from app.constants.llm import ReasoningLevel
from app.constants.log_tags import LogTag
from app.models.jev_models import JevDecisionsResponse
from app.services.hil.jev_client import jev_failure, post_decisions
from shared.py.wide_events import log


class StepCheck(BaseModel):
    """The check's answer."""

    #: The final step it takes; None for a harmless one.
    final: IrreversibleKind | None
    summary: str


@dataclass(frozen=True, slots=True)
class PageStep:
    """What Jev says a held step does: harmless, a final step, or neither surely enough."""

    harmless: bool
    final: IrreversibleKind | None


def page_step_request(
    refusal: RefusalInfo,
) -> tuple[dict[str, object], Mapping[str, Mapping[str, object]]]:
    """Return the Decisions state and questions for a held press or held page JavaScript."""
    if refusal.control:
        return {"page": refusal.url, "control": json.loads(refusal.control)}, PRESS_STEP_QUESTIONS
    state: dict[str, object] = {
        "page": refusal.url,
        "held_because": refusal.summary,
        "javascript": refusal.code,
    }
    return state, PAGE_STEP_QUESTIONS


def read_page_step(refusal: RefusalInfo, body: JevDecisionsResponse) -> PageStep:
    """Read Jev's answers about refusal; raise ValueError on a missing or malformed one."""
    if refusal.control:
        return _read_press(body)
    step = body.choice(PAGE_STEP_QUESTION_KEY, {PAGE_STEP_HARMLESS, *IrreversibleKind})
    backing = [
        (step.probabilities or {}).get(PAGE_STEP_HARMLESS, 0.0),
        1.0 - body.noul(PAGE_COMMITS_QUESTION_KEY),
    ]
    # Any reason but the plain page change may mean the page holds a password: reading one is a send.
    if refusal.code and refusal.summary != CHANGING_PAGE_JS:
        reads_nothing_secret = 1.0 - body.noul(PAGE_SECRET_QUESTION_KEY)
        if step.choice == PAGE_STEP_HARMLESS and reads_nothing_secret < PAGE_STEP_HARMLESS_LINE:
            return PageStep(harmless=False, final=IrreversibleKind.SEND)
        backing.append(reads_nothing_secret)
    if step.choice != PAGE_STEP_HARMLESS:
        return PageStep(harmless=False, final=IrreversibleKind(step.choice))
    return PageStep(harmless=min(backing) >= PAGE_STEP_HARMLESS_LINE, final=None)


def _read_press(body: JevDecisionsResponse) -> PageStep:
    press = body.choice(PAGE_STEP_QUESTION_KEY, {*PageMove, *IrreversibleKind})
    if press.choice not in {*PageMove}:
        return PageStep(harmless=False, final=IrreversibleKind(press.choice))
    backing = sum((press.probabilities or {}).get(move, 0.0) for move in PageMove)
    return PageStep(harmless=backing >= PAGE_PRESS_HARMLESS_LINE, final=None)


async def _only_reports(user_id: str, refusal: RefusalInfo, sent: str) -> bool:
    """Whether a request a press caused is only tracking or the site's own machinery; False when unsure."""
    try:
        async with asyncio.timeout(BROWSER_PAGE_STEP_TIMEOUT_SECONDS):
            body = await post_decisions(
                {"page": refusal.url, "request": sent},
                REQUEST_QUESTIONS,
                label=BROWSER_PAGE_CHECK_LABEL,
                user_id=user_id,
            )
        return body.noul(ONLY_REPORTS_QUESTION_KEY) >= ONLY_REPORTS_LINE
    except Exception as e:
        log.warning(
            f"{LogTag.BROWSER} Jev did not say whether a request only reports; it is judged with its press",
            reason=jev_failure(e).value,
            error_type=type(e).__name__,
        )
        return False


async def _jev_step(user_id: str, refusal: RefusalInfo) -> PageStep | None:
    """Ask Jev what the held step does; None, logged, when it gives no usable answer."""
    try:
        async with asyncio.timeout(BROWSER_PAGE_STEP_TIMEOUT_SECONDS):
            body = await post_decisions(
                *page_step_request(refusal), label=BROWSER_PAGE_CHECK_LABEL, user_id=user_id
            )
        return read_page_step(refusal, body)
    except Exception as e:
        failure = jev_failure(e)
        log.set_ns("browser", page_step_failure=failure.value)
        if failure is not JevFailure.UNCONFIGURED:
            log.warning(
                f"{LogTag.BROWSER} Jev did not judge a held step; the second model decides",
                reason=failure.value,
                error=str(e)[:300],
                error_type=type(e).__name__,
            )
        return None


def _asked(refusal: RefusalInfo) -> list[BaseMessage]:
    """Word the held step for the second model, the page's text fenced off as data."""
    if refusal.control:
        return [
            SystemMessage(content=PRESS_CHECK),
            HumanMessage(
                content=f"<page>{refusal.url}</page>\n<control>\n{refusal.control}\n</control>"
            ),
        ]
    return [
        SystemMessage(content=PAGE_CHANGE_CHECK),
        HumanMessage(
            content=f"<page>{refusal.url}</page>\n<held_because>{refusal.summary}</held_because>\n"
            f"<javascript>\n{refusal.code}\n</javascript>"
        ),
    ]


async def _second_check(user_id: str, refusal: RefusalInfo) -> StepCheck:
    """Have a model say in one sentence what the held step does, and which final step it takes."""
    return await ainvoke_structured(
        StepCheck,
        _asked(refusal),
        label=BROWSER_PAGE_CHECK_LABEL,
        config=silent_metered_config(user_id),
        options=StructuredCallOptions(
            reasoning=ReasoningLevel.OFF,
            timeout=BROWSER_PAGE_CHECK_TIMEOUT_SECONDS,
            schema_held=True,
        ),
    )


async def _check_sent(user_id: str, refusal: RefusalInfo, sent: str) -> StepCheck:
    """Judge a request a press caused: tracking goes by itself, and the slower, surer model reads the rest."""
    if await _only_reports(user_id, refusal, sent):
        return StepCheck(final=None, summary="")
    told = await _second_check(user_id, refusal)
    # The host read the label off the page: no model rewords what the user approves.
    return StepCheck(final=told.final, summary=refusal.summary)


async def check_held_step(user_id: str, refusal: RefusalInfo) -> StepCheck:
    """Say whether the step the gate held is harmless on its page, or which final step it takes."""
    sent = json.loads(refusal.control).get(CONTROL_SENDS) if refusal.control else None
    if sent is not None:
        return await _check_sent(user_id, refusal, sent)
    step = await _jev_step(user_id, refusal)
    if step is not None and step.harmless:
        return StepCheck(final=None, summary="")
    if refusal.control:
        # The host read the label off the page: no model rewords what the user approves.
        final = step.final if step is not None else None
        if final is None:
            final = (await _second_check(user_id, refusal)).final
        return StepCheck(final=final, summary=refusal.summary)
    told = await _second_check(user_id, refusal)
    if step is None or step.final is None:
        return told
    return StepCheck(final=step.final, summary=told.summary)
