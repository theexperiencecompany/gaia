"""Coverage for the browser-task history service's persistence functions.

record_browser_task, delete_browser_task and list_browser_tasks had no tests
at all. Frames and caption regression coverage lives in test_tasks_frames.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.constants.browser import BrowserRunFailure, BrowserSessionStatus
from app.db.repositories.browser_profiles import browser_profile_repository
from app.db.repositories.browser_tasks import browser_task_repository
from app.models.browser_task_models import BrowserTaskDocument
from app.schemas.browser import BrowserResultSnapshot
from app.services.browser.tasks import (
    BrowserTaskRecord,
    delete_browser_task,
    list_browser_tasks,
    record_browser_task,
    site_waiting_on_user,
)


def _result(**kw: object) -> BrowserResultSnapshot:
    """Return a valid result snapshot, with any field overridden by kw."""
    return BrowserResultSnapshot(
        status=BrowserSessionStatus.COMPLETED,
        success=True,
        summary="done",
        steps=2,
        replay_url="https://cdn/replay.mp4",
    ).model_copy(update=kw)


def _doc(**kw: object) -> BrowserTaskDocument:
    """Return a valid task document, with any field overridden by kw."""
    return BrowserTaskDocument(
        user_id="u1",
        conversation_id="c1",
        task="find a keyboard",
        status=BrowserSessionStatus.COMPLETED,
        success=True,
        session_id="sess1",
        steps=1,
        step_goals=["Opening"],
        step_screenshots=["https://cdn/1.png"],
    ).model_copy(update=kw)


@pytest.mark.unit
async def test_record_browser_task_persists_every_field(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_create = AsyncMock(return_value=_doc())
    monkeypatch.setattr("app.services.browser.tasks.browser_task_repository.create", mock_create)

    await record_browser_task(
        BrowserTaskRecord(
            user_id="u1",
            conversation_id="c1",
            task="find a keyboard",
            session_id="sess1",
            source="telegram",
        ),
        _result(
            status=BrowserSessionStatus.FAILED,
            success=False,
            steps=4,
            replay_url="https://cdn/r.mp4",
        ),
        actions=17,
        step_goals=["Opening", "Typing"],
        step_screenshots=["https://cdn/1.png", ""],
    )

    saved = mock_create.await_args.args[0]
    assert saved.user_id == "u1"
    assert saved.conversation_id == "c1"
    assert saved.task == "find a keyboard"
    assert saved.session_id == "sess1"
    assert saved.status == BrowserSessionStatus.FAILED
    assert saved.success is False
    assert saved.steps == 4
    assert saved.actions == 17
    assert saved.step_goals == ["Opening", "Typing"]
    assert saved.step_screenshots == ["https://cdn/1.png", ""]
    assert saved.source == "telegram"
    assert saved.replay_url == "https://cdn/r.mp4"


@pytest.mark.unit
async def test_record_browser_task_defaults_goals_screenshots_and_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """step_goals and step_screenshots default to an empty list, not None, and source to an empty string."""
    mock_create = AsyncMock(return_value=_doc())
    monkeypatch.setattr("app.services.browser.tasks.browser_task_repository.create", mock_create)

    await record_browser_task(
        BrowserTaskRecord(
            user_id="u1",
            conversation_id="c1",
            task="find a keyboard",
            session_id="sess1",
        ),
        _result(),
        actions=0,
    )

    saved = mock_create.await_args.args[0]
    assert saved.step_goals == []
    assert saved.step_screenshots == []
    assert saved.source == ""


@pytest.mark.unit
async def test_delete_browser_task_scopes_by_user_and_returns_repository_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_delete = AsyncMock(return_value=True)
    monkeypatch.setattr("app.services.browser.tasks.browser_task_repository.delete", mock_delete)

    deleted = await delete_browser_task("u1", "task-123")

    assert deleted is True
    mock_delete.assert_awaited_once_with("task-123", user_id="u1")


@pytest.mark.unit
async def test_delete_browser_task_returns_false_when_repository_reports_no_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.browser.tasks.browser_task_repository.delete", AsyncMock(return_value=False)
    )

    assert await delete_browser_task("u1", "missing") is False


@pytest.mark.unit
async def test_list_browser_tasks_maps_every_field_and_preserves_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docs = [
        _doc(
            id="a",
            task="first",
            created_at=datetime(2026, 9, 1, 12, 0, tzinfo=UTC),
            steps=1,
            step_goals=["Opening"],
            step_screenshots=["https://cdn/1.png"],
            source="web",
        ),
        _doc(
            id="b",
            task="second",
            status=BrowserSessionStatus.FAILED,
            success=False,
            steps=0,
            step_goals=[],
            step_screenshots=[],
        ),
    ]
    mock_list = AsyncMock(return_value=docs)
    monkeypatch.setattr(
        "app.services.browser.tasks.browser_task_repository.list_recent_for_user", mock_list
    )

    results = await list_browser_tasks("u1", limit=7)

    mock_list.assert_awaited_once_with("u1", limit=7)
    assert [r.id for r in results] == ["a", "b"]
    first, second = results
    assert first.task == "first"
    assert first.status == BrowserSessionStatus.COMPLETED
    assert first.success is True
    assert first.steps == 1
    assert first.conversation_id == "c1"
    assert first.created_at == datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
    assert first.source == "web"
    assert [f.url for f in first.frames] == ["https://cdn/1.png"]
    assert second.status == BrowserSessionStatus.FAILED
    assert second.success is False
    assert second.frames == []


@pytest.mark.unit
async def test_list_browser_tasks_uses_the_caller_supplied_limit_and_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_list = AsyncMock(return_value=[])
    monkeypatch.setattr(
        "app.services.browser.tasks.browser_task_repository.list_recent_for_user", mock_list
    )

    await list_browser_tasks("u1")

    mock_list.assert_awaited_once_with("u1", limit=20)


# ---------------------------------------------------------------------------
# a domain still waiting on the user holds back every unattended run there
# ---------------------------------------------------------------------------

BLOCKED_AT = datetime(2026, 11, 10, 17, 0, tzinfo=UTC)
SHOPIFY = "shopify.com"
REVIEW_ORDER = "Review order 143623 at admin.shopify.com/store/indiquehair/orders/7841139654793"


class _World:
    """Hold the user's newest handoff per domain and their saved logins, as the two repositories do."""

    def __init__(self, last: BrowserTaskDocument | None) -> None:
        #: The newest run that handed a step over, by (user, domain).
        self.handoffs: dict[tuple[str, str], BrowserTaskDocument] = (
            {} if last is None else {("u1", SHOPIFY): last}
        )
        #: Saved logins by user: (domain, when it was last written).
        self.logins: dict[str, list[tuple[str, datetime]]] = {}

    async def latest_handoff_on(self, user_id: str, domain: str) -> BrowserTaskDocument | None:
        return self.handoffs.get((user_id, domain))

    async def list_for_user(self, user_id: str) -> list[MagicMock]:
        return [
            MagicMock(domain=domain, updated_at=at) for domain, at in self.logins.get(user_id, [])
        ]


