"""ShortLinksRepository on real Postgres: one live link per target, each kind keyed to its table."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import datetime as dt
from datetime import UTC, datetime
import hashlib
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.briefing_factories import make_briefing_payload
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.constants.briefing import BriefingKind
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.openui_artifacts import OpenUIArtifactsRepository
from app.db.repositories.short_links import ShortLinksRepository
from app.models.brief_document_models import BriefingModel
from app.models.openui_artifact_models import ArtifactKind, OpenUIArtifact
from app.models.short_link_models import (
    ContentRestriction,
    DeletedTarget,
    LinkAccess,
    LinkSnapshot,
    PublishRejection,
    RecordTarget,
    RenderMode,
    RevokeReason,
    ShortLink,
    ShortLinkTargetType,
    ShortLinkUpdate,
    WorkspaceFileTarget,
    target_short_id,
)

USER = "6812f0b3c9a14e2b7d5a9000"
OWNER = "6812f0b3c9a14e2b7d5a9001"
OWNER_A = "6812f0b3c9a14e2b7d5a9002"
OWNER_B = "6812f0b3c9a14e2b7d5a9003"
U = "6812f0b3c9a14e2b7d5a9004"
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9005"
OTHER = "6812f0b3c9a14e2b7d5a9006"
ATTACKER = "6812f0b3c9a14e2b7d5a9007"
NOBODY = "6812f0b3c9a14e2b7d5a9008"

pytestmark = pytest.mark.usefixtures("pg_engine")


def _slug() -> str:
    return uuid.uuid4().hex[:8]


#: The todos each user owns, by name; a link names its own owner's todo.
TODO_NAMES = ("todo-1", "t1", "t2", "t3", "1", "2", "3", "4", "5", "a", "b", "c1", "conv-1")


def _todo_id(name: str, owner: str) -> str:
    return hashlib.sha256(f"{owner}:{name}".encode()).hexdigest()[:24]


def _todo(name: str, owner: str = USER) -> RecordTarget:
    return RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id=_todo_id(name, owner))


def _file(conversation_id: str, path: str) -> WorkspaceFileTarget:
    return WorkspaceFileTarget(
        type=ShortLinkTargetType.WORKSPACE_FILE, conversation_id=conversation_id, path=path
    )


#: Each conversation a workspace-file link names, and the one user who owns it.
CONVERSATION_OWNERS = {
    "conv-1": USER,
    "conv-2": USER,
    "c1": OWNER,
    "c2": OWNER,
    "c10": OWNER,
    "o1": OTHER,
}


USERS = (USER, OWNER, OWNER_A, OWNER_B, U, SOMEONE_ELSE, OTHER)
WORKFLOW = "6812f0b3c9a14e2b7d5a9f05"
DAY = dt.date(2026, 12, 1)


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _brief(_engine: AsyncEngine) -> str:
    """Store a brief of USER's and return its id."""
    stored = await briefing_repository.upsert_briefing(
        BriefingModel(
            id=await briefing_repository.briefing_id_for(USER, DAY, BriefingKind.DAILY),
            user_id=USER,
            date=DAY,
            kind=BriefingKind.DAILY,
            payload=make_briefing_payload(date=DAY),
        )
    )
    return stored.id


async def _run(engine: AsyncEngine) -> str:
    """Store a run of a workflow of USER's and return its execution id."""
    await _execute(
        engine,
        "INSERT INTO workflows (id, user_id, title, trigger_type, delivery)"
        " VALUES (:workflow, :user, 'w', 'manual', 'silent')",
        workflow=WORKFLOW,
        user=USER,
    )
    await _execute(
        engine,
        "INSERT INTO workflow_executions (execution_id, workflow_id, user_id, started_at)"
        " VALUES ('exec_1', :workflow, :user, now())",
        workflow=WORKFLOW,
        user=USER,
    )
    return "exec_1"


async def _artifact(_engine: AsyncEngine) -> str:
    """Store an artifact of USER's and return its id."""
    artifact = await OpenUIArtifactsRepository().create(
        OpenUIArtifact(
            user_id=USER,
            kind=ArtifactKind.REPORT,
            title="Q3",
            program="root = Report()",
            brief_hash="b",
            model="m",
        )
    )
    return artifact.id


