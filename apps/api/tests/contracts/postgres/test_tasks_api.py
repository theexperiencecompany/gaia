"""The addresses the tasks page and Explore call, from the request to what is stored and answered."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

from httpx import AsyncClient
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.conftest import FAKE_USER
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

from app.api.v1.dependencies.oauth_dependencies import get_user_timezone_from_preferences
from app.api.v1.endpoints import task_templates, tasks
from app.config.settings import settings
from app.constants.public_pages import PublicPageDomain
from app.constants.task_work import TaskCompleter
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_templates import task_template_repository
from app.db.repositories.tasks import task_repository
from app.models.agent_config import AgentConfigurableView
from app.models.task_ask_models import AskDraft, KeptAsk
from app.models.task_models import TaskUpdate
from app.schemas.tasks import TaskCreateRequest
from app.services.briefing.schedule import set_briefing_schedule
from app.services.question_service import ask_question
from app.services.system_workflows.provisioner import provision_briefing_tasks
from app.services.tasks import templates, writing
from app.services.tasks.jobs.mail_thread import sending
from app.services.tasks.jobs.mail_thread.standing import DraftStanding
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskPublished, TaskUnpublished, TemplateCopied

ME, OTHER = FAKE_USER.user_id, "6812f0b3c9a14e2b7d5a9b02"
DAILY = {"kind": "schedule", "cron": "0 9 * * *"}
Json = dict[str, Any]


class Page:
    """The tasks page as the web app talks to it."""

    def __init__(self, client: AsyncClient) -> None:
        self._client = client

    async def ask(self, method: str, path: str, status: int = 200, **sent: Any) -> Any:
        answer = await self._client.request(method, f"/api/v1{path}", **sent)
        assert answer.status_code == status, answer.text
        return answer.json() if answer.content else None

    async def make(self, **fields: object) -> Json:
        return await self.ask("POST", "/tasks", 201, json={"title": "Task", **fields})


@pytest.fixture
async def page(
    pg_engine: AsyncEngine, make_user: MakeUser, client: AsyncClient, test_app: Any
) -> Page:
    for user in (ME, OTHER):
        await make_user(user)
    test_app.dependency_overrides[get_user_timezone_from_preferences] = lambda: "Asia/Kolkata"
    return Page(client)


@pytest.fixture(autouse=True)
def queued() -> Iterator[AsyncMock]:
    """Collect the runs handed to a worker."""
    with patch.object(tasks, "enqueue_run", AsyncMock()) as enqueue:
        yield enqueue


async def test_a_to_do_from_making_it_to_deleting_it(page: Page) -> None:
    made = await page.make(due={"on": "2027-01-05", "time": "09:00"}, checklist=["Milk"])
    path = f"/tasks/{made['id']}"
    # The time is theirs: 9:00 in Kolkata.
    assert made["due_at"] == "2027-01-05T03:30:00Z"
    (milk,) = made["checklist"]

    renamed = await page.ask("PATCH", path, json={"title": "Shop"})
    assert (renamed["title"], renamed["due_on"]) == ("Shop", "2027-01-05")
    longer = await page.ask("POST", f"{path}/checklist", 201, json={"title": "Bread"})
    bread = longer["checklist"][1]
    ticked = await page.ask("PATCH", f"{path}/checklist/{bread['id']}", json={"completed": True})
    assert [(line["title"], line["completed"]) for line in ticked["checklist"]] == [
        ("Milk", False),
        ("Bread", True),
    ]
    shorter = await page.ask("DELETE", f"{path}/checklist/{milk['id']}")
    assert [line["title"] for line in shorter["checklist"]] == ["Bread"]
    assert (await page.ask("GET", path)) == shorter

    assert (await page.ask("PATCH", path, json={"is_done": True}))["state"] == "done"
    assert await page.ask("DELETE", path, 204) is None
    await page.ask("GET", path, 404)


async def test_the_list_shows_what_is_open_and_pages_back_through_what_is_done(
    page: Page, pg_engine: AsyncEngine
) -> None:
    open_one, *done = [await page.make(title=title) for title in ("Rent", "Old bills", "Older")]
    for days, task in enumerate(done, start=3):
        await page.ask("PATCH", f"/tasks/{task['id']}", json={"is_done": True})
        async with pg_engine.begin() as connection:
            await connection.execute(
                text("UPDATE tasks SET completed_at = :then WHERE id = :id"),
                {"then": datetime.now(UTC) - timedelta(days=days), "id": task["id"]},
            )

    async def titles(**asked: object) -> list[str]:
        return [task["title"] for task in (await page.ask("GET", "/tasks", params=asked))["tasks"]]

    assert await titles() == [open_one["title"]]
    assert await titles(search="BILLS") == ["Old bills"]
    assert await titles(include_done=True) == ["Rent", "Old bills", "Older"]
    before = (datetime.now(UTC) - timedelta(days=3, hours=12)).isoformat()
    assert await titles(done_before=before) == ["Older"]


async def test_when_a_task_starts_can_be_added_changed_and_taken_off(page: Page) -> None:
    path = f"/tasks/{(await page.make(assignee='gaia'))['id']}/triggers"
    (added,) = (await page.ask("POST", path, 201, json=DAILY))["triggers"]
    # 9:00 where they are, not where the server is.
    assert added["next_fire_at"].endswith("T03:30:00Z")
    (changed,) = (
        await page.ask("PUT", f"{path}/{added['id']}", json={**DAILY, "cron": "0 7 * * *"})
    )["triggers"]
    assert (changed["id"], changed["cron"]) == (added["id"], "0 7 * * *")
    assert changed["next_fire_at"].endswith("T01:30:00Z")
    assert (await page.ask("DELETE", f"{path}/{added['id']}"))["triggers"] == []


async def test_a_tasks_own_link_is_shown_and_answers(page: Page) -> None:
    signed = {"kind": "webhook", "signing": "stripe", "secret": "whsec_12345"}
    task = await page.make(assignee="gaia", triggers=[{"kind": "webhook"}, signed, DAILY])
    links = [trigger["webhook_url"] for trigger in task["triggers"]]
    assert "whsec_12345" not in str(task)
    assert links[2] is None
    for link, status in ((links[0], 202), (links[1], 401)):
        assert link.startswith(settings.HOST)
        await page.ask("POST", link.split("/api/v1")[1], status, json={"id": "evt_1"})


@pytest.mark.parametrize("starts_now", [True, False])
async def test_a_task_runs_when_it_is_told_to_and_its_runs_are_listed(
    page: Page, queued: AsyncMock, starts_now: bool
) -> None:
    task = await page.make(assignee="gaia", starts_now=starts_now)
    assert queued.await_count == starts_now
    if not starts_now:
        assert task["state"] != "running"
        task = await page.ask("POST", f"/tasks/{task['id']}/runs", 201)
    assert task["state"] == "running"
    # Handed over to start now, it is a one-off that ends; one with no start waits to be asked again.
    assert [each["kind"] for each in task["triggers"]] == (["at"] if starts_now else [])
    (run,) = (await page.ask("GET", f"/tasks/{task['id']}/runs"))["runs"]
    queued.assert_awaited_once_with(run["id"])
    before = {"before": run["started_at"]}
    assert (await page.ask("GET", f"/tasks/{task['id']}/runs", params=before))["runs"] == []


async def test_a_question_is_answered_and_its_chat_opened_from_the_page(page: Page) -> None:
    task = await page.make(assignee="gaia")
    path = f"/tasks/{task['id']}"
    chat = await page.ask("POST", f"{path}/conversation")
    assert await page.ask("POST", f"{path}/conversation") == chat
    await ask_question(
        AgentConfigurableView(
            execution_mode="background",
            task_run_id="run",
            active_task_id=task["id"],
            conversation_id=chat["conversation_id"],
            user_id=ME,
        ),
        ME,
        "Window or aisle?",
        about="the seat",
        choices=("Window", "Aisle"),
    )
    assert (await page.ask("GET", path))["ask"]["prompt"] == "Window or aisle?"
    assert (await page.ask("POST", f"{path}/answer", json={"text": "Aisle"}))["ask"] is None
    assert (await page.ask("DELETE", f"{path}/answer"))["ask"]["prompt"] == "Window or aisle?"
    await page.ask("DELETE", f"{path}/answer", 409)


async def test_a_sentence_is_read_as_a_watch_on_their_clock(page: Page) -> None:
    read = AsyncMock(return_value={"question": "Which flight?"})
    with patch.object(tasks, "read_sentence", read):
        sent = {"sentence": "tell me when it lands", "url": None}
        assert (await page.ask("POST", "/tasks/watch", json=sent))["question"] == "Which flight?"
    assert read.await_args is not None
    user_id, asked, timezone = read.await_args.args
    assert (user_id, asked.sentence, timezone) == (ME, sent["sentence"], "Asia/Kolkata")


async def test_what_only_some_tasks_can_do_is_refused_in_words(page: Page) -> None:
    path = f"/tasks/{(await page.make())['id']}"
    put_back = await page.ask("POST", f"{path}/reset", 422)
    assert "Only a task GAIA set up can be put back" in str(put_back)
    snoozed = await page.ask("POST", f"{path}/snooze", 404, json={"notification_id": "gone"})
    assert "can't be snoozed" in str(snoozed)


async def test_nothing_is_kept_for_a_brief_they_switched_off(page: Page) -> None:
    stored = (await briefing_state_repository.state_for(ME)).schedule
    off = stored.model_copy(update={"daily": stored.daily.model_copy(update={"enabled": False})})
    await provision_briefing_tasks(ME)
    await set_briefing_schedule(ME, off, "settings")
    task = await page.make(assignee="gaia")
    briefly = {"title": "x", "assignee": "gaia", "delivery": "brief"}
    for method, path, sent in (
        ("POST", "/tasks", briefly),
        ("PATCH", f"/tasks/{task['id']}", {"delivery": "brief"}),
    ):
        assert "brief" in str(await page.ask(method, path, 409, json=sent))
    assert [each["title"] for each in (await page.ask("GET", "/tasks"))["tasks"]] == ["Task"]


async def test_nobody_elses_task_can_be_opened_or_touched(page: Page) -> None:
    theirs = await writing.create_task(
        OTHER, TaskCreateRequest.model_validate({"title": "x", "assignee": "gaia"}), "UTC"
    )
    path = f"/tasks/{theirs.id}"
    for method, address, sent in (
        ("GET", path, None),
        ("PATCH", path, {"title": "Mine"}),
        ("DELETE", path, None),
        ("POST", f"{path}/snooze", {"notification_id": "n"}),
        ("POST", f"{path}/runs", None),
        ("GET", f"{path}/runs", None),
        ("POST", f"{path}/answer", {"text": "yes"}),
        ("POST", f"{path}/conversation", None),
        ("POST", f"{path}/reset", None),
        ("POST", f"{path}/triggers", DAILY),
        ("PUT", f"{path}/triggers/t", DAILY),
        ("DELETE", f"{path}/triggers/t", None),
        ("POST", f"{path}/checklist", {"title": "x"}),
        ("PATCH", f"{path}/checklist/l", {"completed": True}),
        ("DELETE", f"{path}/checklist/l", None),
        ("PUT", f"{path}/template", None),
        ("DELETE", f"{path}/template", None),
    ):
        await page.ask(method, address, 404, json=sent)
    assert (await page.ask("GET", "/tasks"))["tasks"] == []


# ---- Explore ----


@pytest.fixture
def counted() -> Iterator[MagicMock]:
    with (
        patch.object(task_templates, "capture", MagicMock()) as capture,
        patch.object(task_templates, "invalidate_public_pages", AsyncMock()) as invalidate,
    ):
        capture.invalidated = invalidate
        yield capture


async def _published(page: Page, **fields: object) -> Json:
    task = await page.make(
        **{"assignee": "gaia", "body": "Sum up\n\nmy inbox", "triggers": [DAILY], **fields}
    )
    return await page.ask("PUT", f"/tasks/{task['id']}/template")


async def test_a_task_is_shared_copied_and_taken_back(page: Page, counted: MagicMock) -> None:
    template = await _published(
        page,
        title="Morning mail",
        app_ids=["slack", "gmail"],
        delivery="silent",
        icon="MailIcon",
        icon_color="#eebe0c",
    )
    assert counted.call_args.args == (UserId(ME), TaskPublished())
    assert counted.invalidated.await_args.args == (PublicPageDomain.WORKFLOWS,)
    assert (template["summary"], template["body"]) == ("Sum up my inbox", "Sum up\n\nmy inbox")
    assert template["trigger"] == {"kind": "schedule", "cron": "0 9 * * *", "trigger_name": None}
    assert [app["id"] for app in template["apps"]] == ["slack", "gmail"]
    assert template["author"] == {"name": "", "picture": None}
    assert template["slug"] == f"morning-mail-{template['id'][-8:]}"
    assert not template["is_featured"]
    for reference in (template["id"], template["slug"]):
        assert await page.ask("GET", f"/task-templates/{reference}") == template
    assert (await page.ask("GET", "/task-templates")) == {"templates": [template], "total": 1}

    copy = await page.ask("POST", f"/task-templates/{template['slug']}/copy", 201)
    assert counted.call_args.args == (UserId(ME), TemplateCopied())
    assert copy["id"] != template["id"]
    assert (copy["title"], copy["body"], copy["assignee"]) == (
        "Morning mail",
        template["body"],
        "gaia",
    )
    assert (copy["delivery"], copy["icon"], copy["icon_color"]) == ("silent", "MailIcon", "#eebe0c")
    assert (copy["origin"], [app["integration_id"] for app in copy["apps"]]) == (
        "template",
        ["slack", "gmail"],
    )
    # On the clock of whoever copies it.
    assert copy["triggers"][0]["next_fire_at"].endswith("T03:30:00Z")

    counted.invalidated.reset_mock()
    await page.ask("DELETE", f"/tasks/{template['id']}/template", 204)
    assert counted.call_args.args == (UserId(ME), TaskUnpublished())
    counted.invalidated.assert_awaited_once_with(PublicPageDomain.WORKFLOWS)
    await page.ask("GET", f"/task-templates/{template['id']}", 404)
    await page.ask("DELETE", f"/tasks/{template['id']}/template", 404)
    await page.ask("POST", "/task-templates/gone/copy", 404)
    assert (await page.ask("GET", f"/tasks/{copy['id']}"))["title"] == "Morning mail"


@pytest.mark.usefixtures("counted")
async def test_sharing_again_brings_the_copy_up_to_date_at_the_same_address(page: Page) -> None:
    first = await _published(page, title="Morning mail", app_ids=["gmail"], triggers=[])
    assert (first["trigger"], [app["id"] for app in first["apps"]]) == (None, ["gmail"])
    path = f"/tasks/{first['id']}"
    changes = {"title": "Evening mail", "body": "x" * 500, "app_ids": []}
    await page.ask("PATCH", path, json=changes)
    again = await page.ask("PUT", f"{path}/template")
    assert (again["slug"], again["title"], again["apps"]) == (first["slug"], "Evening mail", [])
    assert again["summary"] == f"{'x' * 200}…"
    assert again["published_at"] > first["published_at"]
    assert await page.ask("GET", f"/task-templates/{first['id']}") == again


@pytest.mark.usefixtures("counted")
@pytest.mark.parametrize(
    ("task", "why"),
    [
        ({"assignee": "user"}, "Only a task GAIA does can be published"),
        ({"assignee": "gaia"}, "Say what GAIA should do before publishing it"),
    ],
)
async def test_what_has_nothing_to_copy_is_not_shared(page: Page, task: Json, why: str) -> None:
    made = await page.make(**task)
    refused = await page.ask("PUT", f"/tasks/{made['id']}/template", 422)
    assert refused["message"] == why


@pytest.mark.usefixtures("counted")
async def test_taking_one_down_leaves_the_others_and_each_keeps_its_own_apps(page: Page) -> None:
    kept = await _published(page, title="Morning mail", app_ids=["slack", "gmail"])
    gone = await _published(page, title="Evening mail", app_ids=["gmail", "slack"])
    named = {each["id"]: [app["id"] for app in each["apps"]] for each in (kept, gone)}
    assert named == {kept["id"]: ["slack", "gmail"], gone["id"]: ["gmail", "slack"]}

    await page.ask("DELETE", f"/tasks/{gone['id']}/template", 204)

    assert (await page.ask("GET", "/task-templates")) == {"templates": [kept], "total": 1}


@pytest.mark.usefixtures("counted")
async def test_a_template_shows_the_name_and_face_of_who_made_it(
    page: Page, pg_engine: AsyncEngine
) -> None:
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE users SET name = 'Ana', picture = 'https://pics.test/ana' WHERE id = :me"),
            {"me": ME},
        )

    template = await _published(page, title="Morning mail")

    assert template["author"] == {"name": "Ana", "picture": "https://pics.test/ana"}


@pytest.mark.usefixtures("counted")
async def test_a_template_that_uses_no_app_is_copied_too(page: Page) -> None:
    template = await _published(page, title="Water the plants")

    copy = await page.ask("POST", f"/task-templates/{template['id']}/copy", 201)

    assert (copy["title"], copy["apps"]) == ("Water the plants", [])


@pytest.mark.usefixtures("counted")
async def test_a_template_is_its_makers_alone_to_change_or_take_down(page: Page) -> None:
    template = await _published(page, title="Morning mail")

    for attempt in (
        templates.publish(OTHER, template["id"]),
        templates.unpublish(OTHER, template["id"]),
    ):
        with pytest.raises(AppError) as refused:
            await attempt
        assert refused.value.status_code == 404
        assert template["id"] in str(refused.value.meta)
    with pytest.raises(AppError, match="That template doesn't exist") as unknown:
        await templates.get_template("nowhere")
    assert unknown.value.meta == {"reference": "nowhere"}
    # Their own page of that task never says it is published, for it is not theirs.
    assert await task_template_repository.published_by(OTHER, template["id"]) is None

    assert await page.ask("GET", f"/task-templates/{template['id']}") == template


@pytest.mark.usefixtures("counted")
async def test_a_copy_names_the_apps_anyone_can_connect_and_those_it_listens_to(
    page: Page, make_integration: MakeIntegration, pg_engine: AsyncEngine
) -> None:
    own_server = "custom_scholar_1"
    await make_integration(own_server)
    task = await page.make(
        assignee="gaia", body="Read it", app_ids=[own_server], triggers=[{"kind": "webhook"}]
    )
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, trigger_name,"
                " integration_id, resolution) VALUES ('heard', :task, :me, 'event', 'user',"
                " 'gmail_new_message', 'gmail', 'account')"
            ),
            {"task": task["id"], "me": ME},
        )

    shared = await page.ask("PUT", f"/tasks/{task['id']}/template")

    assert shared["apps"] == [{"id": "gmail", "name": "Gmail"}]


@pytest.mark.usefixtures("counted")
async def test_a_copy_never_carries_whose_link_or_page_started_it(
    page: Page, pg_engine: AsyncEngine
) -> None:
    link = await _published(page, triggers=[{"kind": "webhook"}])
    assert link["trigger"] is None
    task = await page.make(assignee="gaia", body="Read it", triggers=[{"kind": "webhook"}])
    async with pg_engine.begin() as connection:
        for trigger_id, set_by, name in (
            ("gaias", "gaia", "slack_new_message"),
            ("theirs", "user", "gmail_new_message"),
        ):
            await connection.execute(
                text(
                    "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, trigger_name,"
                    " resolution, config) VALUES (:id, :task, :me, 'event', :by, :name,"
                    " 'account', '{\"channel\": \"C042\"}')"
                ),
                {"id": trigger_id, "task": task["id"], "me": ME, "by": set_by, "name": name},
            )
    shared = await page.ask("PUT", f"/tasks/{task['id']}/template")
    assert shared["trigger"] == {
        "kind": "event",
        "trigger_name": "gmail_new_message",
        "cron": None,
    }
    assert "C042" not in str(shared)


@pytest.mark.usefixtures("counted")
async def test_explore_shows_gaias_own_first_and_narrows_to_what_is_asked(
    page: Page, pg_engine: AsyncEngine
) -> None:
    older = await _published(page, title="Older", app_ids=["gmail"])
    newer = await _published(page, title="Newer", app_ids=["slack"])
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO task_templates (id, title, summary, body, is_featured, published_at)"
                " VALUES ('own', 'GAIA''s own', 's', 'b', true, :then)"
            ),
            {"then": datetime.combine(date(2026, 1, 1), datetime.min.time(), tzinfo=UTC)},
        )

    async def listed(**asked: object) -> tuple[list[str], int]:
        found = await page.ask("GET", "/task-templates", params=asked)
        return [template["title"] for template in found["templates"]], found["total"]

    own = "GAIA's own"
    assert await listed() == ([own, newer["title"], older["title"]], 3)
    assert await listed(limit=1, offset=1) == (["Newer"], 3)
    assert await listed(is_featured=True) == ([own], 1)
    assert await listed(is_featured=False) == (["Newer", "Older"], 2)
    assert await listed(integration_id="gmail") == (["Older"], 1)
    template = await page.ask("GET", "/task-templates/own")
    assert (template["slug"], template["author"], template["is_featured"]) == ("own", None, True)


MAIL = AskDraft(to_name="Dana Whitlock", call_name="Dana", to=["d@x.co"], subject="Hi", body="Yes")


async def _asking(page: Page, **ask: object) -> str:
    """Make a task of GAIA's with something ready for the user, and return where it is."""
    made = await page.make(assignee="gaia")
    said = {"happened": "Dana wrote.", "question": "Say yes?", **ask}
    await task_ask_repository.keep(
        KeptAsk.model_validate({"user_id": ME, "task_id": made["id"], **said})
    )
    return f"/tasks/{made['id']}"