def _world(monkeypatch: pytest.MonkeyPatch, last: BrowserTaskDocument | None) -> _World:
    world = _World(last)
    monkeypatch.setattr(browser_task_repository, "latest_handoff_on", world.latest_handoff_on)
    monkeypatch.setattr(browser_profile_repository, "list_for_user", world.list_for_user)
    return world


def _blocked(**kw: object) -> BrowserTaskDocument:
    """Return the run Shopify order todos kept repeating: it stopped on a login nobody finished."""
    return _doc(
        status=BrowserSessionStatus.FAILED,
        success=False,
        failure=BrowserRunFailure.HANDOFF_TIMEOUT,
        handoff_domain=SHOPIFY,
        created_at=BLOCKED_AT,
    ).model_copy(update=kw)


@pytest.mark.unit
async def test_a_task_naming_a_domain_whose_handoff_went_unanswered_is_held_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: one account's todos re-ran the same blocked Shopify run dozens of times, most with no start page."""
    _world(monkeypatch, _blocked(conversation_id="another-todos-chat"))

    assert await site_waiting_on_user("u1", REVIEW_ORDER, None) == SHOPIFY


@pytest.mark.unit
async def test_a_start_page_on_any_subdomain_is_held_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sign-in that went unanswered was on accounts.shopify.com; the next run starts on admin."""
    _world(monkeypatch, _blocked())

    assert (
        await site_waiting_on_user("u1", "review the order", "https://admin.shopify.com/store/x")
        == SHOPIFY
    )


@pytest.mark.unit
async def test_a_login_saved_on_the_domain_after_the_handoff_frees_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, _blocked())
    world.logins["u1"] = [
        ("example.com", BLOCKED_AT + timedelta(hours=3)),
        ("accounts.shopify.com", BLOCKED_AT + timedelta(hours=2)),
    ]

    assert await site_waiting_on_user("u1", REVIEW_ORDER, None) is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "saved_at",
    [BLOCKED_AT - timedelta(minutes=5), BLOCKED_AT],
    ids=["before-the-handoff", "as-the-run-was-recorded"],
)
async def test_a_login_saved_no_later_than_the_handoff_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, saved_at: datetime
) -> None:
    """The run's own release saves its seeded login before the record: that is no change."""
    world = _world(monkeypatch, _blocked())
    world.logins["u1"] = [("admin.shopify.com", saved_at)]

    assert await site_waiting_on_user("u1", REVIEW_ORDER, None) == SHOPIFY


