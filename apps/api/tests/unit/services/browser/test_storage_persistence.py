"""Tests for encrypted browser-login persistence — save/load/forget and the encryption-key contract.

The storage layer Fernet-encrypts a Playwright storage_state per (user, domain);
load/save round-trip through the repository, and forget removes the record.
These pin the happy paths plus the fail-loud behavior on a missing/invalid key
(never a silent fallback).
"""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from cryptography.fernet import Fernet
from playwright.sync_api import StorageState
import pytest

from app.browser_host.storage_state_types import OriginState
from app.config.settings import settings
from app.db.repositories.browser_profiles import browser_profile_repository
from app.services.browser import storage_persistence as sp
from app.services.browser.storage_persistence import (
    load_storage_state,
    save_storage_state,
)
from tests.helpers import captured_wide_event


class _Profiles:
    """The saved-login repository, in memory: one encrypted blob per (user, domain)."""

    def __init__(self) -> None:
        self.blobs: dict[tuple[str, str], str] = {}

    async def get_for_domain(self, user_id: str, domain: str) -> MagicMock | None:
        blob = self.blobs.get((user_id, domain))
        return None if blob is None else MagicMock(storage_state_blob=blob, domain=domain)

    async def upsert_storage_state_blob(
        self, user_id: str, domain: str, blob: str, provenance: object = None
    ) -> None:
        self.blobs[(user_id, domain)] = blob


@pytest.fixture(autouse=True)
def profiles(monkeypatch: pytest.MonkeyPatch) -> _Profiles:
    store = _Profiles()
    monkeypatch.setattr(browser_profile_repository, "get_for_domain", store.get_for_domain)
    monkeypatch.setattr(
        browser_profile_repository, "upsert_storage_state_blob", store.upsert_storage_state_blob
    )
    return store


@pytest.fixture(autouse=True)
def _key_and_state(monkeypatch: pytest.MonkeyPatch) -> str:
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "BROWSER_STATE_ENCRYPTION_KEY", key)
    monkeypatch.setattr(settings, "BROWSER_PERSIST_LOGINS", True)
    sp._cipher = None
    return key


def _storage_state() -> StorageState:
    return {
        "cookies": [{"name": "sid", "value": "abc", "domain": "example.com", "path": "/"}],
        "origins": [],
    }


async def test_save_then_load_round_trips_encrypted(profiles: _Profiles) -> None:
    await save_storage_state("u1", "example.com", _storage_state())
    blob = profiles.blobs[("u1", "example.com")]
    # At rest it's the encrypted blob, not the raw cookies. Quoted, because the
    # bare letters turn up in random base64 ciphertext; a quote never does.
    assert '"sid"' not in blob

    loaded = await load_storage_state("u1", "example.com")
    assert loaded["cookies"][0]["name"] == "sid"


def test_domain_candidates_walk_up_to_the_registrable_pair() -> None:
    assert sp._domain_candidates("www.a.example.com") == [
        "www.a.example.com",
        "a.example.com",
        "example.com",
    ]
    assert sp._domain_candidates("example.com") == ["example.com"]
    assert sp._domain_candidates("localhost") == ["localhost"]


async def test_load_falls_back_to_the_parent_domains_login(
    monkeypatch: pytest.MonkeyPatch, profiles: _Profiles
) -> None:
    """An imported .example.com cookie is saved under example.com; a task at www still gets it."""
    await save_storage_state("u1", "example.com", _storage_state())
    get_for_domain = AsyncMock(side_effect=profiles.get_for_domain)
    monkeypatch.setattr(browser_profile_repository, "get_for_domain", get_for_domain)

    loaded = await load_storage_state("u1", "www.example.com")

    assert loaded is not None
    assert loaded["cookies"][0]["name"] == "sid"
    assert [c.args[1] for c in get_for_domain.await_args_list] == ["www.example.com", "example.com"]


