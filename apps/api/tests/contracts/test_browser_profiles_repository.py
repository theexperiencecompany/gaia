"""Contract tests for BrowserProfilesRepository (one saved login per user+domain)."""

from __future__ import annotations

from collections import Counter
import json
import uuid

from cryptography.fernet import Fernet
import pytest

from app.config.settings import settings
from app.db.repositories.browser_profiles import BrowserProfilesRepository
from app.models.browser_models import BrowserLoginProvenance
from app.scripts import credential_backfill
from app.services.browser import storage_persistence
from app.services.envelope.cipher import BrowserStateCell, CredentialPurpose
from app.services.envelope.sealing import CREDENTIAL_OPENED_AUDIT, audited_open
from tests.helpers import captured_wide_event


@pytest.fixture
def repo(raw_collection) -> BrowserProfilesRepository:
    return BrowserProfilesRepository()


@pytest.fixture
def encryption_key(monkeypatch, credential_key) -> str:
    """Return the Fernet key logins were saved under before envelope sealing; new saves seal under the user's data key."""
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "BROWSER_STATE_ENCRYPTION_KEY", key, raising=False)
    return key


class TestBrowserProfilesRepository:
    async def test_get_for_domain_is_none_before_any_write(self, repo):
        assert await repo.get_for_domain(f"u-{uuid.uuid4().hex}", "example.com") is None

    async def test_upsert_creates_then_replaces_blob(self, repo):
        user = f"u-{uuid.uuid4().hex}"
        await repo.upsert_storage_state_blob(user, "example.com", "blob-1")
        first = await repo.get_for_domain(user, "example.com")
        assert first is not None
        assert first.storage_state_blob == "blob-1"
        assert first.created_at is not None

        await repo.upsert_storage_state_blob(user, "example.com", "blob-2")
        second = await repo.get_for_domain(user, "example.com")
        assert second is not None
        assert second.id == first.id  # same record, not a duplicate
        assert second.storage_state_blob == "blob-2"
        assert second.created_at == first.created_at  # $setOnInsert did not overwrite it

    async def test_profiles_are_scoped_per_user_and_domain(self, repo):
        user_a = f"u-{uuid.uuid4().hex}"
        user_b = f"u-{uuid.uuid4().hex}"
        await repo.upsert_storage_state_blob(user_a, "example.com", "blob-a")
        await repo.upsert_storage_state_blob(user_a, "other.com", "blob-a-other")

        assert (await repo.get_for_domain(user_a, "other.com")).storage_state_blob == "blob-a-other"
        assert await repo.get_for_domain(user_b, "example.com") is None

    async def test_delete_for_user_scoped_to_domain(self, repo):
        user = f"u-{uuid.uuid4().hex}"
        await repo.upsert_storage_state_blob(user, "example.com", "blob-1")
        await repo.upsert_storage_state_blob(user, "other.com", "blob-2")

        deleted = await repo.delete_for_user(user, "example.com")
        assert deleted == 1
        assert await repo.get_for_domain(user, "example.com") is None
        assert await repo.get_for_domain(user, "other.com") is not None

    async def test_delete_for_user_without_domain_deletes_all(self, repo):
        user = f"u-{uuid.uuid4().hex}"
        await repo.upsert_storage_state_blob(user, "example.com", "blob-1")
        await repo.upsert_storage_state_blob(user, "other.com", "blob-2")

        deleted = await repo.delete_for_user(user)
        assert deleted == 2
        assert await repo.get_for_domain(user, "example.com") is None
        assert await repo.get_for_domain(user, "other.com") is None

    async def test_upsert_records_provenance_when_given(self, repo):
        user = f"u-{uuid.uuid4().hex}"
        await repo.upsert_storage_state_blob(
            user,
            "example.com",
            "blob-1",
            BrowserLoginProvenance(source="import", source_browser="Arc", source_ip="203.0.113.7"),
        )
        doc = await repo.get_for_domain(user, "example.com")
        assert doc is not None
        assert doc.source == "import"
        assert doc.source_browser == "Arc"
        assert doc.source_ip == "203.0.113.7"

    async def test_task_end_save_does_not_clobber_import_provenance(self, repo):
        # A later browsing-acquired save (provenance=None) must not wipe the
        # provenance an earlier import stamped on the same host.
        user = f"u-{uuid.uuid4().hex}"
        await repo.upsert_storage_state_blob(
            user,
            "example.com",
            "blob-1",
            BrowserLoginProvenance(source="import", source_browser="Arc", source_ip="203.0.113.7"),
        )
        await repo.upsert_storage_state_blob(user, "example.com", "blob-2")

        doc = await repo.get_for_domain(user, "example.com")
        assert doc is not None
        assert doc.storage_state_blob == "blob-2"
        assert doc.source == "import"
        assert doc.source_browser == "Arc"
        assert doc.source_ip == "203.0.113.7"


