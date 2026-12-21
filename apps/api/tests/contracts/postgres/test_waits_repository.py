"""WaitsRepository on real Postgres: waiters kept until the user does what GAIA asked, leased to one resume."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import uuid

import pytest
from sqlalchemy import column, delete, insert, table, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation
import time_machine

from app.constants.waits import (
    ASK_CLAIM_LEASE,
    ASK_TTL,
    QUESTION_TTL,
    RESUME_WAITER_LEASE,
    AskAnnouncement,
    WaitCondition,
    WaiterKind,
)
from app.db.repositories.waits import WaitsRepository
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from shared.py.ids import new_object_id

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
TODO_1 = "6812f0b3c9a14e2b7d5a9201"
TODO_2 = "6812f0b3c9a14e2b7d5a9202"
WF_1 = "6812f0b3c9a14e2b7d5a9211"
OTHERS_TODO = "6812f0b3c9a14e2b7d5a9221"
OTHERS_CHAT = "conv-other"
#: The chats USER owns: the ones a wait names as its waiter or as the chat a question was asked in.
USER_CHATS = (
    *(f"conv-{n}" for n in range(5)),
    "todo-chat",
    "other-chat",
    "old-chat",
    "new-chat",
    "wf-chat",
)
DEFAULT_WAITER = {
    WaiterKind.CHAT: "conv-1",
    WaiterKind.TODO: TODO_1,
    WaiterKind.WORKFLOW: WF_1,
}
CONNECTED = WaitCondition.INTEGRATION_CONNECTED
CONFIGURED = WaitCondition.WORKFLOW_TRIGGER_CONFIGURED

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser, pg_engine: AsyncEngine) -> WaitsRepository:
    await make_user(USER)
    await make_user(OTHER)
    for chat in USER_CHATS:
        await ensure_postgres_conversation(pg_engine, chat, USER)
    await ensure_postgres_conversation(pg_engine, OTHERS_CHAT, OTHER)
    for todo_id, owner in ((TODO_1, USER), (TODO_2, USER), (OTHERS_TODO, OTHER)):
        await _sql(
            pg_engine,
            "INSERT INTO todos (id, user_id, title) VALUES (:id, :user_id, 't')",
            id=todo_id,
            user_id=owner,
        )
    await _sql(
        pg_engine,
        "INSERT INTO workflows (id, user_id, title, trigger_type, delivery)"
        " VALUES (:id, :user_id, 'Digest', 'manual', 'now')",
        id=WF_1,
        user_id=USER,
    )
    return WaitsRepository()


async def _sql(engine: AsyncEngine, sql: str, **params: object) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        result = await connection.execute(text(sql), params)
        return [tuple(row) for row in result.fetchall()] if result.returns_rows else []


def _key(
    *,
    user_id: str = USER,
    condition: WaitCondition = CONNECTED,
    subject_id: str = "gmail",
    waiter: WaiterKind = WaiterKind.CHAT,
    waiter_id: str | None = None,
) -> WaitKey:
    return WaitKey(
        user_id=user_id,
        condition=condition,
        subject_id=subject_id,
        waiter=waiter,
        waiter_id=waiter_id or DEFAULT_WAITER[waiter],
    )


async def _keep(
    repo: WaitsRepository, key: WaitKey | None = None, stream_id: str = "stream-1"
) -> None:
    await repo.keep(key or _key(), WaitUpdate(subject_name="Gmail", stream_id=stream_id))


async def test_a_wait_made_by_create_is_stored_under_its_subject_and_waiter(
    repo: WaitsRepository,
) -> None:
    made = WaitDocument(
        user_id=USER,
        condition=CONNECTED,
        subject_id="gmail",
        subject_name="Gmail",
        waiter=WaiterKind.TODO,
        waiter_id=TODO_1,
        created_at=datetime.now(UTC),
    )

    created = await repo.create(made)

    assert (created.subject_id, created.waiter_id) == ("gmail", TODO_1)
    assert [w.id for w in await repo.find_met(USER, CONNECTED, "gmail")] == [created.id]


async def _take_all(repo: WaitsRepository, user_id: str = USER) -> list[WaitDocument]:
    """Find the live waits and claim each, as report_wait_met and one resume job per wait do."""
    found = await repo.find_met(user_id, CONNECTED, "gmail")
    claimed = [await repo.claim(w.id, user_id=user_id, job_id=f"job-{w.id}") for w in found]
    return [w for w in claimed if w is not None]


class TestWaitsRepository:
    async def test_a_kept_wait_is_found_and_claimed_with_its_waiter_run_and_ttl_anchor(
        self, repo: WaitsRepository
    ) -> None:
        before = datetime.now(UTC)
        await _keep(repo, _key(waiter=WaiterKind.TODO, waiter_id=TODO_1))

        [taken] = await _take_all(repo)

        assert (taken.waiter, taken.waiter_id, taken.stream_id, taken.subject_name) == (
            WaiterKind.TODO,
            TODO_1,
            "stream-1",
            "Gmail",
        )
        assert taken.created_at >= before.replace(microsecond=0)

    async def test_a_repeat_ask_keeps_one_wait_with_the_newest_run_and_time(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _keep(repo, stream_id="stream-old")
        await _sql(
            pg_engine, "UPDATE waits SET created_at = :at", at=datetime.now(UTC) - timedelta(days=3)
        )
        await _keep(repo, stream_id="stream-new")

        [taken] = await _take_all(repo)
        assert await _sql(pg_engine, "SELECT count(*) FROM waits") == [(1,)]

        assert taken.stream_id == "stream-new"
        assert datetime.now(UTC) - taken.created_at < timedelta(minutes=1)

    async def test_finding_leaves_the_waits_until_each_is_claimed(
        self, repo: WaitsRepository
    ) -> None:
        await _keep(repo, _key(waiter=WaiterKind.CHAT, waiter_id="conv-1"))
        await _keep(repo, _key(waiter=WaiterKind.TODO, waiter_id=TODO_1))
        await _keep(repo, _key(waiter=WaiterKind.WORKFLOW, waiter_id=WF_1))

        found = await repo.find_met(USER, CONNECTED, "gmail")
        found_again = await repo.find_met(USER, CONNECTED, "gmail")
        first = [await repo.claim(w.id, user_id=USER, job_id="job-a") for w in found]
        second = [await repo.claim(w.id, user_id=USER, job_id="job-b") for w in found]

        assert sorted(w.waiter_id for w in found) == sorted(["conv-1", TODO_1, WF_1])
        assert sorted(w.id for w in found_again) == sorted(w.id for w in found)
        assert all(w is not None for w in first)
        assert second == [None, None, None]

    async def test_an_expired_wait_the_ttl_sweep_has_not_removed_is_neither_found_nor_claimed(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _keep(repo)
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")
        await _sql(
            pg_engine,
            "UPDATE waits SET created_at = :at",
            at=datetime.now(UTC) - timedelta(days=7, minutes=1),
        )

        assert await repo.find_met(USER, CONNECTED, "gmail") == []
        assert await repo.claim(wait.id, user_id=USER, job_id="job-a") is None

    async def test_claiming_one_wait_leases_no_other(self, repo: WaitsRepository) -> None:
        await _keep(repo, _key(subject_id="gmail"))
        await _keep(repo, _key(subject_id="slack"))
        [gmail] = await repo.find_met(USER, CONNECTED, "gmail")
        [slack] = await repo.find_met(USER, CONNECTED, "slack")

        assert await repo.claim(gmail.id, user_id=USER, job_id="job-a") is not None

        assert await repo.claim(slack.id, user_id=USER, job_id="job-b") is not None

    async def test_a_lease_exactly_as_old_as_the_limit_still_holds(
        self, repo: WaitsRepository
    ) -> None:
        await _keep(repo)
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")
        start = datetime.now(UTC)
        with time_machine.travel(start, tick=False):
            assert await repo.claim(wait.id, user_id=USER, job_id="job-a") is not None
        with time_machine.travel(start + RESUME_WAITER_LEASE, tick=False):
            assert await repo.claim(wait.id, user_id=USER, job_id="job-b") is None

    async def test_a_wait_exactly_as_old_as_its_time_to_live_is_still_live(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _keep(repo)
        now = datetime.now(UTC)
        await _sql(pg_engine, "UPDATE waits SET created_at = :at", at=now - ASK_TTL)

        with time_machine.travel(now, tick=False):
            assert len(await repo.find_met(USER, CONNECTED, "gmail")) == 1

    async def test_another_users_claim_takes_nothing(self, repo: WaitsRepository) -> None:
        await _keep(repo)
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")

        assert await repo.claim(wait.id, user_id=OTHER, job_id="job-a") is None
        assert await repo.claim(wait.id, user_id=USER, job_id="job-a") is not None

    async def test_finding_skips_other_subjects_conditions_and_users(
        self, repo: WaitsRepository
    ) -> None:
        await _keep(repo)
        await _keep(repo, _key(subject_id="slack"))
        await _keep(repo, _key(condition=CONFIGURED, subject_id=WF_1))
        await _keep(repo, _key(user_id=OTHER, waiter_id=OTHERS_CHAT))

        found = await repo.find_met(USER, CONNECTED, "gmail")

        assert [(w.user_id, w.condition, w.subject_id) for w in found] == [
            (USER, CONNECTED, "gmail")
        ]

    async def test_concurrent_claims_hand_each_waiter_to_one_job(
        self, repo: WaitsRepository
    ) -> None:
        for n in range(5):
            await _keep(repo, _key(waiter_id=f"conv-{n}"))
        found = await repo.find_met(USER, CONNECTED, "gmail")

        results = await asyncio.gather(
            *(repo.claim(w.id, user_id=USER, job_id=f"job-{n}") for w in found for n in range(4))
        )

        claimed = [w.waiter_id for w in results if w is not None]
        assert sorted(claimed) == [f"conv-{n}" for n in range(5)]

    async def test_racing_first_asks_from_one_waiter_leave_one_document(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await asyncio.gather(*(_keep(repo) for _ in range(5)))

        assert await _sql(pg_engine, "SELECT count(*) FROM waits") == [(1,)]

    async def test_a_rerun_of_the_same_job_takes_its_wait_again(
        self, repo: WaitsRepository
    ) -> None:
        await _keep(repo)
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")
        assert await repo.claim(wait.id, user_id=USER, job_id="job-a") is not None

        again = await repo.claim(wait.id, user_id=USER, job_id="job-a")

        assert again is not None
        assert again.id == wait.id

    async def test_a_lease_past_its_time_goes_to_the_next_job(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _keep(repo)
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")
        assert await repo.claim(wait.id, user_id=USER, job_id="job-a") is not None
        assert await repo.claim(wait.id, user_id=USER, job_id="job-b") is None
        await _sql(
            pg_engine,
            "UPDATE waits SET claimed_at = :at",
            at=datetime.now(UTC) - RESUME_WAITER_LEASE - timedelta(minutes=1),
        )

        assert await repo.claim(wait.id, user_id=USER, job_id="job-b") is not None

    async def test_a_settled_wait_is_gone(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _keep(repo)
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")
        await repo.claim(wait.id, user_id=USER, job_id="job-a")

        await repo.settle(wait.id, job_id="job-a")

        assert await _sql(pg_engine, "SELECT count(*) FROM waits") == [(0,)]

    async def test_settling_never_drops_a_newer_ask(self, repo: WaitsRepository) -> None:
        await _keep(repo, stream_id="stream-old")
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")
        await repo.claim(wait.id, user_id=USER, job_id="job-a")
        await _keep(repo, stream_id="stream-new")

        await repo.settle(wait.id, job_id="job-a")

        [kept] = await _take_all(repo)
        assert kept.stream_id == "stream-new"

    async def test_a_released_wait_goes_to_the_next_job_with_its_original_ask_time(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _keep(repo)
        asked_at = datetime.now(UTC) - timedelta(hours=3)
        await _sql(pg_engine, "UPDATE waits SET created_at = :at", at=asked_at)
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")
        await repo.claim(wait.id, user_id=USER, job_id="job-a")

        await repo.release(wait.id, job_id="job-a")

        again = await repo.claim(wait.id, user_id=USER, job_id="job-b")
        assert again is not None
        assert again.created_at == asked_at
        assert await _sql(pg_engine, "SELECT claimed_by FROM waits") == [("job-b",)]

    async def test_another_jobs_settle_or_release_touches_nothing(
        self, repo: WaitsRepository
    ) -> None:
        await _keep(repo)
        [wait] = await repo.find_met(USER, CONNECTED, "gmail")
        await repo.claim(wait.id, user_id=USER, job_id="job-a")

        await repo.settle(wait.id, job_id="job-b")
        await repo.release(wait.id, job_id="job-b")

        assert await repo.claim(wait.id, user_id=USER, job_id="job-b") is None
        assert await repo.claim(wait.id, user_id=USER, job_id="job-a") is not None


QUESTION = WaitCondition.QUESTION_ANSWERED


async def _ask(
    repo: WaitsRepository, waiter_id: str = TODO_1, conversation_id: str = "todo-chat"
) -> None:
    await repo.keep(
        _key(
            condition=QUESTION,
            subject_id=conversation_id,
            waiter=WaiterKind.TODO,
            waiter_id=waiter_id,
        ),
        WaitUpdate(subject_name="Share the Hospitality database?", stream_id="stream-1"),
    )


async def _asked_ago(pg_engine: AsyncEngine, age: timedelta) -> None:
    await _sql(
        pg_engine,
        "UPDATE waits SET created_at = :at WHERE condition = :condition",
        at=datetime.now(UTC) - age,
        condition=QUESTION.value,
    )


class TestAQuestionIsAWaitThatLivesThreeDays:
    @pytest.mark.parametrize(
        ("age", "open_"),
        [(QUESTION_TTL - timedelta(minutes=1), True), (QUESTION_TTL + timedelta(minutes=1), False)],
        ids=["just-inside", "just-past"],
    )
    async def test_an_unanswered_question_closes_on_its_own_after_three_days(
        self, repo: WaitsRepository, pg_engine: AsyncEngine, age: timedelta, open_: bool
    ) -> None:
        await _ask(repo)
        # An ask to connect, made as long ago, outlives it: each condition keeps its own life.
        await _keep(repo)
        await _sql(pg_engine, "UPDATE waits SET created_at = :at", at=datetime.now(UTC) - age)

        waiting = await repo.find_waiting(USER, QUESTION, WaiterKind.TODO, TODO_1)
        in_its_chat = await repo.find_met(USER, QUESTION, "todo-chat")

        assert (bool(waiting), bool(in_its_chat)) == (open_, open_)
        [connect] = await repo.find_met(USER, CONNECTED, "gmail")
        assert await repo.claim(connect.id, user_id=USER, job_id="job-a") is not None

    async def test_a_question_is_taken_once(self, repo: WaitsRepository) -> None:
        await _ask(repo)
        [asked] = await repo.find_waiting(USER, QUESTION, WaiterKind.TODO, TODO_1)

        first, second = await asyncio.gather(repo.take(asked), repo.take(asked))

        assert [taken is not None for taken in (first, second)].count(True) == 1
        assert await repo.find_met(USER, QUESTION, "todo-chat") == []

    async def test_taking_one_question_leaves_another_asked_at_the_same_instant(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _ask(repo, conversation_id="old-chat")
        await _ask(repo, conversation_id="new-chat")
        await _asked_ago(pg_engine, timedelta(minutes=5))
        [kept] = await repo.find_met(USER, QUESTION, "old-chat")
        [taken] = await repo.find_met(USER, QUESTION, "new-chat")

        assert await repo.take(taken) == taken

        assert await repo.find_met(USER, QUESTION, "old-chat") == [kept]

    async def test_taking_an_older_ask_leaves_the_newer_one_open(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _ask(repo)
        await _asked_ago(pg_engine, timedelta(minutes=5))
        [older] = await repo.find_waiting(USER, QUESTION, WaiterKind.TODO, TODO_1)
        await _ask(repo)

        assert await repo.take(older) is None
        [newer] = await repo.find_waiting(USER, QUESTION, WaiterKind.TODO, TODO_1)
        assert newer.id == older.id and newer.created_at > older.created_at
        assert await repo.take(newer) == newer

    async def test_an_expired_question_or_another_users_take_gets_nothing(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _ask(repo)
        [asked] = await repo.find_waiting(USER, QUESTION, WaiterKind.TODO, TODO_1)

        assert await repo.take(asked.model_copy(update={"user_id": OTHER})) is None
        expired_at = datetime.now(UTC) - QUESTION_TTL - timedelta(minutes=1)
        await _sql(pg_engine, "UPDATE waits SET created_at = :at", at=expired_at)
        assert await repo.take(asked.model_copy(update={"created_at": expired_at})) is None

    async def test_a_waiters_newest_question_comes_first(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _ask(repo, conversation_id="old-chat")
        await _asked_ago(pg_engine, timedelta(hours=1))
        await _ask(repo, conversation_id="new-chat")

        waiting = await repo.find_waiting(USER, QUESTION, WaiterKind.TODO, TODO_1)

        assert [wait.subject_id for wait in waiting] == ["new-chat", "old-chat"]

    async def test_a_kept_question_comes_back_as_asked(self, repo: WaitsRepository) -> None:
        kept = await repo.keep(
            _key(condition=QUESTION, subject_id="todo-chat", waiter=WaiterKind.TODO),
            WaitUpdate(subject_name="Which database?", stream_id=None),
        )

        assert kept is not None
        assert (kept.subject_name, kept.reply_to) == ("Which database?", None)
        assert await repo.find_waiting(USER, QUESTION, WaiterKind.TODO, kept.waiter_id) == [kept]

    async def test_a_question_keeps_the_integration_whose_sign_in_it_rides_with(
        self, repo: WaitsRepository
    ) -> None:
        kept = await repo.keep(
            _key(condition=QUESTION, subject_id="todo-chat", waiter=WaiterKind.TODO),
            WaitUpdate(
                subject_name="Connect Notion?", stream_id=None, connects_integration="notion"
            ),
        )

        assert kept is not None and kept.connects_integration == "notion"
        again = await repo.keep(
            _key(condition=QUESTION, subject_id="todo-chat", waiter=WaiterKind.TODO),
            WaitUpdate(subject_name="Which city?", stream_id=None),
        )
        assert again is not None and again.connects_integration is None


class TestOpenQuestionsAreFoundByKindAndByTheChatTheyWereSentTo:
    async def test_a_users_open_questions_come_oldest_first_narrowed_by_waiter(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _ask(repo, conversation_id="old-chat")
        await _asked_ago(pg_engine, timedelta(hours=1))
        await _ask(repo, waiter_id=TODO_2, conversation_id="new-chat")
        await repo.keep(
            _key(condition=QUESTION, subject_id="wf-chat", waiter=WaiterKind.WORKFLOW),
            WaitUpdate(subject_name="Which sheet?", stream_id=None),
        )
        await _keep(repo)

        everything = await repo.find_open(USER, QUESTION)
        todos = await repo.find_open(USER, QUESTION, waiter=WaiterKind.TODO)

        assert [w.subject_id for w in everything] == ["old-chat", "new-chat", "wf-chat"]
        assert [w.subject_id for w in todos] == ["old-chat", "new-chat"]
        assert await repo.find_open(OTHER, QUESTION) == []

    async def test_only_a_question_addressed_to_a_chat_is_found_by_it(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _ask(repo)
        await _ask(repo, waiter_id=TODO_2, conversation_id="other-chat")
        [sent, _unsent] = await repo.find_open(USER, QUESTION)

        await repo.address(sent.id, reply_to="telegram:u1")

        by_chat = await repo.find_open(USER, QUESTION, reply_to="telegram:u1")
        assert [w.id for w in by_chat] == [sent.id]
        assert await repo.find_open(USER, QUESTION, reply_to="whatsapp:u1") == []
        await _asked_ago(pg_engine, QUESTION_TTL + timedelta(minutes=1))
        assert await repo.find_open(USER, QUESTION, reply_to="telegram:u1") == []


class TestASubjectIsStoredInTheColumnOfItsKind:
    async def test_a_workflow_subject_is_stored_in_the_workflow_column(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await _keep(repo, _key(condition=CONFIGURED, subject_id=WF_1))

        assert await _sql(
            pg_engine, "SELECT subject_workflow_id, subject_integration_id FROM waits"
        ) == [(WF_1, None)]
        [on_workflow] = await repo.find_met(USER, CONFIGURED, WF_1)
        assert on_workflow.subject_id == WF_1

    async def test_each_kind_of_subject_and_waiter_comes_back_as_the_id_it_was_kept_under(
        self, repo: WaitsRepository
    ) -> None:
        await _keep(repo, _key(subject_id="slack", waiter=WaiterKind.WORKFLOW))
        await _keep(repo, _key(condition=QUESTION, subject_id="todo-chat", waiter=WaiterKind.TODO))

        [connect] = await repo.find_met(USER, CONNECTED, "slack")
        [question] = await repo.find_met(USER, QUESTION, "todo-chat")

        assert (connect.subject_id, connect.waiter_id) == ("slack", WF_1)
        assert (question.subject_id, question.waiter_id) == ("todo-chat", TODO_1)


async def _insert_wait(engine: AsyncEngine, **columns: object) -> None:
    values = {
        "id": uuid.uuid4().hex[:24],
        "user_id": USER,
        "condition": CONNECTED.value,
        "subject_name": "Gmail",
        "waiter": WaiterKind.CHAT.value,
        "subject_integration_id": "gmail",
        "waiter_conversation_id": "conv-1",
        **columns,
    }
    given = {name: value for name, value in values.items() if value is not None}
    async with engine.begin() as connection:
        await connection.execute(insert(table("waits", *map(column, given))).values(given))


class TestAWaitIsTiedToItsParents:
    @pytest.mark.parametrize(
        ("parent_table", "parent_key", "parent_id", "named_as"),
        [
            ("integrations", "integration_id", "gmail", {"subject_integration_id": "gmail"}),
            (
                "workflows",
                "id",
                WF_1,
                {
                    "condition": CONFIGURED.value,
                    "subject_integration_id": None,
                    "subject_workflow_id": WF_1,
                },
            ),
            (
                "conversations",
                "conversation_id",
                "todo-chat",
                {
                    "condition": QUESTION.value,
                    "subject_integration_id": None,
                    "subject_conversation_id": "todo-chat",
                },
            ),
            ("conversations", "conversation_id", "conv-1", {"waiter_conversation_id": "conv-1"}),
            (
                "todos",
                "id",
                TODO_1,
                {
                    "waiter": WaiterKind.TODO.value,
                    "waiter_conversation_id": None,
                    "waiter_todo_id": TODO_1,
                },
            ),
            (
                "workflows",
                "id",
                WF_1,
                {
                    "waiter": WaiterKind.WORKFLOW.value,
                    "waiter_conversation_id": None,
                    "waiter_workflow_id": WF_1,
                },
            ),
        ],
        ids=[
            "subject-integration",
            "subject-workflow",
            "subject-conversation",
            "waiter-conversation",
            "waiter-todo",
            "waiter-workflow",
        ],
    )
    async def test_deleting_what_a_wait_names_deletes_the_wait(
        self,
        repo: WaitsRepository,
        pg_engine: AsyncEngine,
        parent_table: str,
        parent_key: str,
        parent_id: str,
        named_as: dict[str, object],
    ) -> None:
        await _insert_wait(pg_engine, **named_as)
        await _insert_wait(
            pg_engine, subject_integration_id="slack", waiter_conversation_id="conv-2"
        )

        async with pg_engine.begin() as connection:
            await connection.execute(
                delete(table(parent_table, column(parent_key))).where(
                    column(parent_key) == parent_id
                )
            )

        assert await _sql(pg_engine, "SELECT count(*) FROM waits") == [(1,)]

    @pytest.mark.parametrize(
        ("named_as", "constraint"),
        [
            (
                {
                    "condition": CONFIGURED.value,
                    "subject_integration_id": None,
                    "subject_workflow_id": WF_1,
                },
                "waits_subject_workflow_id_user_id_fkey",
            ),
            (
                {
                    "condition": QUESTION.value,
                    "subject_integration_id": None,
                    "subject_conversation_id": "conv-2",
                },
                "waits_subject_conversation_id_user_id_fkey",
            ),
            ({"waiter_conversation_id": "conv-2"}, "waits_waiter_conversation_id_user_id_fkey"),
            (
                {
                    "waiter": WaiterKind.TODO.value,
                    "waiter_conversation_id": None,
                    "waiter_todo_id": TODO_1,
                },
                "waits_waiter_todo_id_user_id_fkey",
            ),
            (
                {
                    "waiter": WaiterKind.WORKFLOW.value,
                    "waiter_conversation_id": None,
                    "waiter_workflow_id": WF_1,
                },
                "waits_waiter_workflow_id_user_id_fkey",
            ),
        ],
        ids=[
            "subject-workflow",
            "subject-conversation",
            "waiter-conversation",
            "waiter-todo",
            "waiter-workflow",
        ],
    )
    async def test_a_wait_cannot_name_another_users_parent(
        self,
        repo: WaitsRepository,
        pg_engine: AsyncEngine,
        named_as: dict[str, object],
        constraint: str,
    ) -> None:
        with pytest.raises(IntegrityError, match=constraint):
            await _insert_wait(pg_engine, user_id=OTHER, **named_as)

    async def test_a_wait_cannot_name_an_integration_that_does_not_exist(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        with pytest.raises(IntegrityError, match="waits_subject_integration_id_fkey"):
            await _insert_wait(pg_engine, subject_integration_id="no-such-integration")


class TestAWaitNamesOneSubjectAndOneWaiterOfTheKindItsRowSays:
    @pytest.mark.parametrize(
        "columns",
        [
            {"subject_conversation_id": "conv-2"},
            {"subject_integration_id": None},
            {"condition": QUESTION.value},
            {"condition": CONFIGURED.value, "subject_workflow_id": WF_1},
        ],
        ids=[
            "two-subjects",
            "no-subject",
            "subject-of-another-condition",
            "workflow-with-integration",
        ],
    )
    async def test_a_subject_that_is_not_exactly_one_matching_the_condition_is_refused(
        self, repo: WaitsRepository, pg_engine: AsyncEngine, columns: dict[str, object]
    ) -> None:
        with pytest.raises(IntegrityError, match="waits_subject_shape_check"):
            await _insert_wait(pg_engine, **columns)

    @pytest.mark.parametrize(
        "columns",
        [
            {"waiter_todo_id": TODO_1},
            {"waiter_conversation_id": None},
            {"waiter": WaiterKind.TODO.value},
        ],
        ids=["two-waiters", "no-waiter", "waiter-of-another-kind"],
    )
    async def test_a_waiter_that_is_not_exactly_one_matching_its_kind_is_refused(
        self, repo: WaitsRepository, pg_engine: AsyncEngine, columns: dict[str, object]
    ) -> None:
        with pytest.raises(IntegrityError, match="waits_waiter_shape_check"):
            await _insert_wait(pg_engine, **columns)


class TestAQuestionIsToldToTheUserOnce:
    async def _queued(self, repo: WaitsRepository, chats: tuple[str, ...] = ("conv-0",)) -> None:
        for n, chat in enumerate(chats):
            await _ask(repo, waiter_id=(TODO_1, TODO_2)[n], conversation_id=chat)
        for wait in await repo.find_open(USER, QUESTION):
            await repo.queue_announcement(wait)

    async def test_a_question_is_queued_once_and_a_repeat_ask_of_it_is_not_queued_again(
        self, repo: WaitsRepository
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.find_open(USER, QUESTION)

        # Still queued, it reads queued again: the job that was to tell it may be the one that was lost.
        assert await repo.queue_announcement(asked) is True
        [taken] = await repo.claim_announcements(USER, "batch-1")
        assert await repo.queue_announcement(asked) is False
        assert taken.id == asked.id
        await repo.mark_announced([asked.id], "batch-1")
        # The run asks again, reworded: the wait was told already.
        await repo.keep(
            _key(
                condition=QUESTION,
                subject_id="conv-0",
                waiter=WaiterKind.TODO,
                waiter_id=TODO_1,
            ),
            WaitUpdate(subject_name="Which database, then?", stream_id="stream-2"),
        )
        [again] = await repo.find_open(USER, QUESTION)
        assert await repo.queue_announcement(again) is False
        assert await repo.claim_announcements(USER, "batch-2") == []

    async def test_only_the_users_own_live_queued_asks_are_taken_oldest_first(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo, ("conv-0", "conv-1"))
        await _sql(
            pg_engine,
            "UPDATE waits SET created_at = now() - interval '1 hour'"
            " WHERE subject_conversation_id = 'conv-1'",
        )

        assert await repo.claim_announcements(OTHER, "batch-1") == []
        taken = await repo.claim_announcements(USER, "batch-1")
        assert [w.subject_id for w in taken] == ["conv-1", "conv-0"]

    async def test_an_ask_queued_after_the_batch_took_the_others_stays_queued(
        self, repo: WaitsRepository
    ) -> None:
        await self._queued(repo)
        await repo.claim_announcements(USER, "batch-1")

        await _ask(repo, waiter_id=TODO_2, conversation_id="conv-1")
        [late] = [w for w in await repo.find_open(USER, QUESTION) if w.subject_id == "conv-1"]
        await repo.queue_announcement(late)

        assert [w.id for w in await repo.claim_announcements(USER, "batch-2")] == [late.id]

    async def test_asks_a_failed_batch_released_are_taken_by_the_next_one(
        self, repo: WaitsRepository
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.find_open(USER, QUESTION)
        await repo.claim_announcements(USER, "batch-1")

        await repo.release_announcements(USER, "batch-1")

        assert [w.id for w in await repo.claim_announcements(USER, "batch-2")] == [asked.id]

    async def test_asks_a_lost_batch_held_stay_claimed_until_its_lease_lapses(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.find_open(USER, QUESTION)
        await repo.claim_announcements(USER, "batch-1")

        assert await repo.claim_announcements(USER, "batch-2") == []
        # The same job, rerun by ARQ after a restart, takes back what it held.
        assert [w.id for w in await repo.claim_announcements(USER, "batch-1")] == [asked.id]
        await _sql(
            pg_engine,
            "UPDATE waits SET announcement_claimed_at = :at",
            at=datetime.now(UTC) - ASK_CLAIM_LEASE * 2,
        )
        assert [w.id for w in await repo.claim_announcements(USER, "batch-2")] == [asked.id]

    async def test_a_retry_takes_back_only_the_asks_it_held_not_ones_queued_since(
        self, repo: WaitsRepository
    ) -> None:
        await self._queued(repo)
        [held] = await repo.claim_announcements(USER, "batch-1")
        await _ask(repo, waiter_id=TODO_2, conversation_id="conv-1")
        [late] = [w for w in await repo.find_open(USER, QUESTION) if w.subject_id == "conv-1"]
        await repo.queue_announcement(late)

        assert [w.id for w in await repo.claim_announcements(USER, "batch-1")] == [held.id]
        assert [w.id for w in await repo.claim_announcements(USER, "batch-2")] == [late.id]

    async def test_an_ask_that_needed_no_telling_is_marked_skipped_and_not_taken_again(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.claim_announcements(USER, "batch-1")

        await repo.mark_announced([asked.id], "batch-1", AskAnnouncement.SKIPPED)

        assert await _sql(pg_engine, "SELECT announcement FROM waits") == [("skipped",)]
        assert await repo.claim_announcements(USER, "batch-2") == []

    async def test_a_claim_whose_batch_died_is_taken_by_the_next_batch_after_the_lease(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        assert len(await repo.claim_announcements(USER, "batch-1")) == 1
        assert await repo.claim_announcements(USER, "batch-2") == []
        await _sql(
            pg_engine,
            "UPDATE waits SET announcement_claimed_at = :at",
            at=datetime.now(UTC) - ASK_CLAIM_LEASE * 2,
        )
        assert len(await repo.claim_announcements(USER, "batch-2")) == 1

    async def test_another_users_claim_under_the_same_batch_id_does_not_freeze_this_users_retry(
        self, repo: WaitsRepository
    ) -> None:
        await repo.keep(
            _key(
                user_id=OTHER,
                condition=QUESTION,
                subject_id=OTHERS_CHAT,
                waiter=WaiterKind.TODO,
                waiter_id=OTHERS_TODO,
            ),
            WaitUpdate(subject_name="Which one?", stream_id="stream-1"),
        )
        [others] = await repo.find_open(OTHER, QUESTION)
        await repo.queue_announcement(others)
        await repo.claim_announcements(OTHER, "batch-1")
        await self._queued(repo)

        assert len(await repo.claim_announcements(USER, "batch-1")) == 1

    async def test_asks_a_batch_told_do_not_freeze_its_next_claim_or_come_back_after_the_lease(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        [told] = await repo.claim_announcements(USER, "batch-1")
        await repo.mark_announced([told.id], "batch-1")
        await _sql(
            pg_engine,
            "UPDATE waits SET announcement_claimed_at = :at",
            at=datetime.now(UTC) - ASK_CLAIM_LEASE * 2,
        )
        assert await repo.claim_announcements(USER, "batch-2") == []

        await _ask(repo, waiter_id=TODO_2, conversation_id="conv-1")
        [late] = [w for w in await repo.find_open(USER, QUESTION) if w.subject_id == "conv-1"]
        await repo.queue_announcement(late)

        assert [w.id for w in await repo.claim_announcements(USER, "batch-1")] == [late.id]

    async def test_an_expired_ask_is_not_claimed(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        await _asked_ago(pg_engine, QUESTION_TTL + timedelta(minutes=1))

        assert await repo.claim_announcements(USER, "batch-1") == []

    async def test_a_claim_lapsing_at_the_exact_lease_is_not_yet_taken_again(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        await repo.claim_announcements(USER, "batch-1")
        now = datetime(2030, 1, 1, tzinfo=UTC)
        with time_machine.travel(now, tick=False):
            await _sql(
                pg_engine,
                "UPDATE waits SET created_at = :now, announcement_claimed_at = :at",
                now=now,
                at=now - ASK_CLAIM_LEASE,
            )
            assert await repo.claim_announcements(USER, "batch-2") == []

    async def test_two_batches_racing_for_the_same_asks_take_each_once(
        self, repo: WaitsRepository
    ) -> None:
        await self._queued(repo, ("conv-0", "conv-1"))

        first, second = await asyncio.gather(
            repo.claim_announcements(USER, "batch-1"), repo.claim_announcements(USER, "batch-2")
        )

        assert sorted(w.id for w in [*first, *second]) == sorted(
            w.id for w in await repo.find_open(USER, QUESTION)
        )

    async def test_an_expired_ask_is_not_taken(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        await _asked_ago(pg_engine, QUESTION_TTL + timedelta(minutes=1))

        assert await repo.claim_announcements(USER, "batch-1") == []

    async def test_queueing_one_ask_leaves_the_others_and_other_users_alone(
        self, repo: WaitsRepository
    ) -> None:
        await _ask(repo)
        await _ask(repo, waiter_id=TODO_2, conversation_id="conv-1")
        first, second = await repo.find_open(USER, QUESTION)

        wrong_user = first.model_copy(update={"user_id": OTHER})
        assert await repo.queue_announcement(wrong_user) is False
        assert await repo.queue_announcement(first) is True

        assert [w.id for w in await repo.claim_announcements(USER, "batch-1")] == [first.id]
        assert await repo.queue_announcement(second) is True

    async def test_asks_a_batch_told_are_not_taken_again_by_the_same_job(
        self, repo: WaitsRepository
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.claim_announcements(USER, "batch-1")
        await repo.mark_announced([asked.id], "batch-1")

        assert await repo.claim_announcements(USER, "batch-1") == []

    async def test_marking_some_asks_told_leaves_the_rest_claimed(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo, ("conv-0", "conv-1"))
        first, second = await repo.claim_announcements(USER, "batch-1")

        await repo.mark_announced([first.id], "batch-1")

        states = await _sql(pg_engine, "SELECT id, announcement FROM waits")
        assert {str(row_id): state for row_id, state in states} == {
            first.id: "sent",
            second.id: "claimed",
        }

    async def test_a_claim_lapses_only_after_its_whole_lease(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.claim_announcements(USER, "batch-1")
        now = datetime(2030, 1, 1, tzinfo=UTC)
        with time_machine.travel(now, tick=False):
            await _sql(
                pg_engine,
                "UPDATE waits SET created_at = :now, announcement_claimed_at = :at",
                now=now,
                at=now - ASK_CLAIM_LEASE,
            )
            assert await repo.claim_announcements(USER, "batch-2") == []
            await _sql(
                pg_engine,
                "UPDATE waits SET announcement_claimed_at = :at",
                at=now - ASK_CLAIM_LEASE - timedelta(seconds=1),
            )
            assert [w.id for w in await repo.claim_announcements(USER, "batch-2")] == [asked.id]

    async def test_a_claim_skips_asks_another_batch_is_taking_instead_of_waiting_on_them(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        async with pg_engine.begin() as holder:
            await holder.execute(text("SELECT id FROM waits FOR UPDATE"))

            taken = await asyncio.wait_for(repo.claim_announcements(USER, "batch-2"), timeout=5)

        assert taken == []

    async def test_only_the_batch_that_holds_an_ask_can_mark_it_told_or_release_it(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.claim_announcements(USER, "batch-1")

        await repo.mark_announced([asked.id], "batch-2")
        await repo.release_announcements(USER, "batch-2")
        await repo.release_announcements(OTHER, "batch-1")

        states = await _sql(pg_engine, "SELECT announcement FROM waits")
        assert states == [("claimed",)]
        await repo.release_announcements(USER, "batch-1")
        assert [w.id for w in await repo.claim_announcements(USER, "batch-3")] == [asked.id]

    async def test_a_held_ask_goes_from_the_brief_when_its_question_is_answered(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.find_open(USER, QUESTION)
        await _sql(
            pg_engine,
            "INSERT INTO pending_brief_items"
            " (id, user_id, source, todo_id, ask_wait_id, source_title, conversation_id, text)"
            " VALUES (:id, :user_id, 'ask', :todo, :wait, 'Venue', 'conv-0', 'Which city?')",
            id=new_object_id(),
            user_id=USER,
            todo=TODO_1,
            wait=asked.id,
        )

        assert await repo.take(asked) == asked

        assert await _sql(pg_engine, "SELECT id FROM pending_brief_items") == []

    async def test_an_ask_item_must_name_its_wait_and_nothing_else_may(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.find_open(USER, QUESTION)
        for source, wait in (("ask", None), ("todo", asked.id)):
            with pytest.raises(IntegrityError, match="ask_wait_id_only_from_an_ask"):
                await _sql(
                    pg_engine,
                    "INSERT INTO pending_brief_items"
                    " (id, user_id, source, ask_wait_id, source_title, conversation_id, text)"
                    " VALUES (:id, :user_id, :source, :wait, 'Venue', 'conv-0', 'x')",
                    id=new_object_id(),
                    user_id=USER,
                    source=source,
                    wait=wait,
                )

    async def test_releasing_a_batch_leaves_the_asks_it_already_told_as_told(
        self, repo: WaitsRepository, pg_engine: AsyncEngine
    ) -> None:
        await self._queued(repo)
        [asked] = await repo.claim_announcements(USER, "batch-1")
        await repo.mark_announced([asked.id], "batch-1")

        await repo.release_announcements(USER, "batch-1")

        assert await _sql(pg_engine, "SELECT announcement FROM waits") == [("sent",)]
