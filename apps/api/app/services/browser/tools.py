"""Custom Browser-Use actions the agent can call mid-run.

Seams the agent reaches for itself: request_human_takeover is the agent's own
way to pause for the human at a sensitive step (payment, credentials,
irreversible); solve_captcha_with_help hands a bot check on a site the user
named to the human (there is no automatic solver) and tells the agent to skip
any other site; continue_in_full_browser moves the run to Chrome. On the fast
engine a named site's bot check is first tried in Chrome, which most such
checks do not stop. Each ends its step's action sequence: the page is about to
change hands, so an action queued behind one would act on a page nobody looked at.
When each is called is stated once, in BROWSER_HUMAN_CHECKS.
"""

# No `from __future__ import annotations`: Browser-Use reads browser_session's annotation as a type.
from collections.abc import Awaitable, Callable
from typing import Self

from browser_use import Tools
from browser_use.browser.session import BrowserSession
from pydantic import BaseModel, Field, model_validator

from app.constants.browser import (
    BROWSER_CAPTCHA_SKIP_SOURCE,
    TAKEOVER_KIND_CATEGORY,
    EngineSwitchReason,
    HandoffMode,
    SensitiveCategory,
    TakeoverKind,
)
from app.schemas.browser import HandoffRequest
from app.services.browser.browser_use_tools import GaiaTools, RequiredFieldsFn
from app.utils.sites import UserSites, host_of

TakeoverFn = Callable[[HandoffRequest], Awaitable[str]]
MissingValueFn = Callable[[str, str], Awaitable[str]]
EngineSwitchFn = Callable[[EngineSwitchReason], Awaitable[str]]


class EngineSwitchParams(BaseModel):
    """The continue_in_full_browser action's one argument: which engine-caused breakage it was."""

    category: EngineSwitchReason


class TakeoverParams(BaseModel):
    """The request_human_takeover action's arguments: the ask shown to the user, and what kind of step it is."""

    reason: str
    category: TakeoverKind = Field(
        description=(
            "payment: entering card or payment details. "
            "sign_in: any sign-in or login wall, password, one-time code, OTP or 2FA. "
            "irreversible: confirming an irreversible or legally-binding step. "
            "missing_value: a required field the task gives no value for."
        )
    )
    field: str = Field(
        default="",
        description="missing_value only: the missing field's label as the page shows it.",
    )

    @model_validator(mode="after")
    def _missing_value_names_its_field(self) -> Self:
        if self.category is TakeoverKind.MISSING_VALUE and not self.field.strip():
            raise ValueError("a missing_value takeover names the missing field in `field`")
        return self


def build_browser_tools(
    *,
    solve_captcha: bool,
    user_sites: UserSites,
    handle_takeover: TakeoverFn,
    handle_missing_value: MissingValueFn,
    handle_required_fields: RequiredFieldsFn,
    handle_engine_switch: EngineSwitchFn | None = None,
) -> Tools[None]:
    """Build the Browser-Use Tools the agent can call during a run.

    Each handler returns the text the agent reads as the action's result: missing values
    and a done's empty required fields go to the memory lookup; handle_engine_switch,
    given only on the fast engine, moves the run to the full browser.
    """
    tools: Tools[None] = GaiaTools(fill_required=handle_required_fields)

    # Registered by function name; BrowserHandoffAction.REQUEST_HUMAN_TAKEOVER must spell it the same.
    @tools.action(
        description=(
            "Hand control to the human for a step you must NOT do yourself: "
            "entering a payment, signing in (a login wall, password, OTP or 2FA), confirming an "
            "irreversible action, or filling a required field the task gives no value for. "
            "Call this BEFORE such a step. The user completes "
            "it in the live browser and tells you when they are done; you then continue. "
            "`reason` is shown to the user verbatim as the ask itself, so write it as the "
            "ask: two short second-person sentences, what to do plus what happens after "
            "(e.g. 'Enter your password and sign in. After that I'll finish the booking.'). "
            "No third-person explanation, no field names, no element ids. `category` "
            "is one of payment | sign_in | irreversible | missing_value."
        ),
        param_model=TakeoverParams,
        terminates_sequence=True,
    )
    async def request_human_takeover(params: TakeoverParams) -> str:
        """Return the takeover tool that hands control to the user via live view."""
        if params.category is TakeoverKind.MISSING_VALUE:
            return await handle_missing_value(params.reason, params.field)
        return await handle_takeover(
            HandoffRequest(
                category=TAKEOVER_KIND_CATEGORY[params.category],
                mode=HandoffMode.TAKE_OVER,
                reason=params.reason,
            )
        )

    if handle_engine_switch is not None:
        # Registered by function name; the tool exists only on the fast engine.
        @tools.action(
            description=(
                "Continue this task in the full browser (Chrome); you are in the fast one now. "
                "Use it when the task or the user asks for the full browser (category asked), "
                "or when this page does not work properly here: it renders wrong or stays "
                "blank, a control you need is missing or does nothing when used, or a page that "
                "fills itself in by script never does. Do NOT use it for a login, a paywall, an "
                "error message the site itself shows, or a site that is down or slow: those look "
                "the same in any browser. A CAPTCHA or bot check goes to solve_captcha_with_help, "
                "which tries the full browser first. The run continues from this page in the "
                "full browser. `category` is renders_wrong | control_broken | stays_empty | asked."
            ),
            param_model=EngineSwitchParams,
            terminates_sequence=True,
        )
        async def continue_in_full_browser(params: EngineSwitchParams) -> str:
            """Return the tool that moves the run to the full browser, carrying its logins."""
            return await handle_engine_switch(params.category)

    if solve_captcha:
        # Registered by function name; BrowserHandoffAction.SOLVE_CAPTCHA_WITH_HELP must spell it the same.
        @tools.action(
            description=(
                "Deal with a CAPTCHA or bot check on the current page. On a site the task "
                "names, the user solves it in the live browser and you then continue (in "
                "the fast browser the task first moves to the full browser, which most such "
                "checks let through). On any other site you are told to skip it. "
                "`challenge` is shown to the user verbatim as their instruction, so write "
                "it as a short second-person directive describing exactly what to solve "
                "(e.g. 'Select all squares with motorcycles, then click Verify')."
            ),
            terminates_sequence=True,
        )
        async def solve_captcha_with_help(challenge: str, browser_session: BrowserSession) -> str:
            """Return the CAPTCHA tool: a named site's check to the full browser or the user, any other skipped."""
            url = await browser_session.get_current_page_url()
            if not user_sites.named(url):
                host = host_of(url) or url
                return BROWSER_CAPTCHA_SKIP_SOURCE.format(host=host)
            if handle_engine_switch is not None:
                return await handle_engine_switch(EngineSwitchReason.BOT_CHALLENGE)
            return await handle_takeover(
                HandoffRequest(
                    category=SensitiveCategory.NONE, mode=HandoffMode.TAKE_OVER, reason=challenge
                )
            )

    return tools
