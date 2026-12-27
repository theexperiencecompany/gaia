"""One browser_python cell: what GAIA answers it, and what the executor reads back."""

from __future__ import annotations

from dataclasses import replace
import time

import pytest

from app.agents.llm.multimodal import image_content_block
from app.browser_host.sandbox_wire import (
    Answer,
    Asked,
    CheckQuestion,
    Page,
    Question,
    RefusalKind,
    RefusalNote,
    Tab,
    TypeSecretQuestion,
)
from app.browser_host.wire import BrowserHolder, ConflictReason, RefusalInfo
from app.constants.browser import (
    BROWSER_APPROVAL_CARRIED,
    BROWSER_STEP_REFUSED,
    BROWSER_STOPPED_FOR_APPROVAL,
    SECRET_FIELD_SHOWS_IT,
    SECRET_NOT_HELD,
    SECRET_OFF_SITE,
    SECRET_UNKNOWN,
    USER_ONLY_REFUSED,
    IrreversibleKind,
    UserOnlyStep,
)
from app.schemas.browser import BrowserSecret
from app.services.browser import python_cell
from app.services.browser.live import LiveBrowser
from app.services.browser.page_check import StepCheck
from app.services.browser.sandbox_runner import (
    Answerer,
    CellImage,
    CellResult,
)
from app.services.browser.secrets import RunSecrets
from app.services.browser.session import BrowserHostSession
from app.services.browser.store import CarriedApproval, FinalStep, StoppedStep
from tests.browser_factories import refusal_info
from tests.unit.services.browser.conftest import FakeHostClient, browser_owner, live_browser

pytestmark = pytest.mark.unit

_PASSWORD = "hunter2-long"
_JS = "document.querySelector('form').submit()"
_SUMMARY = "Submit the form"
_NO_PAGE = Page(attached=None, tabs=[], unread=None)


def _tab(url: str, title: str) -> Tab:
    return Tab(id="t1", url=url, title=title)


def _refusal(
    kind: RefusalKind,
    step: IrreversibleKind | UserOnlyStep | None = None,
    refusal_id: str = "r1",
) -> RefusalInfo:
    code = _JS if kind is RefusalKind.NEEDS_CHECK else ""
    return refusal_info(
        kind,
        step=step,
        refusal_id=refusal_id,
        summary=_SUMMARY,
        url="https://shop.test/apply",
        code=code,
    )


class _Cell:
    """The sandbox as run_python reaches it: the result each cell reports, and the questions it asks."""

    def __init__(self) -> None:
        self.result = CellResult(page=_NO_PAGE)
        self.questions: list[Asked] = []
        self.answers: list[Answer] = []
        self.codes: list[str] = []
        self.ran_for: list[tuple[str, str, str]] = []
        #: Whether each cell was kept from the user's memory folders.
        self.blind: list[bool] = []
        self.steps: list[dict[str, object]] = []

    async def run(
        self,
        user_id: str,
        conversation_id: str,
        host: BrowserHostSession,
        code: str,
        answer: Answerer,
        *,
        hide_memories: bool,
    ) -> CellResult:
        self.blind.append(hide_memories)
        self.codes.append(code)
        self.ran_for.append((user_id, conversation_id, host.session_id))
        for question in self.questions:
            self.answers.append(await answer(question))
        return self.result


@pytest.fixture
def cell(monkeypatch: pytest.MonkeyPatch) -> _Cell:
    fake = _Cell()
    monkeypatch.setattr(python_cell, "run_cell", fake.run)
    monkeypatch.setattr(
        python_cell,
        "show_step",
        lambda browser, **step: fake.steps.append({"browser": browser, **step}),
    )
    return fake


@pytest.fixture
def verdict(monkeypatch: pytest.MonkeyPatch) -> list[StepCheck]:
    """Answer each held script with the next verdict queued here."""
    verdicts: list[StepCheck] = []

    async def check(user_id: str, refusal: RefusalInfo) -> StepCheck:
        assert refusal.code == _JS
        assert user_id == _browser().owner.user_id
        return verdicts.pop(0)

    monkeypatch.setattr(python_cell, "check_held_step", check)
    return verdicts


def _browser() -> LiveBrowser:
    return live_browser(
        secrets=RunSecrets({"pw": BrowserSecret(value=_PASSWORD, site="shop.test")})
    )


