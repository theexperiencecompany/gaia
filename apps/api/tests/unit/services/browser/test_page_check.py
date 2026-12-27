"""The page check: Jev alone clears a harmless script, and anything else is told to the user as the step it takes."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import json
from typing import Any
from unittest.mock import MagicMock

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
import pytest

from app.agents.llm.client import silent_metered_config
from app.agents.prompts.browser_prompts import (
    PAGE_CHANGE_CHECK,
    PRESS_CHECK,
    PRESS_STEP_QUESTIONS,
)
from app.browser_host.sandbox_wire import RefusalKind
from app.browser_host.wire import RefusalInfo
from app.constants.browser import (
    BROWSER_PAGE_CHECK_LABEL,
    BROWSER_PAGE_CHECK_TIMEOUT_SECONDS,
    CHANGING_PAGE_JS,
    PAGE_COMMITS_QUESTION_KEY,
    PAGE_SECRET_QUESTION_KEY,
    PAGE_STEP_HARMLESS,
    PAGE_STEP_QUESTION_KEY,
    SECRET_PAGE_READ,
    IrreversibleKind,
    PageMove,
)
from app.constants.hil import JevFailure
from app.constants.llm import ModelUse, ReasoningLevel
from app.models.jev_models import JevDecisionsResponse
from app.services.browser import page_check
from app.services.browser.page_check import (
    PageStep,
    StepCheck,
    check_held_step,
    read_page_step,
)
from app.services.hil.jev_client import JevUnconfiguredError
from tests.browser_factories import refusal_info

pytestmark = pytest.mark.unit

_TOLD = StepCheck(final=IrreversibleKind.SUBMIT, summary="Places the order for 49.99")


def _held(summary: str = CHANGING_PAGE_JS) -> RefusalInfo:
    return refusal_info(
        RefusalKind.NEEDS_CHECK,
        summary=summary,
        url="https://shop.test/checkout",
        code="document.querySelector('#order').click()",
    )


def _answers(
    choice: str, *, harmless: float, commits: float, secret: float = 0.0
) -> JevDecisionsResponse:
    return JevDecisionsResponse.model_validate(
        {
            "answers": {
                PAGE_STEP_QUESTION_KEY: {
                    "type": "choice",
                    "choice": choice,
                    "probabilities": {PAGE_STEP_HARMLESS: harmless, "pay": 1 - harmless},
                },
                PAGE_COMMITS_QUESTION_KEY: {"type": "noul", "noul": commits},
                PAGE_SECRET_QUESTION_KEY: {"type": "noul", "noul": secret},
            }
        }
    )


class _Models:
    """Jev and the model that words the step, each answering what the test queued."""

    def __init__(self) -> None:
        self.jev: JevDecisionsResponse | Exception = _answers(
            PAGE_STEP_HARMLESS, harmless=0.99, commits=0.01
        )
        self.told: StepCheck | Exception = _TOLD
        self.asked_jev: list[Mapping[str, object]] = []
        self.asked_to_tell: list[dict[str, Any]] = []

    async def decide(
        self, state: Mapping[str, object], questions: Mapping[str, object], **kw: Any
    ) -> JevDecisionsResponse:
        self.asked_jev.append({"state": state, "questions": questions, **kw})
        if isinstance(self.jev, Exception):
            raise self.jev
        return self.jev

    async def tell(self, schema: type[StepCheck], messages: list[Any], **kw: Any) -> StepCheck:
        self.asked_to_tell.append({"schema": schema, "messages": messages, **kw})
        if isinstance(self.told, Exception):
            raise self.told
        return self.told


@pytest.fixture
def models(monkeypatch: pytest.MonkeyPatch) -> _Models:
    fake = _Models()
    monkeypatch.setattr(page_check, "post_decisions", fake.decide)
    monkeypatch.setattr(page_check, "ainvoke_structured", fake.tell)
    return fake


async def test_a_script_jev_is_sure_is_harmless_runs_with_no_second_model(models: _Models) -> None:
    assert await check_held_step("u1", _held()) == StepCheck(final=None, summary="")
    assert models.asked_to_tell == []


async def test_a_payment_the_wording_model_calls_a_submit_stays_a_payment(models: _Models) -> None:
    """A payment always asks and a submit may not, so the wording model never downgrades Jev's step."""
    models.jev = _answers("pay", harmless=0.02, commits=0.98)

    verdict = await check_held_step("u1", _held())

    assert verdict == StepCheck(final=IrreversibleKind.PAY, summary=_TOLD.summary)


async def test_a_step_jev_finds_final_is_never_cleared_by_the_wording_model(
    models: _Models,
) -> None:
    models.jev = _answers("delete", harmless=0.1, commits=0.9)
    models.told = StepCheck(final=None, summary="Opens the delete menu")

    assert (await check_held_step("u1", _held())).final is IrreversibleKind.DELETE