async def test_the_saved_login_time_follows_the_same_domains_a_load_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: check_access read subdomains while a load reads parents, so an imported parent login looked missing."""
    saved = datetime(2026, 12, 1, tzinfo=UTC)

    async def get_for_domain(user_id: str, domain: str) -> MagicMock | None:
        return MagicMock(updated_at=saved) if (user_id, domain) == ("u1", "google.com") else None

    monkeypatch.setattr(browser_profile_repository, "get_for_domain", get_for_domain)

    assert await sp.login_saved_on_for_loading("u1", "console.cloud.google.com") == saved
    assert await sp.login_saved_on_for_loading("u1", "example.org") is None


async def test_load_none_when_nothing_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_profile_repository, "get_for_domain", AsyncMock(return_value=None))
    assert await load_storage_state("u1", "example.com") is None


async def test_load_drops_the_row_and_returns_none_when_the_blob_is_undecryptable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A blob encrypted under a rotated BROWSER_STATE_ENCRYPTION_KEY must not brick every future task for this user+domain -- an unreadable blob is "nothing to seed with", same as no record at all."""
    record = MagicMock(storage_state_blob="not-a-valid-fernet-token", domain="example.com")
    monkeypatch.setattr(
        browser_profile_repository, "get_for_domain", AsyncMock(return_value=record)
    )
    delete = AsyncMock(return_value=1)
    monkeypatch.setattr(browser_profile_repository, "delete_for_user", delete)

    loaded = await load_storage_state("u1", "example.com")

    assert loaded is None
    delete.assert_awaited_once_with("u1", "example.com")


async def test_an_unreadable_saved_login_is_a_warning_naming_its_domain_and_the_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = MagicMock(storage_state_blob="not-a-valid-fernet-token", domain="example.com")
    monkeypatch.setattr(
        browser_profile_repository, "get_for_domain", AsyncMock(return_value=record)
    )
    monkeypatch.setattr(browser_profile_repository, "delete_for_user", AsyncMock())

    async with captured_wide_event() as event:
        await load_storage_state("u1", "example.com")

    [warning] = event["warnings"]
    assert "Saved browser login unreadable" in warning["msg"]
    assert warning["domain"] == "example.com"
    assert warning["error_type"] == "InvalidToken"


async def test_load_none_without_user_or_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    get_for_domain = AsyncMock()
    monkeypatch.setattr(browser_profile_repository, "get_for_domain", get_for_domain)

    # Missing user_id alone is enough to short-circuit, even with a valid domain.
    assert await load_storage_state("", "example.com") is None
    # Missing domain alone is enough to short-circuit, even with a valid user_id.
    assert await load_storage_state("u1", None) is None

    get_for_domain.assert_not_awaited()


async def test_save_noop_without_user_or_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    upsert = AsyncMock()
    monkeypatch.setattr(browser_profile_repository, "upsert_storage_state_blob", upsert)
    await save_storage_state("", "example.com", _storage_state())
    await save_storage_state("u1", None, _storage_state())
    upsert.assert_not_awaited()


async def test_save_noop_when_persistence_opted_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BROWSER_PERSIST_LOGINS", False)
    upsert = AsyncMock()
    monkeypatch.setattr(browser_profile_repository, "upsert_storage_state_blob", upsert)
    await save_storage_state("u1", "example.com", _storage_state())
    upsert.assert_not_awaited()


def test_missing_key_fails_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BROWSER_STATE_ENCRYPTION_KEY", None)
    sp._cipher = None
    with pytest.raises(ValueError) as exc_info:
        sp._get_cipher()
    assert str(exc_info.value) == "BROWSER_STATE_ENCRYPTION_KEY not configured in Infisical"
    # No cipher gets cached on the failure path.
    assert sp._cipher is None


async def test_forget_deletes_and_returns_count(monkeypatch: pytest.MonkeyPatch) -> None:
    delete = AsyncMock(return_value=1)
    monkeypatch.setattr(browser_profile_repository, "delete_for_user", delete)
    deleted = await sp.forget_browser_logins("u1", "example.com")
    assert deleted == 1
    delete.assert_awaited_once_with("u1", "example.com")
    # no user -> 0 without a repository call
    monkeypatch.setattr(browser_profile_repository, "delete_for_user", AsyncMock())
    assert await sp.forget_browser_logins("", "example.com") == 0


@pytest.mark.unit
class TestCookieAppliesToHost:
    def test_leading_dot_matches_registrable_and_subdomains(self) -> None:
        assert sp._cookie_applies_to_host(".google.com", "google.com")
        assert sp._cookie_applies_to_host(".google.com", "accounts.google.com")
        assert sp._cookie_applies_to_host(".google.com", "mail.google.com")

    def test_leading_dot_does_not_match_a_different_registrable(self) -> None:
        # notgoogle.com must NOT match .google.com — endswith without the dot bug.
        assert not sp._cookie_applies_to_host(".google.com", "notgoogle.com")
        assert not sp._cookie_applies_to_host(".google.com", "evilgoogle.com")

    def test_host_only_matches_only_the_exact_host(self) -> None:
        assert sp._cookie_applies_to_host("accounts.google.com", "accounts.google.com")
        assert not sp._cookie_applies_to_host("accounts.google.com", "mail.google.com")
        assert not sp._cookie_applies_to_host("accounts.google.com", "google.com")