async def test_a_mail_is_said_yes_to_taken_back_and_left_for_tomorrow(page: Page) -> None:
    path = await _asking(page, draft=MAIL)
    assert (await page.ask("GET", path))["ask"]["prompt"] == "Say yes?"
    ours = AsyncMock(return_value=DraftStanding.OURS)
    with patch.object(sending, "_standing_of", ours):
        held = await page.ask("POST", f"{path}/ask/send", json={"words": "Yes, on Friday."})
    assert held["ask"] is None
    back = await page.ask("DELETE", f"{path}/ask/send")
    assert back["ask"]["draft"]["body"] == "Yes, on Friday."
    assert (await page.ask("POST", f"{path}/ask/tomorrow"))["ask"] is None
    kept = await task_ask_repository.get(path.rsplit("/", 1)[1], user_id=ME)
    assert kept is not None and kept.remind_at is not None
    assert kept.remind_at.astimezone(ZoneInfo("Asia/Kolkata")).hour == 8


async def test_what_a_finished_task_made_is_put_away_once_read(page: Page) -> None:
    path = await _asking(page, question="Take a look?", result="It is $19.")
    task_id = path.rsplit("/", 1)[1]
    await task_repository.update(
        task_id,
        user_id=ME,
        update=TaskUpdate(completed_at=datetime.now(UTC), completed_by=TaskCompleter.GAIA),
    )
    assert (await page.ask("GET", path))["ask"]["result"] == "It is $19."
    assert (await page.ask("POST", f"{path}/ask/read"))["ask"] is None
    assert await task_ask_repository.get(task_id, user_id=ME) is None