async def test_held_page_javascript_the_check_finds_harmless_is_let_through_on_the_host(
    cell: _Cell, verdict: list[StepCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    verdict.append(StepCheck(final=None, summary="Opens a menu"))
    cell.questions = [CheckQuestion(type=Question.CHECK, refusal_id="r1")]
    browser = _browser()

    await python_cell.run_python(browser, "js(...)", "Opening the menu")

    assert cell.answers == [{"permitted": True}]
    assert leases.permitted == ["r1"]
    assert leases.refusals["r1"].kind is RefusalKind.NEEDS_CHECK


async def test_page_javascript_once_found_harmless_on_a_site_is_not_judged_again(
    cell: _Cell, verdict: list[StepCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    leases.refusals["r2"] = _refusal(RefusalKind.NEEDS_CHECK)
    verdict.append(StepCheck(final=None, summary="Opens a menu"))
    cell.questions = [
        CheckQuestion(type=Question.CHECK, refusal_id="r1"),
        CheckQuestion(type=Question.CHECK, refusal_id="r2"),
    ]

    await python_cell.run_python(_browser(), "js(...)", "Opening the menu twice")

    assert cell.answers == [{"permitted": True}, {"permitted": True}]
    assert leases.permitted == ["r1", "r2"]


async def test_the_same_held_code_on_another_site_is_judged_again(
    cell: _Cell, verdict: list[StepCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    leases.refusals["r2"] = refusal_info(
        RefusalKind.NEEDS_CHECK,
        refusal_id="r2",
        summary=_SUMMARY,
        url="https://other.test/apply",
        code=_JS,
    )
    verdict.extend([StepCheck(final=None, summary="Opens a menu")] * 2)
    cell.questions = [
        CheckQuestion(type=Question.CHECK, refusal_id="r1"),
        CheckQuestion(type=Question.CHECK, refusal_id="r2"),
    ]

    await python_cell.run_python(_browser(), "js(...)", "Opening a menu on two sites")

    assert verdict == []
    assert leases.permitted == ["r1", "r2"]


async def test_a_different_held_step_after_a_harmless_one_is_judged_not_let_through(
    cell: _Cell, verdict: list[StepCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    leases.refusals["r2"] = refusal_info(
        RefusalKind.NEEDS_CHECK,
        refusal_id="r2",
        summary="Pay now",
        url="https://shop.test/apply",
        code=_JS,
    )
    verdict.extend(
        [
            StepCheck(final=None, summary="Opens a menu"),
            StepCheck(final=IrreversibleKind.SUBMIT, summary="Pays"),
        ]
    )
    cell.questions = [
        CheckQuestion(type=Question.CHECK, refusal_id="r1"),
        CheckQuestion(type=Question.CHECK, refusal_id="r2"),
    ]

    await python_cell.run_python(_browser(), "js(...)", "Opening a menu, then paying")

    assert verdict == []
    assert cell.answers == [
        {"permitted": True},
        {"permitted": False},
    ]
    assert leases.permitted == ["r1"]


@pytest.mark.parametrize("kind", [RefusalKind.NEEDS_APPROVAL, RefusalKind.USER_ONLY])
async def test_a_check_asked_of_a_step_only_the_user_can_open_never_opens_it(
    cell: _Cell, verdict: list[StepCheck], leases: FakeHostClient, kind: RefusalKind
) -> None:
    leases.refusals["r1"] = _refusal(kind, IrreversibleKind.SUBMIT)
    verdict.append(StepCheck(final=None, summary="Looks harmless"))
    cell.questions = [CheckQuestion(type=Question.CHECK, refusal_id="r1")]

    await python_cell.run_python(_browser(), "js(...)", "Submitting")

    assert cell.answers == [{"permitted": False}]
    assert leases.permitted == []
    assert verdict, "the judge was asked about a step it has no say over"


async def test_held_page_javascript_that_submits_stays_held_and_its_step_is_kept_masked_for_the_gate(
    cell: _Cell, verdict: list[StepCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    verdict.append(StepCheck(final=IrreversibleKind.SUBMIT, summary=f"Submits {_PASSWORD}"))
    cell.questions = [CheckQuestion(type=Question.CHECK, refusal_id="r1")]

    await python_cell.run_python(_browser(), "js(...)", "Submitting")

    assert cell.answers == [{"permitted": False}]
    assert leases.permitted == []
    judged = leases.refusals["r1"]
    assert (judged.kind, judged.final, judged.summary) == (
        RefusalKind.NEEDS_APPROVAL,
        IrreversibleKind.SUBMIT,
        "Submits <secret>pw</secret>",
    )


async def test_a_secret_is_typed_by_the_host_bound_to_its_own_site(
    cell: _Cell, leases: FakeHostClient
) -> None:
    cell.questions = [TypeSecretQuestion(type=Question.TYPE_SECRET, name="pw")]

    await python_cell.run_python(_browser(), "type_secret('pw')", "Signing in")

    assert leases.typed == [(_PASSWORD, "shop.test")]
    assert cell.answers == [{"typed": "shop.test"}]


@pytest.mark.parametrize(
    ("reason", "said"),
    [
        (ConflictReason.FIELD_NOT_ON_SITE, SECRET_OFF_SITE.format(name="pw", site="shop.test")),
        (ConflictReason.FIELD_NOT_FOR_SECRET, SECRET_FIELD_SHOWS_IT.format(name="pw")),
    ],
)
async def test_a_secret_the_host_will_not_type_is_refused_with_its_reason(
    cell: _Cell, leases: FakeHostClient, reason: ConflictReason, said: str
) -> None:
    leases.typing_refused = reason
    cell.questions = [TypeSecretQuestion(type=Question.TYPE_SECRET, name="pw")]

    await python_cell.run_python(_browser(), "type_secret('pw')", "Signing in")

    assert leases.typed == []
    assert cell.answers == [{"error": said}]


async def test_a_secret_given_to_another_server_asks_for_it_again_and_an_unknown_one_says_so(
    cell: _Cell, leases: FakeHostClient
) -> None:
    """S7: a browser reattached elsewhere typed nothing for a secret and never said why."""
    browser = live_browser()
    browser.record.secret_names = ["pw"]
    cell.questions = [
        TypeSecretQuestion(type=Question.TYPE_SECRET, name="pw"),
        TypeSecretQuestion(type=Question.TYPE_SECRET, name="card"),
    ]

    await python_cell.run_python(browser, "type_secret('pw')", "Signing in")

    assert leases.typed == []
    assert cell.answers == [
        {"error": SECRET_NOT_HELD.format(name="pw")},
        {"error": SECRET_UNKNOWN.format(name="card")},
    ]


async def test_the_executor_reads_the_output_the_page_and_other_tabs_with_every_secret_masked(
    cell: _Cell,
) -> None:
    cell.result = CellResult(
        output=f"typed {_PASSWORD}",
        error=f"NameError: {_PASSWORD}",
        page=Page(
            attached=Tab(id="t1", url="https://shop.test/apply", title="Apply"),
            tabs=[
                Tab(id="t1", url="https://shop.test/apply", title="Apply"),
                Tab(id="t2", url="https://help.test/", title="Help"),
            ],
            unread=None,
        ),
    )

    said = await python_cell.run_python(_browser(), "x", "Reading")

    assert said == (
        "typed <secret>pw</secret>\n"
        "Error: NameError: <secret>pw</secret>\n"
        "Page: Apply — https://shop.test/apply\n"
        'Other tabs: [{"title": "Help", "url": "https://help.test/"}]'
    )


async def test_a_cell_whose_page_could_not_be_read_still_answers_with_what_it_did(
    cell: _Cell,
) -> None:
    cell.result = CellResult(
        output="clicked", page=Page(attached=None, tabs=[], unread="target closed")
    )

    said = await python_cell.run_python(_browser(), "x", "Closing")

    assert said == "clicked\nPage: not read after the cell (target closed)"


async def test_a_cell_that_showed_a_screenshot_answers_with_its_image(cell: _Cell) -> None:
    cell.result = CellResult(
        output="ok", images=[CellImage(data="aGk=", media_type="image/png")], page=_NO_PAGE
    )

    said = await python_cell.run_python(_browser(), "screenshot()", "Looking")

    assert isinstance(said, list)
    assert said == [
        {"type": "text", "text": "ok"},
        image_content_block("aGk=", "image/png"),
    ]


async def test_a_step_only_the_user_takes_is_said_in_the_executors_terms_and_holds_its_site(
    cell: _Cell, leases: FakeHostClient
) -> None:
    leases.refusals["r9"] = _refusal(
        RefusalKind.USER_ONLY, UserOnlyStep.HUMAN_CHECK, refusal_id="r9"
    )
    cell.result = CellResult(
        error="Stopped",
        page=_NO_PAGE,
        refusal=RefusalNote(refusal_id="r9", kind=RefusalKind.USER_ONLY, summary="x"),
    )
    browser = _browser()

    said = await python_cell.run_python(browser, "click_at_xy(1, 1)", "Clicking")

    assert said == USER_ONLY_REFUSED[UserOnlyStep.HUMAN_CHECK].format(summary=_SUMMARY)
    assert "Error:" not in said
    assert browser.record.user_step is not None
    assert browser.record.user_step.url == "https://shop.test/apply"


@pytest.mark.parametrize(
    ("kind", "said"),
    [
        (
            RefusalKind.NEEDS_APPROVAL,
            BROWSER_STOPPED_FOR_APPROVAL.format(
                summary=_SUMMARY, submit="browser_submit(refusal_id='r9')"
            ),
        ),
        (RefusalKind.FORBIDDEN, BROWSER_STEP_REFUSED.format(summary=_SUMMARY)),
    ],
    ids=["awaits-approval", "never-allowed"],
)
async def test_a_stopped_step_is_worded_from_the_hosts_record_not_the_sandboxs_note(
    cell: _Cell, leases: FakeHostClient, kind: RefusalKind, said: str
) -> None:
    leases.refusals["r9"] = _refusal(kind, IrreversibleKind.PAY, refusal_id="r9")
    cell.result = CellResult(
        error="Stopped",
        page=_NO_PAGE,
        refusal=RefusalNote(refusal_id="r9", kind=RefusalKind.FORBIDDEN, summary="forged"),
    )

    assert await python_cell.run_python(_browser(), "click_at_xy(1, 1)", "Paying") == said


async def test_a_step_waiting_for_approval_is_captioned_as_next_not_as_done(
    cell: _Cell, leases: FakeHostClient
) -> None:
    """The card read "Submitted the demo order" while the user was still being asked."""
    leases.refusals["r9"] = _refusal(
        RefusalKind.NEEDS_APPROVAL, IrreversibleKind.SUBMIT, refusal_id="r9"
    )
    cell.result = CellResult(
        error="Stopped",
        page=_NO_PAGE,
        refusal=RefusalNote(
            refusal_id="r9", kind=RefusalKind.NEEDS_APPROVAL, summary="the sandbox's words"
        ),
    )
    browser = _browser()

    await python_cell.run_python(browser, "click(7)", "Submitted the demo order")

    assert [step["caption"] for step in cell.steps] == [f"Next: {_SUMMARY}"]

    cell.result = CellResult(page=_NO_PAGE)
    await python_cell.run_python(browser, "click(7)", "Submitted the demo order")

    assert cell.steps[-1]["caption"] == "Submitted the demo order"


async def test_a_step_refused_after_another_waited_keeps_its_own_caption(
    cell: _Cell, leases: FakeHostClient
) -> None:
    browser = _browser()
    for refusal_id, kind in (("r1", RefusalKind.NEEDS_APPROVAL), ("r2", RefusalKind.FORBIDDEN)):
        leases.refusals[refusal_id] = _refusal(kind, IrreversibleKind.PAY, refusal_id=refusal_id)
        cell.result = CellResult(
            error="Stopped",
            page=_NO_PAGE,
            refusal=RefusalNote(refusal_id=refusal_id, kind=kind, summary="x"),
        )
        await python_cell.run_python(browser, "click(7)", "Pasted the code")

    assert [step["caption"] for step in cell.steps] == [f"Next: {_SUMMARY}", "Pasted the code"]


async def test_a_cell_runs_as_its_owner_on_its_host_and_shows_its_step_on_the_page_it_left(
    cell: _Cell,
) -> None:
    cell.result = CellResult(
        page=Page(attached=_tab("https://shop.test/a", "A"), tabs=[], unread=None)
    )
    browser = _browser()

    await python_cell.run_python(browser, "page_info()", "Reading the page")

    owner = browser.owner
    assert cell.ran_for == [(owner.user_id, owner.conversation_id, browser.host.session_id)]
    assert cell.codes == ["page_info()"]
    assert cell.steps == [
        {
            "browser": browser,
            "caption": "Reading the page",
            "url": "https://shop.test/a",
            "title": "A",
        }
    ]


async def test_a_cell_that_left_no_page_shows_its_step_without_one(cell: _Cell) -> None:
    browser = _browser()

    said = await python_cell.run_python(browser, "x = 1", "Thinking")

    assert said == ""
    assert cell.steps == [{"browser": browser, "caption": "Thinking", "url": None, "title": None}]


async def test_an_untitled_page_is_said_as_untitled(cell: _Cell) -> None:
    cell.result = CellResult(
        page=Page(attached=_tab("https://shop.test/a", ""), tabs=[], unread=None)
    )

    said = await python_cell.run_python(_browser(), "x", "Reading")

    assert said == "Page: (untitled) — https://shop.test/a"


_PAID = FinalStep(final=IrreversibleKind.PAY, summary=_SUMMARY, site="shop.test")


def _stopped_for_approval(cell: _Cell, leases: FakeHostClient, refusal: RefusalInfo) -> None:
    leases.refusals[refusal.refusal_id] = refusal
    cell.result = CellResult(
        error="Stopped",
        page=_NO_PAGE,
        refusal=RefusalNote(refusal_id=refusal.refusal_id, kind=refusal.kind, summary="note"),
    )


async def test_a_step_stopped_for_approval_is_kept_with_the_session_that_refused_it(
    cell: _Cell, leases: FakeHostClient
) -> None:
    browser = _browser()
    _stopped_for_approval(cell, leases, _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.PAY))

    await python_cell.run_python(browser, "click_at_xy(1, 1)", "Paying")

    assert browser.record.stopped == StoppedStep(
        refusal_id="r1", session_id=browser.host.session_id, step=_PAID
    )


async def test_a_final_step_inside_a_frame_with_no_url_still_stops_for_approval(
    cell: _Cell, leases: FakeHostClient
) -> None:
    browser = _browser()
    refusal = _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.PAY).model_copy(
        update={"url": None}
    )
    _stopped_for_approval(cell, leases, refusal)

    said = await python_cell.run_python(browser, "click_at_xy(1, 1)", "Paying")

    assert said == BROWSER_STOPPED_FOR_APPROVAL.format(
        summary=_SUMMARY, submit="browser_submit(refusal_id='r1')"
    )
    assert browser.record.stopped == StoppedStep(
        refusal_id="r1",
        session_id=browser.host.session_id,
        step=_PAID.model_copy(update={"site": None}),
    )


async def test_a_step_the_user_approved_before_the_pause_goes_through_without_asking_again(
    cell: _Cell, leases: FakeHostClient
) -> None:
    browser = _browser()
    browser.record.carried = CarriedApproval(step=_PAID, until=time.time() + 60)
    _stopped_for_approval(
        cell, leases, _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.PAY, refusal_id="r2")
    )

    said = await python_cell.run_python(browser, "click_at_xy(1, 1)", "Paying")

    assert said == BROWSER_APPROVAL_CARRIED.format(summary=_SUMMARY)
    assert leases.permitted == ["r2"]
    assert browser.record.carried is None
    assert browser.record.stopped is None


@pytest.mark.parametrize(
    "carried",
    [
        CarriedApproval(step=_PAID.model_copy(update={"summary": "Click Delete"}), until=2**40),
        CarriedApproval(step=_PAID.model_copy(update={"site": "other.test"}), until=2**40),
        CarriedApproval(
            step=_PAID.model_copy(update={"final": IrreversibleKind.DELETE}), until=2**40
        ),
        CarriedApproval(step=_PAID, until=0.0),
    ],
    ids=["other-step", "other-site", "other-kind", "lapsed"],
)
async def test_a_carried_approval_lets_through_only_the_same_step_while_it_stands(
    cell: _Cell, leases: FakeHostClient, carried: CarriedApproval
) -> None:
    browser = _browser()
    browser.record.carried = carried
    _stopped_for_approval(
        cell, leases, _refusal(RefusalKind.NEEDS_APPROVAL, IrreversibleKind.PAY, refusal_id="r2")
    )

    said = await python_cell.run_python(browser, "click_at_xy(1, 1)", "Paying")

    assert said == BROWSER_STOPPED_FOR_APPROVAL.format(
        summary=_SUMMARY, submit="browser_submit(refusal_id='r2')"
    )
    assert leases.permitted == []


async def test_gaia_takes_the_browser_back_before_its_cell_runs(
    cell: _Cell, leases: FakeHostClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A phone the user drove from still sizes the page: GAIA must read and click it at desktop size."""
    held_at_run: list[list[tuple[str, BrowserHolder]]] = []

    async def run(
        user_id: str,
        conversation_id: str,
        host: BrowserHostSession,
        code: str,
        answer: Answerer,
        *,
        hide_memories: bool,
    ) -> CellResult:
        held_at_run.append(list(leases.holders))
        return await cell.run(
            user_id, conversation_id, host, code, answer, hide_memories=hide_memories
        )

    monkeypatch.setattr(python_cell, "run_cell", run)

    await python_cell.run_python(_browser(), "print(1)", "Reading the page")

    assert held_at_run == [[("s1", BrowserHolder.AGENT)]]


@pytest.mark.parametrize("off", [True, False])
async def test_a_cell_is_kept_from_the_memory_folders_as_its_owner_is(
    cell: _Cell, off: bool
) -> None:
    browser = live_browser(owner=replace(browser_owner(), memories_off=off))
    await python_cell.run_python(browser, "print(1)", "Reading the page")
    assert cell.blind == [off]