@pytest.mark.unit
class TestSplitStorageStateByHost:
    def test_apex_site_keyed_by_its_host(self) -> None:
        state = {
            "cookies": [{"name": "s", "value": "1", "domain": ".github.com"}],
            "origins": [{"origin": "https://github.com", "localStorage": []}],
        }
        slices = sp.split_storage_state_by_host(state)  # type: ignore[arg-type]  # passes a plain dict literal in place of the StorageState TypedDict
        assert set(slices) == {"github.com"}
        assert slices["github.com"]["cookies"][0]["name"] == "s"
        assert slices["github.com"]["origins"][0]["origin"] == "https://github.com"

    def test_shared_domain_cookie_lands_in_every_subdomain_slice(self) -> None:
        state = {
            "cookies": [
                {"name": "SID", "value": "shared", "domain": ".google.com"},
                {"name": "host_only", "value": "acc", "domain": "accounts.google.com"},
            ],
            "origins": [
                {"origin": "https://accounts.google.com", "localStorage": []},
                {"origin": "https://mail.google.com", "localStorage": []},
            ],
        }
        slices = sp.split_storage_state_by_host(state)  # type: ignore[arg-type]  # passes a plain dict literal in place of the StorageState TypedDict
        assert set(slices) == {"google.com", "accounts.google.com", "mail.google.com"}

        # The shared .google.com session cookie must be seeded on every host a
        # task might start on — otherwise a Gmail task starting on mail.google.com
        # loads a slice with no session and silently isn't logged in.
        for host in ("google.com", "accounts.google.com", "mail.google.com"):
            names = {c["name"] for c in slices[host]["cookies"]}
            assert "SID" in names, host

        # The host-only cookie stays put — it must NOT leak into mail's slice.
        assert "host_only" in {c["name"] for c in slices["accounts.google.com"]["cookies"]}
        assert "host_only" not in {c["name"] for c in slices["mail.google.com"]["cookies"]}

    def test_export_with_no_cookies_key_still_splits_its_origins(self) -> None:
        """Still yield an origin's slice when a localStorage-only export omits cookies entirely."""
        state = {"origins": [{"origin": "https://github.com", "localStorage": []}]}

        slices = sp.split_storage_state_by_host(state)  # type: ignore[arg-type]  # passes a plain dict literal in place of the StorageState TypedDict

        assert set(slices) == {"github.com"}
        assert slices["github.com"]["cookies"] == []

    def test_export_with_no_origins_key_still_splits_its_cookies(self) -> None:
        """A cookies-only export omits origins entirely."""
        state = {"cookies": [{"name": "s", "value": "1", "domain": ".github.com"}]}

        slices = sp.split_storage_state_by_host(state)  # type: ignore[arg-type]  # passes a plain dict literal in place of the StorageState TypedDict

        assert set(slices) == {"github.com"}
        assert slices["github.com"]["origins"] == []

    def test_entries_missing_their_domain_or_origin_are_ignored(self) -> None:
        """Neither crash the split nor create a junk slice for a cookie with no domain or an origin entry with no origin URL."""
        state = {
            "cookies": [
                {"name": "good", "value": "1", "domain": "github.com"},
                {"name": "orphan", "value": "2"},
            ],
            "origins": [
                {"origin": "https://github.com", "localStorage": []},
                {"localStorage": []},
            ],
        }

        slices = sp.split_storage_state_by_host(state)  # type: ignore[arg-type]  # passes a plain dict literal in place of the StorageState TypedDict

        assert set(slices) == {"github.com"}
        assert [c["name"] for c in slices["github.com"]["cookies"]] == ["good"]
        assert [o["origin"] for o in slices["github.com"]["origins"]] == ["https://github.com"]


async def _saved(profiles: _Profiles, domain: str) -> StorageState:
    record = await profiles.get_for_domain("u1", domain)
    assert record is not None
    return sp._decrypt_state(record.storage_state_blob)


_TOKEN_ORIGIN: OriginState = {
    "origin": "https://example.com",
    "localStorage": [{"name": "t", "value": "1"}],
}


async def test_a_save_that_reports_nothing_about_an_origin_keeps_its_saved_storage(
    profiles: _Profiles,
) -> None:
    """Regression: a run ending on another site saved origins=[] over the user's saved token."""
    await save_storage_state("u1", "example.com", {"cookies": [], "origins": [_TOKEN_ORIGIN]})

    await save_storage_state("u1", "example.com", _storage_state())

    saved = await _saved(profiles, "example.com")
    assert saved["cookies"] == _storage_state()["cookies"]
    assert saved["origins"] == [_TOKEN_ORIGIN]


