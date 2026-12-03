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
# a site still waiting on the user holds back every unattended run there
# ---------------------------------------------------------------------------

BLOCKED_AT = datetime(2026, 11, 10, 17, 0, tzinfo=UTC)
SHOPIFY_ORDER = "https://admin.shopify.com/store/indiquehair/orders/7841139654793"
SHOPIFY = "admin.shopify.com"


class _World:
    """Hold the user's newest browser run per site and their saved logins, as the two repositories do."""

    def __init__(self, last: BrowserTaskDocument | None) -> None:
        #: The newest run by (user, start site).
        self.runs: dict[tuple[str, str], BrowserTaskDocument] = (
            {} if last is None else {("u1", SHOPIFY): last}
        )
        #: Saved logins by (user, domain): when each was last written.
        self.logins: dict[tuple[str, str], datetime] = {}

    async def latest_on_site(self, user_id: str, site: str) -> BrowserTaskDocument | None:
        return self.runs.get((user_id, site))

    async def get_for_domain(self, user_id: str, domain: str) -> MagicMock | None:
        at = self.logins.get((user_id, domain))
        return None if at is None else MagicMock(domain=domain, updated_at=at)


def _world(monkeypatch: pytest.MonkeyPatch, last: BrowserTaskDocument | None) -> _World:
    world = _World(last)
    monkeypatch.setattr(browser_task_repository, "latest_on_site", world.latest_on_site)
    monkeypatch.setattr(browser_profile_repository, "get_for_domain", world.get_for_domain)
    return world


def _blocked(**kw: object) -> BrowserTaskDocument:
    """Return the run Shopify order todos kept repeating: it stopped on a login nobody finished."""
    return _doc(
        status=BrowserSessionStatus.FAILED,
        success=False,
        failure=BrowserRunFailure.HANDOFF_TIMEOUT,
        start_site=SHOPIFY,
        created_at=BLOCKED_AT,
    ).model_copy(update=kw)


@pytest.mark.unit
async def test_a_site_whose_last_run_stopped_waiting_on_the_user_holds_back_any_run_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: one account's todos re-ran the same blocked Shopify run dozens of times."""
    _world(monkeypatch, _blocked(conversation_id="another-todos-chat"))

    assert await site_waiting_on_user("u1", "https://admin.shopify.com/store/x/orders/1") == SHOPIFY


@pytest.mark.unit
async def test_a_www_start_page_is_on_the_bare_site(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(monkeypatch, None)
    world.runs["u1", "shopify.com"] = _blocked(start_site="shopify.com")

    assert await site_waiting_on_user("u1", "https://www.shopify.com/admin") == "shopify.com"


@pytest.mark.unit
async def test_a_login_saved_after_the_blocked_run_frees_the_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A run on the subdomain loads the parent domain's login, so one saved there since counts."""
    world = _world(monkeypatch, _blocked())
    world.logins["u1", "shopify.com"] = BLOCKED_AT + timedelta(hours=2)

    assert await site_waiting_on_user("u1", SHOPIFY_ORDER) is None


@pytest.mark.unit
async def test_a_login_saved_before_the_blocked_run_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, _blocked())
    world.logins["u1", SHOPIFY] = BLOCKED_AT - timedelta(minutes=5)

    assert await site_waiting_on_user("u1", SHOPIFY_ORDER) == SHOPIFY


@pytest.mark.unit
async def test_a_login_saved_as_the_blocked_run_was_recorded_is_not_newer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run's own release saves its seeded login before the record: that is no change."""
    world = _world(monkeypatch, _blocked())
    world.logins["u1", SHOPIFY] = BLOCKED_AT

    assert await site_waiting_on_user("u1", SHOPIFY_ORDER) == SHOPIFY


@pytest.mark.unit
async def test_another_users_new_login_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, _blocked())
    world.logins["u2", SHOPIFY] = BLOCKED_AT + timedelta(hours=2)

    assert await site_waiting_on_user("u1", SHOPIFY_ORDER) == SHOPIFY


@pytest.mark.unit
async def test_another_site_and_another_user_are_free(monkeypatch: pytest.MonkeyPatch) -> None:
    _world(monkeypatch, _blocked())

    assert await site_waiting_on_user("u1", "https://mail.google.com/") is None
    assert await site_waiting_on_user("u2", SHOPIFY_ORDER) is None


@pytest.mark.unit
async def test_a_run_with_no_start_page_is_never_held_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _world(monkeypatch, _blocked())

    assert await site_waiting_on_user("u1", None) is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "last",
    [
        None,
        _doc(start_site=SHOPIFY),
        _doc(status=BrowserSessionStatus.FAILED, success=False, start_site=SHOPIFY),
        _doc(
            status=BrowserSessionStatus.FAILED,
            success=False,
            failure=BrowserRunFailure.GOAL_NOT_ACHIEVED,
            start_site=SHOPIFY,
        ),
    ],
    ids=["no-run-yet", "user-answered-and-it-succeeded", "unknown-failure", "goal-not-achieved"],
)
async def test_a_site_whose_last_run_did_not_stop_waiting_on_the_user_is_free(
    monkeypatch: pytest.MonkeyPatch, last: BrowserTaskDocument | None
) -> None:
    _world(monkeypatch, last)

    assert await site_waiting_on_user("u1", SHOPIFY_ORDER) is None


@pytest.mark.unit
async def test_record_browser_task_keeps_why_it_failed_and_the_site_it_started_on(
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
            start_url="https://www.Shopify.com/admin",
        ),
        _result(status=BrowserSessionStatus.FAILED, success=False),
        actions=3,
        failure=BrowserRunFailure.HANDOFF_TIMEOUT,
    )

    saved = mock_create.await_args.args[0]
    assert saved.failure is BrowserRunFailure.HANDOFF_TIMEOUT
    assert saved.start_site == "shopify.com"