async def _seeded_todo(_engine: AsyncEngine) -> str:
    return _todo_id("t1", USER)


#: Each record kind: how to store one of USER's targets, and the statement deleting it by :id.
RECORD_KINDS: dict[ShortLinkTargetType, tuple[Callable[[AsyncEngine], Awaitable[str]], str]] = {
    ShortLinkTargetType.TODO_DELIVERABLE: (_seeded_todo, "DELETE FROM todos WHERE id = :id"),
    ShortLinkTargetType.BRIEFING: (_brief, "DELETE FROM briefings WHERE id = :id"),
    ShortLinkTargetType.WORKFLOW_RUN: (
        _run,
        "DELETE FROM workflow_executions WHERE execution_id = :id",
    ),
    ShortLinkTargetType.OPENUI_ARTIFACT: (_artifact, "DELETE FROM artifacts WHERE id = :id"),
}


@pytest.fixture
async def repo(make_user: MakeUser, pg_engine: AsyncEngine) -> ShortLinksRepository:
    for user in USERS:
        await make_user(user)
    for conversation_id, owner in CONVERSATION_OWNERS.items():
        await ensure_postgres_conversation(pg_engine, conversation_id, owner)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO todos (id, user_id, title) VALUES (:id, :user_id, 't')"),
            [
                {"id": _todo_id(name, user), "user_id": user}
                for user in USERS
                for name in TODO_NAMES
            ],
        )
    return ShortLinksRepository()


@pytest.fixture
def make_doc() -> Callable[..., ShortLink]:
    def _make(**overrides: object) -> ShortLink:
        data: dict[str, object] = {"slug": _slug(), "user_id": USER}
        data.update(overrides)
        data.setdefault("target", _todo("todo-1", str(data["user_id"])))
        return ShortLink.model_validate(data)

    return _make


class TestLiveLinksByShortId:
    """A placeholder's short id finds its owner's live link in one indexed read."""

    async def test_it_returns_only_the_owners_live_links_named(self, repo, make_doc):
        wanted = _todo("t1", U)
        other = _todo("t2", U)
        revoked = _todo("t3", U)
        await repo.create(make_doc(user_id=U, target=wanted))
        await repo.create(make_doc(user_id=U, target=other))
        gone = await repo.create(make_doc(user_id=U, target=revoked))
        await repo.revoke(U, gone.slug, RevokeReason.OWNER)
        await repo.create(make_doc(user_id=SOMEONE_ELSE, target=_todo("t1", SOMEONE_ELSE)))

        found = await repo.live_by_short_ids(
            U, [target_short_id(wanted), target_short_id(revoked), "zzzzzzzzzz"]
        )

        assert [link.target for link in found] == [wanted]

    async def test_it_reads_nothing_for_no_ids(self, repo):
        assert await repo.live_by_short_ids(U, []) == []

    async def test_a_target_deleted_after_the_link_is_minted_reads_as_gone(
        self, repo, make_doc, pg_engine
    ):
        target = _todo("t1", U)
        await repo.create(make_doc(user_id=U, target=target))
        await _execute(pg_engine, "DELETE FROM todos WHERE id = :id", id=target.id)

        [link] = await repo.live_by_short_ids(U, [target_short_id(target)])

        assert link.live_target is None


