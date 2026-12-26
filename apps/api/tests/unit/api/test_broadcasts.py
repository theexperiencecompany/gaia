"""The routes Mailroom runs broadcasts through, and that nobody else can tell they exist."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import NamedTuple
from unittest.mock import AsyncMock, call, patch

from httpx import AsyncClient, Response
import pytest

from app.config.settings import settings
from app.constants.broadcasts import AudiencePlan, BroadcastStatus
from app.db.repositories.errors import AlreadyExistsError
from app.models.broadcast_models import (
    AudienceCount,
    AudienceDocument,
    AudienceRule,
    AudienceUpdate,
    BroadcastCreate,
    BroadcastDetail,
    BroadcastSend,
    BroadcastSummary,
    BroadcastUpdate,
)

ENDPOINT = "app.api.v1.endpoints.broadcasts"
TOKEN = "mailroom-token"  # pragma: allowlist secret
AUDIENCE = AudienceDocument(
    id="6812f0b3c9a14e2b7d5a91cc", name="Paying", rule=AudienceRule(plan=AudiencePlan.PAYING)
)
NOW = datetime(2026, 12, 25, 9, tzinfo=UTC)
DETAIL = BroadcastDetail(
    id="6812f0b3c9a14e2b7d5a91cd",
    key="december_news_5a91cd",
    name="December news",
    subject="What's new",
    audience_id=AUDIENCE.id,
    status=BroadcastStatus.DRAFT,
    per_day=500,
    waiting=0,
    owed=0,
    skipped=0,
    created_at=NOW,
    updated_at=NOW,
    started_at=None,
    finished_at=None,
    html="<p>Hi</p>",
    source=None,
)
ONE = f"/broadcasts/{DETAIL.id}"
SEND = {"people": 12, "updated_at": NOW.isoformat()}
APPROVED = BroadcastSend(people=12, updated_at=NOW)


@pytest.fixture(autouse=True)
def mailroom(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "MAILROOM_TOKEN", TOKEN)


@pytest.fixture
def drafts() -> Iterator[AsyncMock]:
    with patch(f"{ENDPOINT}.drafts", new=AsyncMock()) as service:
        yield service


@pytest.fixture
def audiences() -> Iterator[AsyncMock]:
    with patch(f"{ENDPOINT}.audience_repository", new=AsyncMock()) as repository:
        yield repository


async def ask(
    client: AsyncClient, method: str, path: str, body: object = None, token: str | None = TOKEN
) -> Response:
    headers = {"X-Mailroom-Token": token} if token is not None else {}
    return await client.request(method, f"/api/v1{path}", json=body, headers=headers)


@pytest.mark.parametrize(
    ("expected", "presented"),
    [(TOKEN, None), (TOKEN, "wrong"), (TOKEN, ""), (None, ""), (None, TOKEN), ("", "")],
)
async def test_without_the_right_key_there_is_nothing_here(
    client: AsyncClient,
    drafts: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
    expected: str | None,
    presented: str | None,
) -> None:
    monkeypatch.setattr(settings, "MAILROOM_TOKEN", expected)

    reply = await ask(client, "GET", ONE, token=presented)

    assert (reply.status_code, reply.json()["message"]) == (404, "Not Found")
    drafts.get_broadcast.assert_not_awaited()


class Route(NamedTuple):
    """One route, and the service call it must make."""

    method: str
    path: str
    body: object
    action: str
    expected: object


@pytest.mark.parametrize(
    "route",
    [
        Route(
            "POST",
            "/broadcasts",
            {"name": "News"},
            "create_broadcast",
            call(BroadcastCreate(name="News")),
        ),
        Route("GET", ONE, None, "get_broadcast", call(DETAIL.id)),
        Route(
            "PUT",
            ONE,
            {"per_day": 20},
            "change_broadcast",
            call(DETAIL.id, BroadcastUpdate(per_day=20)),
        ),
        Route("POST", f"{ONE}/send", SEND, "start_broadcast", call(DETAIL.id, APPROVED)),
        Route(
            "POST", f"{ONE}/pause", None, "move_broadcast", call(DETAIL.id, BroadcastStatus.PAUSED)
        ),
        Route(
            "POST",
            f"{ONE}/resume",
            None,
            "move_broadcast",
            call(DETAIL.id, BroadcastStatus.SENDING),
        ),
        Route(
            "POST",
            f"{ONE}/cancel",
            None,
            "move_broadcast",
            call(DETAIL.id, BroadcastStatus.CANCELLED),
        ),
    ],
    ids=lambda route: f"{route.method} {route.path.rpartition('/')[2]}",
)
async def test_each_route_does_its_one_thing(
    client: AsyncClient, drafts: AsyncMock, route: Route
) -> None:
    getattr(drafts, route.action).return_value = DETAIL

    reply = await ask(client, route.method, route.path, route.body)

    assert reply.status_code == (201 if route.action == "create_broadcast" else 200)
    assert (reply.json()["id"], reply.json()["html"]) == (DETAIL.id, DETAIL.html)
    assert getattr(drafts, route.action).await_args_list == [route.expected]


async def test_the_list_leaves_out_what_each_one_says(client: AsyncClient) -> None:
    summary = BroadcastSummary.model_validate(DETAIL.model_dump())
    with patch(f"{ENDPOINT}.broadcast_repository", new=AsyncMock()) as broadcasts:
        broadcasts.list_newest.return_value = [summary]
        reply = await ask(client, "GET", "/broadcasts")

    [shown] = reply.json()
    assert shown == summary.model_dump(mode="json")


@pytest.mark.parametrize(
    ("path", "action", "event"),
    [
        ("send", "start_broadcast", "broadcast_started"),
        ("cancel", "move_broadcast", "broadcast_stopped"),
    ],
)
async def test_starting_or_stopping_one_is_on_the_audit_record(
    client: AsyncClient, drafts: AsyncMock, path: str, action: str, event: str
) -> None:
    getattr(drafts, action).return_value = DETAIL.model_copy(update={"waiting": 12})

    with patch(f"{ENDPOINT}.log") as log:
        await ask(client, "POST", f"{ONE}/{path}", SEND)

    log.audit.assert_called_once_with(event, actor="mailroom", broadcast=DETAIL.key, people=12)


async def test_a_test_says_who_it_went_to_and_a_deleted_draft_says_nothing(
    client: AsyncClient, drafts: AsyncMock
) -> None:
    drafts.test_broadcast.return_value = ["founder@example.com"]

    tested = await ask(client, "POST", f"{ONE}/test")
    deleted = await ask(client, "DELETE", ONE)

    assert tested.json() == ["founder@example.com"]
    assert (deleted.status_code, deleted.content) == (204, b"")
    drafts.test_broadcast.assert_awaited_once_with(DETAIL.id)
    drafts.delete_broadcast.assert_awaited_once_with(DETAIL.id)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/broadcasts", {"name": "  "}),
        ("/broadcasts", {"name": "News", "html": "<p>No way out</p>"}),
        ("/broadcasts", {"name": "News", "per_day": 1501}),
        ("/broadcasts", {"name": "N" * 51}),
        ("/broadcasts", {"name": "News", "html": "{{unsubscribe_url}}".ljust(100_001)}),
        ("/broadcasts", {"name": "News", "status": "sending"}),
        (f"{ONE}/send", {**SEND, "people": 0}),
        (f"{ONE}/send", {"people": 12}),
        ("/audiences", {"name": "Old", "rule": {"unused_for_days": 0}}),
        ("/audiences", {"name": "Old", "rule": {"country": "IN"}}),
    ],
)
async def test_a_request_that_makes_no_sense_is_refused(
    client: AsyncClient, drafts: AsyncMock, audiences: AsyncMock, path: str, body: object
) -> None:
    assert (await ask(client, "POST", path, body)).status_code == 422


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ({}, "name a part to change"),
        ({"name": None}, "leave a part out to keep it as it is"),
        ({"subject": None}, "leave a part out to keep it as it is"),
        ({"html": None}, "leave a part out to keep it as it is"),
        ({"per_day": None}, "leave a part out to keep it as it is"),
    ],
)
async def test_a_change_that_changes_nothing_or_empties_a_part_is_refused(
    client: AsyncClient, drafts: AsyncMock, body: object, why: str
) -> None:
    reply = await ask(client, "PUT", ONE, body)

    assert reply.status_code == 422
    assert f'"Value error, {why}"' in reply.text
    drafts.change_broadcast.assert_not_awaited()


async def test_a_draft_can_be_left_without_an_audience(
    client: AsyncClient, drafts: AsyncMock
) -> None:
    drafts.change_broadcast.return_value = DETAIL

    assert (await ask(client, "PUT", ONE, {"audience_id": None})).status_code == 200

    drafts.change_broadcast.assert_awaited_once_with(DETAIL.id, BroadcastUpdate(audience_id=None))


async def test_an_email_nobody_could_leave_is_refused_in_words(
    client: AsyncClient, drafts: AsyncMock
) -> None:
    reply = await ask(client, "POST", "/broadcasts", {"name": "News", "html": "<p>Stay</p>"})

    assert '"Value error, the email must hold {{unsubscribe_url}}"' in reply.text
    drafts.create_broadcast.assert_not_awaited()


async def test_audiences_are_listed_counted_saved_changed_and_deleted(
    client: AsyncClient, audiences: AsyncMock
) -> None:
    counted = AudienceCount(people=14, turned_off=1, long_unseen=0)
    audiences.list_by_name.return_value = [AUDIENCE]
    audiences.count_people.return_value = counted
    audiences.create.return_value = audiences.update.return_value = AUDIENCE
    audiences.delete.return_value = True
    body = {"name": "Paying", "rule": {"plan": "paying"}}

    listed = await ask(client, "GET", "/audiences")
    count = await ask(client, "POST", "/audiences/count", {"plan": "paying"})
    made = await ask(client, "POST", "/audiences", body)
    changed = await ask(client, "PUT", f"/audiences/{AUDIENCE.id}", body)
    deleted = await ask(client, "DELETE", f"/audiences/{AUDIENCE.id}")

    assert [each["name"] for each in listed.json()] == ["Paying"]
    assert count.json() == counted.model_dump()
    assert (made.status_code, made.json()["id"]) == (201, AUDIENCE.id)
    assert (changed.status_code, changed.json()["rule"]["plan"]) == (200, "paying")
    assert deleted.status_code == 204
    audiences.count_people.assert_awaited_once_with(AUDIENCE.rule)
    [created] = audiences.create.await_args_list[0].args
    assert (created.name, created.rule) == ("Paying", AUDIENCE.rule)
    audiences.update.assert_awaited_once_with(
        AUDIENCE.id, AudienceUpdate(name="Paying", rule=AUDIENCE.rule)
    )
    audiences.delete.assert_awaited_once_with(AUDIENCE.id)


@pytest.mark.parametrize(
    ("method", "path"), [("POST", "/audiences"), ("PUT", f"/audiences/{AUDIENCE.id}")]
)
async def test_a_name_in_use_is_refused_in_words(
    client: AsyncClient, audiences: AsyncMock, method: str, path: str
) -> None:
    audiences.create.side_effect = audiences.update.side_effect = AlreadyExistsError("audiences")

    reply = await ask(client, method, path, {"name": "Paying", "rule": {}})

    assert reply.status_code == 409
    assert reply.json()["message"] == "Another audience is already called Paying."
    assert reply.json()["code"] == "audience_name_taken"


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_an_audience_that_is_gone_is_a_404(
    client: AsyncClient, audiences: AsyncMock, method: str
) -> None:
    audiences.update.return_value = None
    audiences.delete.return_value = False
    body = {"name": "Paying", "rule": {}} if method == "PUT" else None

    reply = await ask(client, method, f"/audiences/{AUDIENCE.id}", body)

    assert reply.status_code == 404
    assert (reply.json()["message"], reply.json()["code"]) == (
        "No such audience.",
        "audience_not_found",
    )