class TestStoragePersistence:
    """Round-trips through the encryption layer, against the real repository."""

    async def test_save_then_load_round_trips_and_encrypts_at_rest(
        self, repo, raw_collection, encryption_key
    ):
        user = f"u-{uuid.uuid4().hex}"
        domain = "example.com"
        state = {
            "cookies": [{"name": "session", "value": "s3cr3t-token", "domain": domain}],
            "origins": [
                {"origin": f"https://{domain}", "localStorage": [{"name": "k", "value": "v"}]}
            ],
        }

        await storage_persistence.save_storage_state(user, domain, state)

        raw_doc = await raw_collection.find_one({"user_id": user, "domain": domain})
        assert raw_doc is not None
        blob = raw_doc["storage_state_blob"]
        assert isinstance(blob, str)
        assert (
            "s3cr3t-token" not in blob
        )  # encryption actually happened, not stored as plaintext JSON

        loaded = await storage_persistence.load_storage_state(user, domain)
        assert loaded == state

    async def test_load_is_none_when_nothing_saved(self, raw_collection, encryption_key):
        assert (
            await storage_persistence.load_storage_state(f"u-{uuid.uuid4().hex}", "example.com")
            is None
        )

    async def test_load_and_save_no_op_without_domain(self, repo, encryption_key):
        user = f"u-{uuid.uuid4().hex}"
        assert await storage_persistence.load_storage_state(user, None) is None
        await storage_persistence.save_storage_state(user, None, {"cookies": [], "origins": []})
        assert await repo.get_for_domain(user, "example.com") is None

    async def test_save_respects_persist_opt_out(self, repo, encryption_key, monkeypatch):
        monkeypatch.setattr(settings, "BROWSER_PERSIST_LOGINS", False, raising=False)
        user = f"u-{uuid.uuid4().hex}"
        await storage_persistence.save_storage_state(
            user, "example.com", {"cookies": [], "origins": []}
        )
        assert await repo.get_for_domain(user, "example.com") is None

    async def test_forget_browser_logins_deletes_saved_state(self, raw_collection, encryption_key):
        user = f"u-{uuid.uuid4().hex}"
        await storage_persistence.save_storage_state(
            user, "example.com", {"cookies": [], "origins": []}
        )
        assert await storage_persistence.load_storage_state(user, "example.com") is not None

        deleted = await storage_persistence.forget_browser_logins(user, "example.com")
        assert deleted == 1
        assert await storage_persistence.load_storage_state(user, "example.com") is None


_STATE = {
    "cookies": [{"name": "session", "value": "s3cr3t", "domain": "example.com"}],
    "origins": [],
}