@pytest.mark.parametrize(
    ("harmless", "commits"),
    [
        pytest.param(0.49, 0.0, id="the step answer is unsure"),
        pytest.param(0.99, 0.51, id="the yes or no answer says it commits"),
    ],
)
async def test_a_harmless_answer_the_two_questions_do_not_both_back_is_not_cleared(
    models: _Models, harmless: float, commits: float
) -> None:
    models.jev = _answers(PAGE_STEP_HARMLESS, harmless=harmless, commits=commits)

    assert await check_held_step("u1", _held()) is _TOLD


async def test_both_answers_at_the_line_clear_the_script(models: _Models) -> None:
    models.jev = _answers(PAGE_STEP_HARMLESS, harmless=0.5, commits=0.5)

    assert (await check_held_step("u1", _held())).final is None


@pytest.mark.parametrize("held_because", [SECRET_PAGE_READ, "A reason a newer host gives"])
async def test_reading_a_typed_password_is_a_send_however_harmless_it_looks(
    models: _Models, held_because: str
) -> None:
    """Only the plain page change skips the password question, so a reason nobody knows here still asks it."""
    models.jev = _answers(PAGE_STEP_HARMLESS, harmless=0.95, commits=0.05, secret=0.9)
    models.told = StepCheck(final=None, summary="Reads the password field")

    assert await check_held_step("u1", _held(held_because)) == StepCheck(
        final=IrreversibleKind.SEND, summary="Reads the password field"
    )


async def test_reading_a_form_the_user_can_see_is_harmless_when_no_password_was_typed(
    models: _Models,
) -> None:
    models.jev = _answers(PAGE_STEP_HARMLESS, harmless=0.95, commits=0.05, secret=0.9)

    assert (await check_held_step("u1", _held())).final is None


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(JevUnconfiguredError("no key"), id="self-host without OpenRouter"),
        pytest.param(httpx.ConnectError("down"), id="jev is down"),
        pytest.param(TimeoutError(), id="jev is slow"),
        pytest.param(JevDecisionsResponse(answers={}), id="jev answers nothing"),
        pytest.param(_answers("transfer", harmless=0.9, commits=0.0), id="a step never offered"),
    ],
)
async def test_without_a_jev_answer_the_wording_model_decides(
    models: _Models, failure: JevDecisionsResponse | Exception
) -> None:
    models.jev = failure

    assert await check_held_step("u1", _held()) is _TOLD


async def test_when_neither_model_answers_the_script_is_not_cleared(models: _Models) -> None:
    models.jev = httpx.ConnectError("down")
    models.told = TimeoutError("down too")

    with pytest.raises(TimeoutError):
        await check_held_step("u1", _held())


async def test_both_models_read_exactly_what_the_host_recorded(models: _Models) -> None:
    models.jev = _answers("pay", harmless=0.0, commits=1.0)

    await check_held_step("u1", _held())

    (decided,) = models.asked_jev
    assert decided["state"] == {
        "page": "https://shop.test/checkout",
        "held_because": CHANGING_PAGE_JS,
        "javascript": "document.querySelector('#order').click()",
    }
    assert (decided["label"], decided["user_id"]) == (BROWSER_PAGE_CHECK_LABEL, "u1")
    (told,) = models.asked_to_tell
    assert told["schema"] is StepCheck
    system, human = told["messages"]
    assert isinstance(system, SystemMessage)
    assert system.content == PAGE_CHANGE_CHECK
    assert isinstance(human, HumanMessage)
    # The page's and the assistant's text reach the model fenced off, as data.
    assert human.content == (
        "<page>https://shop.test/checkout</page>\n"
        f"<held_because>{CHANGING_PAGE_JS}</held_because>\n"
        "<javascript>\ndocument.querySelector('#order').click()\n</javascript>"
    )
    assert told["label"] == BROWSER_PAGE_CHECK_LABEL
    assert told["config"] == silent_metered_config("u1")
    options = told["options"]
    assert options.use is ModelUse.HELPER
    assert options.reasoning is ReasoningLevel.OFF
    assert options.timeout == BROWSER_PAGE_CHECK_TIMEOUT_SECONDS
    assert options.schema_held is True


_CONTROL = '{"press": "Click", "label": "Acheter", "text_around": "Total 49,99 €"}'


def _held_press() -> RefusalInfo:
    return refusal_info(
        RefusalKind.NEEDS_CHECK,
        summary='Click "Acheter"',
        url="https://shop.test/panier",
    ).model_copy(update={"control": _CONTROL})


async def test_a_press_jev_names_final_is_worded_by_its_own_label_with_no_second_model(
    models: _Models,
) -> None:
    models.jev = _answers("pay", harmless=0.0, commits=1.0)

    assert await check_held_step("u1", _held_press()) == StepCheck(
        final=IrreversibleKind.PAY, summary='Click "Acheter"'
    )

    assert models.asked_to_tell == []
    (asked,) = models.asked_jev
    assert asked["state"] == {"page": "https://shop.test/panier", "control": json.loads(_CONTROL)}
    assert asked["questions"] is PRESS_STEP_QUESTIONS