async def test_a_save_that_reports_an_origin_replaces_it_even_with_nothing(
    profiles: _Profiles,
) -> None:
    await save_storage_state("u1", "example.com", {"cookies": [], "origins": [_TOKEN_ORIGIN]})
    cleared: OriginState = {"origin": "https://example.com", "localStorage": []}

    await save_storage_state("u1", "example.com", {"cookies": [], "origins": [cleared]})

    assert (await _saved(profiles, "example.com"))["origins"] == [cleared]


async def test_a_save_over_an_unreadable_record_keeps_nothing_of_it(profiles: _Profiles) -> None:
    profiles.blobs[("u1", "example.com")] = "not-a-fernet-token"

    await save_storage_state("u1", "example.com", _storage_state())

    assert await _saved(profiles, "example.com") == _storage_state()


class TestImportBrowserProfile:
    async def test_saves_one_login_per_host(self, monkeypatch: pytest.MonkeyPatch) -> None:
        saved: dict[tuple[str, str], object] = {}
        monkeypatch.setattr(
            browser_profile_repository,
            "upsert_storage_state_blob",
            AsyncMock(side_effect=lambda u, d, b, prov=None: saved.__setitem__((u, d), b)),
        )
        state = {
            "cookies": [
                {"name": "a", "value": "1", "domain": ".github.com"},
                {"name": "b", "value": "2", "domain": ".x.com"},
            ],
            "origins": [],
        }
        imported = await sp.import_browser_profile("user-1", state)  # type: ignore[arg-type]  # passes a plain dict literal in place of the StorageState TypedDict

        assert {host for host, _ in imported} == {"github.com", "x.com"}
        assert {d for _, d in saved} == {"github.com", "x.com"}

    async def test_records_provenance_on_each_host(self, monkeypatch: pytest.MonkeyPatch) -> None:
        upsert = AsyncMock()
        monkeypatch.setattr(browser_profile_repository, "upsert_storage_state_blob", upsert)
        state = {
            "cookies": [
                {"name": "a", "value": "1", "domain": ".github.com"},
                {"name": "b", "value": "2", "domain": ".x.com"},
            ],
            "origins": [],
        }
        await sp.import_browser_profile(
            "user-1",
            state,  # type: ignore[arg-type]  # passes a plain dict literal in place of the StorageState TypedDict
            source_browser="Arc",
            source_ip="203.0.113.7",
        )
        provenances = {call.args[1]: call.args[3] for call in upsert.await_args_list}
        assert set(provenances) == {"github.com", "x.com"}
        for prov in provenances.values():
            assert prov.source == "import"
            assert prov.source_browser == "Arc"
            assert prov.source_ip == "203.0.113.7"


def test_a_malformed_key_fails_loud_naming_the_setting_and_the_expected_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "BROWSER_STATE_ENCRYPTION_KEY", "not-a-fernet-key")
    sp._cipher = None

    with pytest.raises(ValueError) as exc_info:
        sp._get_cipher()

    assert str(exc_info.value).startswith(
        "BROWSER_STATE_ENCRYPTION_KEY is not a valid Fernet key "
        "(must be 32 url-safe base64-encoded bytes): "
    )
    assert exc_info.value.__cause__ is not None
    assert sp._cipher is None


async def test_states_that_leave_out_cookies_or_origins_still_merge(profiles: _Profiles) -> None:
    without_origins: Any = {"cookies": []}
    without_cookies: Any = {"origins": [_TOKEN_ORIGIN]}
    profiles.blobs[("u1", "example.com")] = sp._encrypt_state(without_origins)
    await save_storage_state("u1", "example.com", without_cookies)
    assert await _saved(profiles, "example.com") == {"cookies": [], "origins": [_TOKEN_ORIGIN]}

    await save_storage_state("u1", "example.com", without_origins)
    assert await _saved(profiles, "example.com") == {"cookies": [], "origins": [_TOKEN_ORIGIN]}


async def test_a_login_the_user_removed_is_not_written_back_by_a_browser_seeded_with_it(
    profiles: _Profiles,
) -> None:
    """Regression: removing a saved login while a browser seeded with it was open came undone when it closed."""
    rotated: StorageState = {"cookies": [], "origins": []}

    await sp.refresh_storage_state("u1", "example.com", rotated)

    assert ("u1", "example.com") not in profiles.blobs


async def test_a_kept_login_takes_its_seeded_browser_s_rotated_state(profiles: _Profiles) -> None:
    rotated: StorageState = {"cookies": [], "origins": []}
    await save_storage_state("u1", "example.com", rotated)
    before = profiles.blobs[("u1", "example.com")]

    await sp.refresh_storage_state("u1", "example.com", rotated)

    assert profiles.blobs[("u1", "example.com")] != before