class TestSealedBrowserLogins:
    async def test_a_saved_login_is_sealed_at_rest_and_each_open_is_audited(
        self, raw_collection, encryption_key
    ):
        user = f"u-{uuid.uuid4().hex}"
        await storage_persistence.save_storage_state(user, "example.com", _STATE)

        stored = (await raw_collection.find_one({"user_id": user}))["storage_state_blob"]
        async with captured_wide_event() as event:
            assert await storage_persistence.load_storage_state(user, "example.com") == _STATE

        assert stored.startswith("v3.1.")
        [audit] = [a for a in event["audit"] if a["msg"] == CREDENTIAL_OPENED_AUDIT]
        assert audit == {
            "msg": CREDENTIAL_OPENED_AUDIT,
            "actor": user,
            "domain": "example.com",
            "purpose": CredentialPurpose.RUN,
            "outcome": "ok",
            "format": "v3",
            "key_id": 1,
        }

    async def test_a_login_copied_to_another_domain_or_user_does_not_open(
        self, repo, raw_collection, encryption_key
    ):
        user, other = (f"u-{uuid.uuid4().hex}" for _ in range(2))
        await storage_persistence.save_storage_state(user, "example.com", _STATE)
        stored = (await raw_collection.find_one({"user_id": user}))["storage_state_blob"]
        await repo.upsert_storage_state_blob(user, "evil.com", stored)
        await repo.upsert_storage_state_blob(other, "example.com", stored)

        assert await storage_persistence.load_storage_state(user, "evil.com") is None
        assert await storage_persistence.load_storage_state(other, "example.com") is None
        assert await repo.get_for_domain(user, "evil.com") is None

    async def test_a_login_saved_before_sealing_still_reads_and_the_backfill_seals_it(
        self, repo, raw_collection, encryption_key
    ):
        user = f"u-{uuid.uuid4().hex}"
        legacy = Fernet(encryption_key.encode()).encrypt(json.dumps(_STATE).encode()).decode()
        await repo.upsert_storage_state_blob(user, "example.com", legacy)
        await repo.upsert_storage_state_blob(user, "other.com", legacy)
        await repo.upsert_storage_state_blob(user, "broken.com", "not-a-fernet-token")
        await repo.upsert_storage_state_blob(user, "broken-too.com", "not-a-fernet-token")
        await repo.upsert_storage_state_blob(user, "sealed.com", "v3.1.already-sealed")
        assert await storage_persistence.load_storage_state(user, "example.com") == _STATE

        dry = Counter[tuple[str, str]]()
        await credential_backfill._backfill_browser(False, dry)
        assert dry == {
            (credential_backfill.BROWSER_STORE, "fernet"): 2,
            (credential_backfill.BROWSER_STORE, credential_backfill.UNREADABLE): 2,
            (credential_backfill.BROWSER_STORE, "v3"): 1,
        }
        assert (await repo.get_for_domain(user, "example.com")).storage_state_blob == legacy

        applied = Counter[tuple[str, str]]()
        async with captured_wide_event() as event:
            await credential_backfill._backfill_browser(True, applied)
        assert {a["purpose"] for a in event["audit"]} == {CredentialPurpose.BACKFILL}
        sealed = (await repo.get_for_domain(user, "example.com")).storage_state_blob
        assert sealed.startswith("v3.1.")
        cell = BrowserStateCell(user, "example.com")
        assert json.loads(await audited_open(cell, sealed, CredentialPurpose.RUN)) == _STATE
        again = Counter[tuple[str, str]]()
        await credential_backfill._backfill_browser(True, again)
        assert again == {
            (credential_backfill.BROWSER_STORE, "v3"): 3,
            (credential_backfill.BROWSER_STORE, credential_backfill.UNREADABLE): 2,
        }

    async def test_a_state_of_two_megabytes_seals_and_opens(self, raw_collection, encryption_key):
        user = f"u-{uuid.uuid4().hex}"
        big = {
            "cookies": [],
            "origins": [
                {
                    "origin": "https://example.com",
                    "localStorage": [{"name": "k", "value": "x" * 2_000_000}],
                }
            ],
        }
        await storage_persistence.save_storage_state(user, "example.com", big)
        assert await storage_persistence.load_storage_state(user, "example.com") == big

    async def test_a_login_saved_under_another_legacy_key_is_dropped_not_read(
        self, repo, raw_collection, encryption_key
    ):
        user = f"u-{uuid.uuid4().hex}"
        foreign = Fernet(Fernet.generate_key()).encrypt(json.dumps(_STATE).encode()).decode()
        await repo.upsert_storage_state_blob(user, "example.com", foreign)

        assert await storage_persistence.load_storage_state(user, "example.com") is None
        assert await repo.get_for_domain(user, "example.com") is None

    async def test_a_login_saved_before_sealing_is_dropped_when_no_legacy_key_is_set(
        self, repo, raw_collection, encryption_key, monkeypatch
    ):
        user = f"u-{uuid.uuid4().hex}"
        legacy = Fernet(encryption_key.encode()).encrypt(json.dumps(_STATE).encode()).decode()
        await repo.upsert_storage_state_blob(user, "example.com", legacy)
        monkeypatch.setattr(settings, "BROWSER_STATE_ENCRYPTION_KEY", None, raising=False)

        assert await storage_persistence.load_storage_state(user, "example.com") is None
        assert await repo.get_for_domain(user, "example.com") is None
