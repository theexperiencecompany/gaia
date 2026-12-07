"""One browser_python cell: what GAIA answers it, and what the executor reads back."""

from __future__ import annotations

import pytest

from app.browser_host.sandbox_wire import Question, RefusalKind
from app.browser_host.wire import ConflictReason, RefusalInfo, RefusalNote
from app.constants.browser import (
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
from app.services.browser.page_check import PageCheck
from app.services.browser.sandbox_runner import (
    Answerer,
    CellImage,
    CellPage,
    CellQuestion,
    CellResult,
    CellTab,
)
from app.services.browser.secrets import RunSecrets
from app.services.browser.session import BrowserHostSession
from app.services.browser.store import JudgedStep
from app.utils.multimodal import image_content_block
from tests.browser_factories import refusal_info
from tests.unit.services.browser.conftest import FakeHostClient, live_browser

pytestmark = pytest.mark.unit

_PASSWORD = "hunter2-long"
_JS = "document.querySelector('form').submit()"
_SUMMARY = "Submit the form"


def _refusal(kind: RefusalKind, category: str = "", refusal_id: str = "r1") -> RefusalInfo:
    code = _JS if kind is RefusalKind.NEEDS_CHECK else ""
    url = "https://shop.test/apply"
    return refusal_info(
        kind, category=category, refusal_id=refusal_id, summary=_SUMMARY, url=url, code=code
    )


class _Cell:
    """The sandbox as run_python reaches it: the result each cell reports, and the questions it asks."""

    def __init__(self) -> None:
        self.result = CellResult()
        self.questions: list[CellQuestion] = []
        self.answers: list[dict[str, object]] = []
        self.codes: list[str] = []
        self.ran_for: list[tuple[str, str, str]] = []
        self.steps: list[dict[str, object]] = []

    async def run(
        self,
        user_id: str,
        conversation_id: str,
        host: BrowserHostSession,
        code: str,
        answer: Answerer,
    ) -> CellResult:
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
def verdict(monkeypatch: pytest.MonkeyPatch) -> list[PageCheck]:
    """Answer each held script with the next verdict queued here."""
    verdicts: list[PageCheck] = []

    async def check(user_id: str, refusal: RefusalInfo) -> PageCheck:
        assert refusal.code == _JS
        assert user_id == _browser().owner.user_id
        return verdicts.pop(0)

    monkeypatch.setattr(python_cell, "check_page_change", check)
    return verdicts


def _browser() -> LiveBrowser:
    return live_browser(
        secrets=RunSecrets({"pw": BrowserSecret(value=_PASSWORD, site="shop.test")})
    )


async def test_held_page_javascript_the_check_finds_harmless_is_let_through_on_the_host(
    cell: _Cell, verdict: list[PageCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    verdict.append(PageCheck(final=None, summary="Opens a menu"))
    cell.questions = [CellQuestion(type=Question.CHECK, refusal_id="r1")]
    browser = _browser()

    await python_cell.run_python(browser, "js(...)", "Opening the menu")

    assert cell.answers == [{"permitted": True}]
    assert leases.permitted == ["r1"]
    assert browser.record.judged == {}


async def test_page_javascript_once_found_harmless_on_a_site_is_not_judged_again(
    cell: _Cell, verdict: list[PageCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    leases.refusals["r2"] = _refusal(RefusalKind.NEEDS_CHECK)
    verdict.append(PageCheck(final=None, summary="Opens a menu"))
    cell.questions = [
        CellQuestion(type=Question.CHECK, refusal_id="r1"),
        CellQuestion(type=Question.CHECK, refusal_id="r2"),
    ]

    await python_cell.run_python(_browser(), "js(...)", "Opening the menu twice")

    assert cell.answers == [{"permitted": True}, {"permitted": True}]
    assert leases.permitted == ["r1", "r2"]


async def test_the_same_held_code_on_another_site_is_judged_again(
    cell: _Cell, verdict: list[PageCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    leases.refusals["r2"] = refusal_info(
        RefusalKind.NEEDS_CHECK,
        refusal_id="r2",
        summary=_SUMMARY,
        url="https://other.test/apply",
        code=_JS,
    )
    verdict.extend([PageCheck(final=None, summary="Opens a menu")] * 2)
    cell.questions = [
        CellQuestion(type=Question.CHECK, refusal_id="r1"),
        CellQuestion(type=Question.CHECK, refusal_id="r2"),
    ]

    await python_cell.run_python(_browser(), "js(...)", "Opening a menu on two sites")

    assert verdict == []
    assert leases.permitted == ["r1", "r2"]


async def test_a_different_held_step_after_a_harmless_one_is_judged_not_let_through(
    cell: _Cell, verdict: list[PageCheck], leases: FakeHostClient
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
            PageCheck(final=None, summary="Opens a menu"),
            PageCheck(final=IrreversibleKind.SUBMIT, summary="Pays"),
        ]
    )
    cell.questions = [
        CellQuestion(type=Question.CHECK, refusal_id="r1"),
        CellQuestion(type=Question.CHECK, refusal_id="r2"),
    ]

    await python_cell.run_python(_browser(), "js(...)", "Opening a menu, then paying")

    assert verdict == []
    assert cell.answers == [{"permitted": True}, {"permitted": False, "summary": "Pays"}]
    assert leases.permitted == ["r1"]


@pytest.mark.parametrize("kind", [RefusalKind.NEEDS_APPROVAL, RefusalKind.USER_ONLY])
async def test_a_check_asked_of_a_step_only_the_user_can_open_never_opens_it(
    cell: _Cell, verdict: list[PageCheck], leases: FakeHostClient, kind: RefusalKind
) -> None:
    leases.refusals["r1"] = _refusal(kind, category="submit")
    verdict.append(PageCheck(final=None, summary="Looks harmless"))
    cell.questions = [CellQuestion(type=Question.CHECK, refusal_id="r1")]

    await python_cell.run_python(_browser(), "js(...)", "Submitting")

    assert cell.answers == [{"permitted": False, "summary": _SUMMARY}]
    assert leases.permitted == []
    assert verdict, "the judge was asked about a step it has no say over"


async def test_held_page_javascript_that_submits_stays_held_and_its_step_is_kept_masked_for_the_gate(
    cell: _Cell, verdict: list[PageCheck], leases: FakeHostClient
) -> None:
    leases.refusals["r1"] = _refusal(RefusalKind.NEEDS_CHECK)
    verdict.append(PageCheck(final=IrreversibleKind.SUBMIT, summary=f"Submits {_PASSWORD}"))
    cell.questions = [CellQuestion(type=Question.CHECK, refusal_id="r1")]
    browser = _browser()

    await python_cell.run_python(browser, "js(...)", "Submitting")

    assert cell.answers == [{"permitted": False, "summary": "Submits <secret>pw</secret>"}]
    assert leases.permitted == []
    assert browser.record.judged == {
        "r1": JudgedStep(kind=IrreversibleKind.SUBMIT, step="Submits <secret>pw</secret>")
    }


async def test_a_secret_is_typed_by_the_host_bound_to_its_own_site(
    cell: _Cell, leases: FakeHostClient
) -> None:
    cell.questions = [CellQuestion(type=Question.TYPE_SECRET, name="pw")]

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
    cell.questions = [CellQuestion(type=Question.TYPE_SECRET, name="pw")]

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
        CellQuestion(type=Question.TYPE_SECRET, name="pw"),
        CellQuestion(type=Question.TYPE_SECRET, name="card"),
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
        page=CellPage(
            attached=CellTab(id="t1", url="https://shop.test/apply", title="Apply"),
            tabs=[
                CellTab(id="t1", url="https://shop.test/apply", title="Apply"),
                CellTab(id="t2", url="https://help.test/", title="Help"),
            ],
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
    cell.result = CellResult(output="clicked", page=CellPage(unread="target closed"))

    said = await python_cell.run_python(_browser(), "x", "Closing")

    assert said == "clicked\nPage: not read after the cell (target closed)"


async def test_a_cell_that_showed_a_screenshot_answers_with_its_image(cell: _Cell) -> None:
    cell.result = CellResult(output="ok", images=[CellImage(data="aGk=", media_type="image/png")])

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
        RefusalKind.USER_ONLY, UserOnlyStep.HUMAN_CHECK.value, refusal_id="r9"
    )
    cell.result = CellResult(
        error="Stopped",
        refusal=RefusalNote(refusal_id="r9", kind=RefusalKind.USER_ONLY, summary="x"),
    )
    browser = _browser()

    said = await python_cell.run_python(browser, "click_at_xy(1, 1)", "Clicking")

    assert said == USER_ONLY_REFUSED[UserOnlyStep.HUMAN_CHECK].format(summary=_SUMMARY)
    assert "Error:" not in said
    assert browser.record.user_step is not None
    assert browser.record.user_step.url == "https://shop.test/apply"


async def test_a_cell_runs_as_its_owner_on_its_host_and_shows_its_step_on_the_page_it_left(
    cell: _Cell,
) -> None:
    cell.result = CellResult(
        page=CellPage(attached=CellTab(id="t1", url="https://shop.test/a", title="A"))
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
        page=CellPage(attached=CellTab(id="t1", url="https://shop.test/a", title=""))
    )

    said = await python_cell.run_python(_browser(), "x", "Reading")

    assert said == "Page: (untitled) — https://shop.test/a"


@pytest.mark.parametrize(
    "question",
    [
        CellQuestion(type=Question.CHECK),
        CellQuestion(type=Question.TYPE_SECRET),
        CellQuestion(type=Question.REFUSED, refusal_id="r1"),
    ],
    ids=["check-without-refusal", "secret-without-name", "refused-is-the-runners-own"],
)
async def test_a_question_missing_what_it_asks_about_is_an_error(
    cell: _Cell, question: CellQuestion
) -> None:
    cell.questions = [question]

    with pytest.raises(ValueError, match="unknown question"):
        await python_cell.run_python(_browser(), "x", "Reading")