class TestShortLinksLiveTargetUniqueness:
    """One live link per target is enforced by Postgres, not by the mint's read-then-write.

    Two overlapping mints must collide on the index, or the loser's link
    outlives the winner's revocation.
    """

    async def test_a_second_live_link_for_one_target_is_rejected(self, repo, make_doc):
        await repo.create(make_doc(user_id=U, target=_todo("t1", U)))
        with pytest.raises(AlreadyExistsError):
            await repo.create(make_doc(user_id=U, target=_todo("t1", U)))

    async def test_a_link_never_names_another_users_target(self, repo, make_doc):
        with pytest.raises(RepositoryError, match="target_todo_id_user_id_fkey"):
            await repo.create(make_doc(user_id=OWNER_A, target=_todo("t1", OWNER_B)))

    async def test_a_second_live_link_to_one_workspace_file_is_rejected(self, repo, make_doc):
        await repo.create(make_doc(target=_file("conv-1", "r.html")))
        with pytest.raises(AlreadyExistsError):
            await repo.create(make_doc(target=_file("conv-1", "r.html")))

    @pytest.mark.parametrize(
        "other", [_file("conv-2", "r.html"), _file("conv-1", "s.html"), _todo("conv-1")]
    )
    async def test_a_file_in_another_place_or_a_record_is_a_different_target(
        self, repo, make_doc, other
    ):
        await repo.create(make_doc(target=_file("conv-1", "r.html")))
        theirs = await repo.create(make_doc(target=other))
        assert await repo.get_live_for_target(USER, other) == theirs

    async def test_a_revoked_link_does_not_block_a_fresh_mint(self, repo, make_doc):
        await repo.create(
            make_doc(
                user_id=U, target=_todo("t1", U), revoked=True, revoked_reason=RevokeReason.OWNER
            )
        )
        fresh = await repo.create(make_doc(user_id=U, target=_todo("t1", U)))
        assert await repo.get_by_slug(fresh.slug) is not None


class TestShortLinksCore:
    async def test_create_and_get_roundtrips(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))
        fetched = await repo.get(created.slug, user_id=OWNER)
        assert fetched == created

    async def test_get_is_scoped_to_user(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))
        assert await repo.get(created.slug, user_id=ATTACKER) is None
        assert await repo.get(created.slug, user_id=OWNER) is not None

    async def test_update_partial_and_delete(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER, target=_todo("t1", OWNER)))
        updated = await repo.update(
            created.slug,
            user_id=OWNER,
            update=ShortLinkUpdate(expires_at=datetime(2030, 1, 1, tzinfo=UTC)),
        )
        assert updated is not None
        assert updated.expires_at == datetime(2030, 1, 1, tzinfo=UTC)
        assert updated.target == _todo("t1", OWNER)  # untouched
        assert await repo.delete(created.slug, user_id=OWNER) is True
        assert await repo.get(created.slug, user_id=OWNER) is None


class TestShortLinksResolution:
    async def test_get_by_slug_is_global_unscoped(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))
        found = await repo.get_by_slug(created.slug)
        assert found is not None and found.user_id == OWNER

    async def test_get_by_slug_missing_returns_none(self, repo):
        assert await repo.get_by_slug("does-not-exist") is None


class TestShortLinksMintingIdempotency:
    async def test_get_live_for_target_returns_the_live_link(self, repo, make_doc):
        created = await repo.create(make_doc(target=_todo("t1")))
        found = await repo.get_live_for_target(USER, _todo("t1"))
        assert found is not None and found.slug == created.slug

    async def test_get_live_for_target_none_when_no_link(self, repo):
        assert await repo.get_live_for_target(USER, _todo("missing")) is None

    async def test_get_live_for_target_skips_revoked_link(self, repo, make_doc):
        await repo.create(
            make_doc(target=_todo("t1"), revoked=True, revoked_reason=RevokeReason.OWNER)
        )
        result = await repo.get_live_for_target(USER, _todo("t1"))
        assert result is None  # revoked link is dead — caller mints a fresh one

    async def test_get_live_for_target_never_returns_another_owners_link(self, repo, make_doc):
        await repo.create(make_doc(user_id=SOMEONE_ELSE, target=_todo("t1", SOMEONE_ELSE)))
        assert await repo.get_live_for_target(USER, _todo("t1", SOMEONE_ELSE)) is None

    async def test_target_types_do_not_share_a_live_link(self, repo, make_doc, pg_engine):
        await repo.create(make_doc(target=_todo("t1")))
        brief = RecordTarget(type=ShortLinkTargetType.BRIEFING, id=await _brief(pg_engine))
        other = await repo.create(make_doc(target=brief))
        found = await repo.get_live_for_target(USER, brief)
        assert found is not None and found.slug == other.slug