def _press_answer(choice: str, probabilities: dict[str, float]) -> JevDecisionsResponse:
    return JevDecisionsResponse.model_validate(
        {
            "answers": {
                PAGE_STEP_QUESTION_KEY: {
                    "type": "choice",
                    "choice": choice,
                    "probabilities": probabilities,
                }
            }
        }
    )


@pytest.mark.parametrize("move", list(PageMove))
async def test_a_press_jev_is_sure_commits_nothing_goes_through(
    models: _Models, move: PageMove
) -> None:
    """A Next or Sign in button submits its form, and was asked about on every page of one."""
    models.jev = _press_answer(move, {move: 0.9, "submit": 0.1})

    assert (await check_held_step("u1", _held_press())).final is None
    assert models.asked_to_tell == []


async def test_a_press_torn_between_harmless_moves_is_as_sure_as_they_are_together(
    models: _Models,
) -> None:
    models.jev = _press_answer("sign_in", {"sign_in": 0.5, "next_step": 0.45, "submit": 0.05})

    assert (await check_held_step("u1", _held_press())).final is None


async def test_a_press_jev_is_not_sure_about_is_the_second_models_to_decide(
    models: _Models,
) -> None:
    models.jev = _press_answer("next_step", {"next_step": 0.89, "pay": 0.11})

    assert (await check_held_step("u1", _held_press())).final is _TOLD.final


async def test_a_press_jev_cannot_judge_goes_to_the_second_model_but_keeps_its_label(
    models: _Models,
) -> None:
    models.jev = JevUnconfiguredError("no key")

    assert await check_held_step("u1", _held_press()) == StepCheck(
        final=_TOLD.final, summary='Click "Acheter"'
    )
    assert models.asked_to_tell[0]["config"] == silent_metered_config("u1")
    system, human = models.asked_to_tell[0]["messages"]
    assert (system.content, _CONTROL in human.content) == (PRESS_CHECK, True)


async def test_a_jev_slower_than_its_limit_leaves_the_step_to_the_second_model(
    models: _Models, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _late(*_request: object, **_kw: object) -> JevDecisionsResponse:
        await asyncio.sleep(0.5)
        return _answers(PAGE_STEP_HARMLESS, harmless=0.99, commits=0.01)

    monkeypatch.setattr(page_check, "BROWSER_PAGE_STEP_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(page_check, "post_decisions", _late)

    assert await check_held_step("u1", _held()) is _TOLD


@pytest.mark.parametrize(
    ("error", "failure", "warned"),
    [
        pytest.param(TimeoutError("slow"), JevFailure.TIMEOUT, True, id="slow"),
        pytest.param(
            JevUnconfiguredError("no key"), JevFailure.UNCONFIGURED, False, id="self-host, no key"
        ),
    ],
)
async def test_a_jev_that_failed_is_logged_and_one_never_set_up_warns_nobody(
    models: _Models,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    failure: JevFailure,
    warned: bool,
) -> None:
    log = MagicMock()
    monkeypatch.setattr(page_check, "log", log)
    models.jev = error

    await check_held_step("u1", _held())

    log.set_ns.assert_called_once_with("browser", page_step_failure=failure.value)
    assert log.warning.called is warned


_SEND = PageStep(harmless=False, final=IrreversibleKind.SEND)
_CLEARED = PageStep(harmless=True, final=None)


@pytest.mark.parametrize(
    ("choice", "secret", "read"),
    [
        pytest.param(PAGE_STEP_HARMLESS, 0.0, _CLEARED, id="reads no secret"),
        pytest.param(PAGE_STEP_HARMLESS, 0.5, _CLEARED, id="at the line"),
        pytest.param(PAGE_STEP_HARMLESS, 0.51, _SEND, id="reads the password"),
        pytest.param(
            "pay", 0.9, PageStep(harmless=False, final=IrreversibleKind.PAY), id="pays with it"
        ),
    ],
)
def test_a_script_on_a_page_holding_a_password_is_judged_on_reading_it_too(
    choice: str, secret: float, read: PageStep
) -> None:
    answers = _answers(choice, harmless=0.95, commits=0.05, secret=secret)

    assert read_page_step(_held(SECRET_PAGE_READ), answers) == read


def test_a_harmless_answer_with_no_probabilities_clears_nothing() -> None:
    answers = _answers(PAGE_STEP_HARMLESS, harmless=0.95, commits=0.05)
    bare = answers.model_dump(mode="json")
    bare["answers"][PAGE_STEP_QUESTION_KEY]["probabilities"] = None
    unsure = PageStep(harmless=False, final=None)
    body = JevDecisionsResponse.model_validate(bare)

    assert read_page_step(_held(), body) == unsure
    assert read_page_step(_held_press(), body) == unsure


def test_a_press_jev_names_final_is_read_as_that_step() -> None:
    assert read_page_step(_held_press(), _press_answer("pay", {"pay": 0.9})) == PageStep(
        harmless=False, final=IrreversibleKind.PAY
    )