async def test_nothing_waits_on_a_task_that_asked_nothing(page: Page) -> None:
    path = f"/tasks/{(await page.make(assignee='gaia'))['id']}"
    await page.ask("POST", f"{path}/ask/send", 409, json={})
    await page.ask("DELETE", f"{path}/ask/send", 409)
    await page.ask("POST", f"{path}/ask/tomorrow", 409)


async def test_nobody_answers_what_somebody_elses_task_asks(page: Page) -> None:
    theirs = await writing.create_task(
        OTHER, TaskCreateRequest.model_validate({"title": "x", "assignee": "gaia"}), "UTC"
    )
    said = {"user_id": OTHER, "task_id": theirs.id, "happened": "Dana wrote.", "question": "Yes?"}
    path = f"/tasks/{theirs.id}/ask"
    for ready in (
        {"draft": MAIL, "send_at": datetime.now(UTC) + timedelta(hours=1)},
        {"result": "$19"},
    ):
        await task_ask_repository.delete(theirs.id, user_id=OTHER)
        await task_ask_repository.keep(KeptAsk.model_validate({**said, **ready}))
        before = await task_ask_repository.get(theirs.id, user_id=OTHER)
        with patch.object(sending, "_standing_of", AsyncMock(return_value=DraftStanding.OURS)):
            await page.ask("POST", f"{path}/send", 404, json={})
        await page.ask("DELETE", f"{path}/send", 409)
        await page.ask("POST", f"{path}/tomorrow", 409)
        await page.ask("POST", f"{path}/read", 404)
        assert await task_ask_repository.get(theirs.id, user_id=OTHER) == before