class TestShortLinksLatestForTarget:
    """The newest link tells whether the owner shares a target, stopped, or never started."""

    async def test_none_when_never_shared(self, repo):
        assert await repo.get_latest_for_target(USER, _todo("t1")) is None

    async def test_a_revoked_link_stays_the_newest_after_stopping(self, repo, make_doc):
        live = await repo.create(make_doc(target=_todo("t1")))
        await repo.revoke(USER, live.slug, RevokeReason.OWNER)

        latest = await repo.get_latest_for_target(USER, _todo("t1"))

        assert latest is not None and latest.slug == live.slug and latest.revoked

    async def test_re_sharing_makes_the_fresh_live_link_the_newest(self, repo, make_doc):
        old = make_doc(target=_todo("t1"), revoked=True, revoked_reason=RevokeReason.OWNER)
        old.created_at = datetime(2026, 1, 1, tzinfo=UTC)
        await repo.create(old)
        fresh = await repo.create(make_doc(target=_todo("t1")))

        latest = await repo.get_latest_for_target(USER, _todo("t1"))

        assert latest is not None and latest.slug == fresh.slug and not latest.revoked

    async def test_another_owners_link_is_never_the_latest(self, repo, make_doc):
        await repo.create(
            make_doc(
                user_id=SOMEONE_ELSE,
                target=_todo("t1", SOMEONE_ELSE),
                revoked=True,
                revoked_reason=RevokeReason.OWNER,
            )
        )
        assert await repo.get_latest_for_target(USER, _todo("t1", SOMEONE_ELSE)) is None


class TestShortLinksRevoke:
    async def test_revoke_by_owner_records_when_and_why(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))
        revoked = await repo.revoke(OWNER, created.slug, RevokeReason.ROTATED)
        assert revoked is not None
        found = await repo.get_by_slug(created.slug)
        assert found is not None and found.revoked is True
        assert found.revoked_reason is RevokeReason.ROTATED
        assert found.revoked_at is not None

    async def test_revoke_by_non_owner_fails(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))
        assert await repo.revoke(ATTACKER, created.slug, RevokeReason.OWNER) is None
        found = await repo.get_by_slug(created.slug)
        assert found is not None and found.revoked is False

    async def test_a_dead_link_is_not_revoked_again(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))
        await repo.revoke(OWNER, created.slug, RevokeReason.ROTATED)
        assert await repo.revoke(OWNER, created.slug, RevokeReason.OWNER) is None
        found = await repo.get_by_slug(created.slug)
        assert found is not None and found.revoked_reason is RevokeReason.ROTATED


class TestShortLinksDeletedTargets:
    async def test_live_links_to_the_named_targets_are_found_for_their_owner_only(
        self, repo, make_doc
    ):
        wanted = await repo.create(make_doc(user_id=OWNER, target=_todo("t1", OWNER)))
        await repo.create(make_doc(user_id=OWNER, target=_todo("t2", OWNER)))
        await repo.create(make_doc(user_id=OTHER, target=_todo("t1", OTHER)))
        dead = await repo.create(make_doc(user_id=OWNER, target=_todo("t3", OWNER)))
        await repo.revoke(OWNER, dead.slug, RevokeReason.OWNER)

        found = await repo.live_for_targets(OWNER, [_todo("t1", OWNER), _todo("t3", OWNER)])

        assert [link.slug for link in found] == [wanted.slug]

    async def test_live_links_to_files_and_records_are_found_together(self, repo, make_doc):
        report = await repo.create(make_doc(user_id=OWNER, target=_file("c1", "r.html")))
        todo = await repo.create(make_doc(user_id=OWNER, target=_todo("t1", OWNER)))
        await repo.create(make_doc(user_id=OWNER, target=_file("c2", "r.html")))

        found = await repo.live_for_targets(OWNER, [_file("c1", "r.html"), _todo("t1", OWNER)])

        assert sorted(link.slug for link in found) == sorted([report.slug, todo.slug])


