"""The browser and sandbox repositories on real Postgres: saved logins, task history, E2B sandboxes."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from cryptography.fernet import Fernet
from playwright.sync_api import StorageState
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.config.settings import settings
from app.constants.browser import BrowserEnd, BrowserLoginSource, BrowserSessionStatus
from app.db.repositories.browser_profiles import BrowserProfilesRepository
from app.db.repositories.browser_tasks import BrowserTasksRepository
from app.db.repositories.e2b_sandboxes import E2bSandboxesRepository
from app.models.browser_models import BrowserLoginProvenance
from app.models.browser_task_models import BrowserTaskDocument
from app.models.sandbox_models import E2bSandboxState, SandboxAcquisition
from app.services.browser import storage_persistence

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
THIRD = "6812f0b3c9a14e2b7d5a91ce"
IMPORTED = BrowserLoginProvenance(
    source=BrowserLoginSource.IMPORT, source_browser="Arc", source_ip="203.0.113.7"
)

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture(autouse=True)
async def _users(make_user: MakeUser, pg_engine: AsyncEngine) -> None:
    for user in (USER, OTHER, THIRD):
        await make_user(user)
        # Each user's browser tasks name a conversation of their own.
        await ensure_postgres_conversation(pg_engine, _conversation_of(user), user)


def _conversation_of(user_id: str) -> str:
    return f"conv-{user_id}"


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    """Run sql with the rollback triggers off, so a test can set updated_at itself."""
    async with engine.begin() as connection:
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        await connection.execute(text(sql), params)


class TestBrowserProfiles:
    @pytest.fixture
    def repo(self) -> BrowserProfilesRepository:
        return BrowserProfilesRepository()

    async def test_upsert_creates_then_replaces_the_blob_on_the_same_row(self, repo):
        assert await repo.get_for_domain(USER, "example.com") is None

        await repo.upsert_storage_state_blob(USER, "example.com", "blob-1")
        first = await repo.get_for_domain(USER, "example.com")
        await repo.upsert_storage_state_blob(USER, "example.com", "blob-2")
        second = await repo.get_for_domain(USER, "example.com")

        assert first is not None and second is not None
        assert (second.id, second.created_at) == (first.id, first.created_at)
        assert (first.storage_state_blob, second.storage_state_blob) == ("blob-1", "blob-2")
        assert second.updated_at is not None and first.updated_at is not None
        assert second.updated_at >= first.updated_at

    async def test_profiles_are_scoped_per_user_and_domain(self, repo):
        await repo.upsert_storage_state_blob(USER, "example.com", "blob-a")
        await repo.upsert_storage_state_blob(USER, "other.com", "blob-a-other")

        other = await repo.get_for_domain(USER, "other.com")
        assert other is not None and other.storage_state_blob == "blob-a-other"
        assert await repo.get_for_domain(OTHER, "example.com") is None

    async def test_delete_for_user_with_and_without_a_domain(self, repo):
        for user in (USER, OTHER):
            await repo.upsert_storage_state_blob(user, "example.com", "blob-1")
            await repo.upsert_storage_state_blob(user, "other.com", "blob-2")

        assert await repo.delete_for_user(USER, "example.com") == 1
        assert await repo.get_for_domain(USER, "other.com") is not None
        assert await repo.delete_for_user(USER) == 1
        assert await repo.get_for_domain(USER, "other.com") is None
        assert await repo.get_for_domain(OTHER, "example.com") is not None

    async def test_a_task_end_save_keeps_the_provenance_an_import_recorded(self, repo):
        await repo.upsert_storage_state_blob(USER, "example.com", "blob-1", IMPORTED)
        await repo.upsert_storage_state_blob(USER, "example.com", "blob-2")

        doc = await repo.get_for_domain(USER, "example.com")

        assert doc is not None
        assert (doc.storage_state_blob, doc.source, doc.source_browser, doc.source_ip) == (
            "blob-2",
            "import",
            "Arc",
            "203.0.113.7",
        )


class TestStoragePersistence:
    """Round-trips through the encryption layer, against the real repository."""

    @pytest.fixture(autouse=True)
    def encryption_key(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        monkeypatch.setattr(
            settings, "BROWSER_STATE_ENCRYPTION_KEY", Fernet.generate_key().decode(), raising=False
        )
        monkeypatch.setattr(storage_persistence, "_cipher", None)
        yield
        monkeypatch.setattr(storage_persistence, "_cipher", None)

    async def test_save_then_load_round_trips_and_encrypts_at_rest(self, pg_engine):
        state: StorageState = {
            "cookies": [{"name": "session", "value": "s3cr3t-token", "domain": "example.com"}],
            "origins": [],
        }

        await storage_persistence.save_storage_state(USER, "example.com", state)

        async with pg_engine.begin() as connection:
            blob = (
                await connection.execute(text("SELECT storage_state_blob FROM browser_profiles"))
            ).scalar_one()
        assert "s3cr3t-token" not in blob
        assert await storage_persistence.load_storage_state(USER, "example.com") == state

    async def test_forget_browser_logins_deletes_saved_state(self):
        await storage_persistence.save_storage_state(
            USER, "example.com", {"cookies": [], "origins": []}
        )

        assert await storage_persistence.forget_browser_logins(USER, "example.com") == 1
        assert await storage_persistence.load_storage_state(USER, "example.com") is None

    async def test_last_login_saved_on_counts_subdomains_and_never_lookalikes(self, pg_engine):
        repo = BrowserProfilesRepository()
        await repo.upsert_storage_state_blob(USER, "accounts.shopify.com", "blob")
        await repo.upsert_storage_state_blob(USER, "notshopify.com", "blob")
        saved = await repo.get_for_domain(USER, "accounts.shopify.com")
        assert saved is not None and saved.updated_at is not None
        await _execute(
            pg_engine,
            "UPDATE browser_profiles SET updated_at = :later WHERE domain = 'notshopify.com'",
            later=saved.updated_at + timedelta(hours=1),
        )

        assert (
            await storage_persistence.last_login_saved_on(USER, "shopify.com") == saved.updated_at
        )
        assert await storage_persistence.last_login_saved_on(OTHER, "shopify.com") is None


def _task(user_id: str = USER, **overrides: object) -> BrowserTaskDocument:
    fields: dict[str, object] = {
        "user_id": user_id,
        "conversation_id": _conversation_of(user_id),
        "task": "Find the cheapest flight",
        "status": BrowserSessionStatus.COMPLETED,
        "success": True,
        "session_id": "sess-1",
        "steps": 2,
        "step_goals": ["open", "search"],
        "step_screenshots": ["s/1.png", "s/2.png"],
        "created_at": datetime(2026, 11, 1, tzinfo=UTC),
    }
    fields.update(overrides)
    return BrowserTaskDocument.model_validate(fields)


class TestBrowserTasks:
    @pytest.fixture
    def repo(self) -> BrowserTasksRepository:
        return BrowserTasksRepository()

    async def test_a_task_reads_back_with_its_ordered_steps(self, repo):
        created = await repo.create(_task(end=BrowserEnd.RUN_FAILED, success=False))

        assert await repo.get(created.id, user_id=USER) == created
        assert created.step_goals == ["open", "search"]

    async def test_recent_tasks_are_the_users_own_newest_first_up_to_the_limit(self, repo):
        for day in (1, 3, 2):
            await repo.create(
                _task(task=f"day {day}", created_at=datetime(2026, 11, day, tzinfo=UTC))
            )
        await repo.create(_task(OTHER))

        recent = await repo.list_recent_for_user(USER, limit=2)

        assert [t.task for t in recent] == ["day 3", "day 2"]

    async def test_latest_handoff_on_reads_the_newest_handoff_on_that_domain(self, repo):
        await repo.create(
            _task(
                task="old", handoff_domain="bank.com", created_at=datetime(2026, 11, 1, tzinfo=UTC)
            )
        )
        await repo.create(
            _task(
                task="new", handoff_domain="bank.com", created_at=datetime(2026, 11, 2, tzinfo=UTC)
            )
        )
        await repo.create(
            _task(
                task="elsewhere",
                handoff_domain="shop.com",
                created_at=datetime(2026, 11, 3, tzinfo=UTC),
            )
        )

        latest = await repo.latest_handoff_on(USER, "bank.com")

        assert latest is not None and latest.task == "new"
        assert await repo.latest_handoff_on(OTHER, "bank.com") is None


def _acquisition(user_id: str, *, sandbox_id: str, when: datetime) -> SandboxAcquisition:
    return SandboxAcquisition(
        user_id=user_id,
        sandbox_id=sandbox_id,
        template_id="tmpl-1",
        shard_id=0,
        workspace_version=1,
        last_canary_ts=when.isoformat(),
        timestamp=when,
    )


class TestE2bSandboxes:
    @pytest.fixture
    def repo(self) -> E2bSandboxesRepository:
        return E2bSandboxesRepository()

    async def test_a_second_acquisition_increments_and_keeps_created_at(self, repo):
        first = datetime(2026, 11, 1, tzinfo=UTC)
        await repo.record_acquisition(_acquisition(USER, sandbox_id="sbx-1", when=first))
        await repo.record_acquisition(
            _acquisition(USER, sandbox_id="sbx-2", when=first + timedelta(hours=1))
        )

        doc = await repo.get_for_user(USER)

        assert doc is not None
        assert (doc.sandbox_id, doc.state, doc.total_invocations) == (
            "sbx-2",
            E2bSandboxState.ACTIVE,
            2,
        )
        assert (doc.created_at, doc.last_used_at) == (first, first + timedelta(hours=1))
        assert doc.last_canary_ts == (first + timedelta(hours=1)).isoformat()

    async def test_pause_touch_and_death(self, repo):
        now = datetime.now(UTC)
        await repo.record_acquisition(_acquisition(USER, sandbox_id="sbx-1", when=now))

        await repo.mark_paused(USER, timestamp=now)
        await repo.touch_last_used(USER, timestamp=now + timedelta(minutes=1))
        paused = await repo.get_for_user(USER)
        await repo.mark_dead(USER, sandbox_id=None, timestamp=now + timedelta(minutes=2))
        dead = await repo.get_for_user(USER)

        assert paused is not None and (paused.state, paused.paused_at) == (
            E2bSandboxState.PAUSED,
            now,
        )
        assert paused.last_used_at == now + timedelta(minutes=1)
        assert dead is not None and dead.state == E2bSandboxState.DEAD

    @pytest.mark.regression
    async def test_marking_a_superseded_sandbox_dead_leaves_its_replacement_alone(self, repo):
        now = datetime.now(UTC)
        await repo.record_acquisition(_acquisition(USER, sandbox_id="stale", when=now))
        await repo.record_acquisition(_acquisition(USER, sandbox_id="replacement", when=now))

        await repo.mark_dead(USER, sandbox_id="stale", timestamp=now)

        doc = await repo.get_for_user(USER)
        assert doc is not None and (doc.sandbox_id, doc.state) == (
            "replacement",
            E2bSandboxState.ACTIVE,
        )

    async def test_marking_the_current_sandbox_dead_by_id_kills_it(self, repo):
        now = datetime.now(UTC)
        await repo.record_acquisition(_acquisition(USER, sandbox_id="current", when=now))

        await repo.mark_dead(USER, sandbox_id="current", timestamp=now)

        doc = await repo.get_for_user(USER)
        assert doc is not None and doc.state == E2bSandboxState.DEAD

    async def test_pausing_and_touching_one_users_sandbox_leaves_the_others_alone(self, repo):
        now = datetime.now(UTC)
        await repo.record_acquisition(_acquisition(USER, sandbox_id="mine", when=now))
        await repo.record_acquisition(_acquisition(OTHER, sandbox_id="theirs", when=now))

        await repo.mark_paused(USER, timestamp=now + timedelta(minutes=1))
        await repo.touch_last_used(USER, timestamp=now + timedelta(minutes=2))

        theirs = await repo.get_for_user(OTHER)
        assert theirs is not None
        assert (theirs.state, theirs.paused_at, theirs.last_used_at) == (
            E2bSandboxState.ACTIVE,
            None,
            now,
        )

    async def test_a_sandbox_last_used_exactly_at_the_cutoff_is_not_yet_idle(self, repo):
        cutoff = datetime.now(UTC)
        await repo.record_acquisition(_acquisition(USER, sandbox_id="edge", when=cutoff))

        assert await repo.find_idle_user_ids(cutoff=cutoff) == []

    async def test_idle_and_keep_warm_scans_skip_the_dead(self, repo):
        cutoff = datetime.now(UTC) - timedelta(days=7)
        await repo.record_acquisition(
            _acquisition(USER, sandbox_id="idle", when=cutoff - timedelta(days=1))
        )
        await repo.record_acquisition(
            _acquisition(OTHER, sandbox_id="fresh", when=datetime.now(UTC))
        )
        await repo.record_acquisition(
            _acquisition(THIRD, sandbox_id="dead", when=cutoff - timedelta(days=1))
        )
        await repo.mark_dead(THIRD, sandbox_id=None, timestamp=cutoff - timedelta(days=1))

        assert await repo.find_idle_user_ids(cutoff=cutoff) == [USER]
        assert sorted(await repo.find_live_user_ids_on_template("tmpl-1")) == sorted([USER, OTHER])
        assert await repo.find_live_user_ids_on_template("tmpl-2") == []
        assert await repo.sandbox_ids_for_user(USER) == ["idle"]