@pytest.mark.unit
async def test_a_login_on_another_domain_or_another_users_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, _blocked())
    later = BLOCKED_AT + timedelta(hours=2)
    world.logins["u1"] = [("notshopify.com", later)]
    world.logins["u2"] = [(SHOPIFY, later)]

    assert await site_waiting_on_user("u1", REVIEW_ORDER, None) == SHOPIFY


@pytest.mark.unit
async def test_another_domain_another_user_and_no_named_host_are_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _world(monkeypatch, _blocked())

    assert await site_waiting_on_user("u1", "read my mail", "https://mail.google.com/") is None
    assert await site_waiting_on_user("u2", REVIEW_ORDER, None) is None
    assert await site_waiting_on_user("u1", "review the order", None) is None


@pytest.mark.unit
async def test_every_named_domain_is_checked_not_only_the_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _world(monkeypatch, _blocked())

    task = f"Compare mail.google.com with {REVIEW_ORDER}"
    assert await site_waiting_on_user("u1", task, "https://mail.google.com/") == SHOPIFY


@pytest.mark.unit
@pytest.mark.parametrize(
    "last",
    [
        None,
        _doc(handoff_domain=SHOPIFY),
        _doc(status=BrowserSessionStatus.FAILED, success=False, handoff_domain=SHOPIFY),
        _doc(
            status=BrowserSessionStatus.FAILED,
            success=False,
            failure=BrowserRunFailure.GOAL_NOT_ACHIEVED,
            handoff_domain=SHOPIFY,
        ),
    ],
    ids=[
        "no-handoff-yet",
        "user-answered-and-it-succeeded",
        "unknown-failure",
        "goal-not-achieved",
    ],
)
async def test_a_domain_whose_last_handoff_was_not_left_unanswered_is_free(
    monkeypatch: pytest.MonkeyPatch, last: BrowserTaskDocument | None
) -> None:
    _world(monkeypatch, last)

    assert await site_waiting_on_user("u1", REVIEW_ORDER, None) is None


@pytest.mark.unit
async def test_record_browser_task_keeps_why_it_failed_and_where_it_handed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_create = AsyncMock(return_value=_doc())
    monkeypatch.setattr("app.services.browser.tasks.browser_task_repository.create", mock_create)

    await record_browser_task(
        BrowserTaskRecord(
            user_id="u1",
            conversation_id="c1",
            task="review the order",
            session_id="sess1",
            failure=BrowserRunFailure.HANDOFF_TIMEOUT,
            handoff_domain=SHOPIFY,
        ),
        _result(status=BrowserSessionStatus.FAILED, success=False),
        actions=3,
    )

    saved = mock_create.await_args.args[0]
    assert saved.failure is BrowserRunFailure.HANDOFF_TIMEOUT
    assert saved.handoff_domain == SHOPIFY