class TestATargetsDeletion:
    """Deleting a target clears its key; the link stays to answer target_deleted."""

    @pytest.mark.parametrize("kind", list(RECORD_KINDS))
    async def test_a_deleted_record_leaves_its_link_naming_a_deleted_target(
        self, repo, make_doc, pg_engine, kind
    ):
        store, delete = RECORD_KINDS[kind]
        record_id = await store(pg_engine)
        target = RecordTarget.model_validate({"type": kind, "id": record_id})
        link = await repo.create(make_doc(target=target))
        assert (await repo.get_by_slug(link.slug)).target == target

        await _execute(pg_engine, delete, id=record_id)

        found = await repo.get_by_slug(link.slug)
        assert found is not None and not found.revoked
        assert found.target == DeletedTarget(type=kind)

    async def test_a_deleted_chat_leaves_its_file_links_with_their_paths(
        self, repo, make_doc, pg_engine
    ):
        link = await repo.create(make_doc(target=_file("conv-1", "r.html")))

        await _execute(pg_engine, "DELETE FROM conversations WHERE conversation_id = 'conv-1'")

        found = await repo.get_by_slug(link.slug)
        assert found is not None
        assert found.target == DeletedTarget(type=ShortLinkTargetType.WORKSPACE_FILE, path="r.html")

    async def test_live_links_to_several_deleted_targets_all_stay(self, repo, make_doc, pg_engine):
        links = [await repo.create(make_doc(target=_todo(name))) for name in ("t1", "t2")]

        await _execute(
            pg_engine,
            "DELETE FROM todos WHERE id = ANY(:ids)",
            ids=[_todo_id(name, USER) for name in ("t1", "t2")],
        )

        gone = DeletedTarget(type=ShortLinkTargetType.TODO_DELIVERABLE)
        assert [(await repo.get_by_slug(link.slug)).target for link in links] == [gone, gone]

    async def test_a_link_holds_only_its_own_kinds_key(self, repo, pg_engine):
        with pytest.raises(IntegrityError, match="target_shape"):
            await _execute(
                pg_engine,
                "INSERT INTO short_links (user_id, slug, target_type, target_todo_id)"
                " VALUES (:user, 'mixed', 'briefing', :todo)",
                user=USER,
                todo=_todo_id("t1", USER),
            )


class TestADeletedTargetsLink:
    async def test_a_link_to_a_deleted_file_keeps_its_path_and_a_deleted_record_has_none(
        self, repo, make_doc
    ):
        file = DeletedTarget(type=ShortLinkTargetType.WORKSPACE_FILE, path="r.html")
        record = DeletedTarget(type=ShortLinkTargetType.BRIEFING)

        kept = await repo.create(make_doc(target=file))
        bare = await repo.create(make_doc(target=record))

        assert (await repo.get_by_slug(kept.slug)).target == file
        assert (await repo.get_by_slug(bare.slug)).target == record


class TestShortLinksWorkspaceFilesInAConversation:
    async def test_are_the_owners_live_linked_files_in_that_conversation_only(self, repo, make_doc):
        for conversation_id, path in (("c1", "a.png"), ("c1", "b/c.md"), ("c2", "a.png")):
            await repo.create(make_doc(user_id=OWNER, target=_file(conversation_id, path)))
        await repo.create(make_doc(user_id=OWNER, target=_file("c10", "a.png")))
        await repo.create(make_doc(user_id=OTHER, target=_file("o1", "z.png")))
        await repo.create(make_doc(user_id=OWNER, target=_todo("c1", OWNER)))
        dead = await repo.create(make_doc(user_id=OWNER, target=_file("c1", "d.md")))
        await repo.revoke(OWNER, dead.slug, RevokeReason.OWNER)

        found = await repo.live_workspace_files_in(OWNER, "c1")

        assert sorted(found, key=lambda target: target.path) == [
            _file("c1", "a.png"),
            _file("c1", "b/c.md"),
        ]