@pytest.mark.parametrize(
    ("method", "path", "acts", "sent", "logged"),
    [
        (
            "POST",
            "send",
            (sending, "say_yes"),
            {"words": "Hi"},
            {"operation": "send", "is_reworded": True},
        ),
        ("POST", "send", (sending, "say_yes"), {}, {"operation": "send", "is_reworded": False}),
        ("DELETE", "send", (sending, "take_back"), None, {"operation": "take_back"}),
        ("POST", "tomorrow", (sending, "put_off"), None, {"operation": "put_off"}),
        ("POST", "read", (writing, "mark_read"), None, {"operation": "mark_read"}),
    ],
)
async def test_an_answer_is_given_for_whoever_is_signed_in_and_logged_by_name(
    page: Page, method: str, path: str, acts: tuple[Any, str], sent: Json | None, logged: Json
) -> None:
    task_id = (await page.make(assignee="gaia"))["id"]
    with (
        patch.object(*acts, AsyncMock()) as act,
        patch.object(tasks.reading, "get_task", wraps=tasks.reading.get_task) as get,
        patch.object(tasks, "log") as log,
    ):
        await page.ask(method, f"/tasks/{task_id}/ask/{path}", json=sent)
    assert act.await_args is not None
    assert act.await_args.args[:2] == (ME, task_id)
    get.assert_called_once_with(ME, task_id)
    log.set.assert_called_once_with(user={"id": ME}, user_task={"id": task_id, **logged})
    if path == "tomorrow":
        assert act.await_args.args[3].tzinfo is UTC