class TestShortLinksUpdateLive:
    async def test_the_owner_changes_a_live_link(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))

        updated = await repo.update_live(
            OWNER, created.slug, ShortLinkUpdate(access=LinkAccess.PUBLIC)
        )

        assert updated is not None and updated.access is LinkAccess.PUBLIC
        found = await repo.get_by_slug(created.slug)
        assert found is not None and found.access is LinkAccess.PUBLIC

    async def test_another_users_link_is_left_alone(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))

        assert (
            await repo.update_live(ATTACKER, created.slug, ShortLinkUpdate(suspended=True)) is None
        )
        found = await repo.get_by_slug(created.slug)
        assert found is not None and found.suspended is False

    async def test_a_revoked_link_keeps_its_record(self, repo, make_doc):
        created = await repo.create(make_doc(user_id=OWNER))
        await repo.revoke(OWNER, created.slug, RevokeReason.ROTATED)

        assert (
            await repo.update_live(OWNER, created.slug, ShortLinkUpdate(access=LinkAccess.PUBLIC))
            is None
        )
        found = await repo.get_by_slug(created.slug)
        assert found is not None and found.access is LinkAccess.UNLISTED


class TestShortLinksSnapshots:
    def _snapshot(self, content_id: str, size: int = 10) -> LinkSnapshot:
        return LinkSnapshot(
            filename="r.html",
            mime="text/html",
            size_bytes=size,
            render=RenderMode.FRAME_ACTIVE,
            content_id=content_id,
        )

    async def test_the_content_origin_finds_only_the_live_link_pinning_a_snapshot(
        self, repo, make_doc
    ):
        cid = "c" * 26
        rotated = await repo.create(make_doc(snapshot=self._snapshot(cid), target=_todo("a")))
        await repo.revoke(USER, rotated.slug, RevokeReason.ROTATED)
        live = await repo.create(make_doc(snapshot=self._snapshot(cid), target=_todo("a")))

        found = await repo.get_live_by_content_id(cid)

        assert found is not None and found.slug == live.slug
        assert await repo.live_pins_content(cid)
        await repo.revoke(USER, live.slug, RevokeReason.OWNER)
        assert await repo.get_live_by_content_id(cid) is None
        assert not await repo.live_pins_content(cid)

    async def test_stored_bytes_sum_the_owners_live_published_snapshots(self, repo, make_doc):
        await repo.create(make_doc(snapshot=self._snapshot("a" * 26, 100), target=_todo("1")))
        await repo.create(make_doc(snapshot=self._snapshot("b" * 26, 50), target=_todo("2")))
        dead = await repo.create(make_doc(snapshot=self._snapshot("d" * 26, 7), target=_todo("3")))
        await repo.revoke(USER, dead.slug, RevokeReason.OWNER)
        unpublished = self._snapshot("e" * 26, 999).model_copy(update={"content_id": None})
        await repo.create(make_doc(snapshot=unpublished, target=_todo("4")))
        await repo.create(
            make_doc(
                user_id=OTHER, snapshot=self._snapshot("f" * 26, 1000), target=_todo("5", OTHER)
            )
        )

        assert await repo.stored_snapshot_bytes(USER) == 150
        assert await repo.stored_snapshot_bytes(NOBODY) == 0

    async def test_takedowns_count_per_owner(self, repo, make_doc):
        first = await repo.create(make_doc(target=_todo("1")))
        await repo.revoke(USER, first.slug, RevokeReason.TAKEDOWN)
        second = await repo.create(make_doc(target=_todo("2")))
        await repo.revoke(USER, second.slug, RevokeReason.OWNER)

        assert await repo.count_takedowns(USER) == 1

    async def test_takedowns_are_not_the_other_ways_a_link_ends(self, repo, make_doc):
        for name, reason in (
            ("1", RevokeReason.TAKEDOWN),
            ("2", RevokeReason.OWNER),
            ("3", RevokeReason.OWNER),
            ("4", RevokeReason.ROTATED),
        ):
            link = await repo.create(make_doc(target=_todo(name)))
            await repo.revoke(USER, link.slug, reason)
        await repo.create(make_doc(target=_todo("5")))

        assert await repo.count_takedowns(USER) == 1


class TestInsertUnlessTaken:
    """The mint inserts without raising, so neither conflict aborts a surrounding transaction."""

    async def test_a_free_slug_and_target_inserts(self, repo, make_doc):
        inserted = await repo.insert_unless_taken(make_doc(target=_todo("t1")))

        assert inserted is not None
        assert await repo.get_by_slug(inserted.slug) == inserted

    async def test_a_taken_slug_inserts_nothing(self, repo, make_doc):
        first = await repo.create(make_doc(target=_todo("t1")))

        assert await repo.insert_unless_taken(make_doc(slug=first.slug, target=_todo("t2"))) is None
        assert await repo.get_live_for_target(USER, _todo("t2")) is None

    async def test_a_target_with_a_live_link_inserts_nothing(self, repo, make_doc):
        live = await repo.create(make_doc(target=_file("conv-1", "r.html")))

        assert await repo.insert_unless_taken(make_doc(target=_file("conv-1", "r.html"))) is None
        assert await repo.get_live_for_target(USER, _file("conv-1", "r.html")) == live


class TestSnapshotColumns:
    def _snapshot(self) -> LinkSnapshot:
        return LinkSnapshot(
            filename="r.html",
            mime="text/html",
            size_bytes=10,
            render=RenderMode.FRAME_ACTIVE,
            content_id="c" * 26,
            digest="sha256:abc",
            has_thumbnail=True,
            max_access=LinkAccess.UNLISTED,
            published_at=datetime(2026, 11, 1, tzinfo=UTC),
        )

    async def test_a_snapshot_round_trips_and_can_be_replaced_or_cleared(self, repo, make_doc):
        created = await repo.create(make_doc(snapshot=self._snapshot()))
        assert created.snapshot == self._snapshot()

        moved = self._snapshot().model_copy(update={"content_id": "d" * 26})
        replaced = await repo.update_live(USER, created.slug, ShortLinkUpdate(snapshot=moved))
        cleared = await repo.update_live(USER, created.slug, ShortLinkUpdate(snapshot=None))

        assert replaced is not None and replaced.snapshot == moved
        assert cleared is not None and cleared.snapshot is None

    async def test_an_update_without_a_snapshot_keeps_it(self, repo, make_doc):
        created = await repo.create(make_doc(snapshot=self._snapshot()))

        updated = await repo.update_live(USER, created.slug, ShortLinkUpdate(suspended=True))

        assert updated is not None and updated.snapshot == self._snapshot()

    async def test_pinned_snapshots_include_revoked_links_but_not_other_owners(
        self, repo, make_doc
    ):
        rotated = await repo.create(make_doc(snapshot=self._snapshot(), target=_todo("a")))
        await repo.revoke(USER, rotated.slug, RevokeReason.ROTATED)
        await repo.create(make_doc(target=_todo("b")))
        await repo.create(make_doc(user_id=OTHER, snapshot=self._snapshot()))

        assert await repo.pinned_snapshots(USER) == [self._snapshot()]

    async def test_a_snapshot_whose_bytes_were_never_published_pins_nothing(self, repo, make_doc):
        unpublished = self._snapshot().model_copy(update={"content_id": None})
        await repo.create(make_doc(snapshot=unpublished, target=_todo("a")))
        await repo.create(make_doc(snapshot=self._snapshot(), target=_todo("b")))
        theirs = self._snapshot().model_copy(update={"content_id": "z" * 26})
        await repo.create(make_doc(user_id=OTHER, snapshot=theirs))

        assert await repo.pinned_snapshots(USER) == [self._snapshot()]

    async def test_a_rejection_and_a_restriction_round_trip(self, repo, make_doc):
        snapshot = self._snapshot().model_copy(
            update={
                "content_id": None,
                "rejected": PublishRejection.TOO_LARGE,
                "restricted_by": ContentRestriction.EXECUTABLE,
                "max_access": LinkAccess.UNLISTED,
            }
        )

        created = await repo.create(make_doc(snapshot=snapshot))

        assert (await repo.get_by_slug(created.slug)).snapshot == snapshot
