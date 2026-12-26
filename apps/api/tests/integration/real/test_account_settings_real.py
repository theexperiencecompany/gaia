"""Account settings mutations against REAL Postgres.

Every applier behind the account tools runs its actual repository code path
into a real Postgres database (the autouse pg_engine fixture redirects the whole
repository layer). Only external SaaS seams are substituted — ElevenLabs for
voice validation — per the mock hierarchy: mock third-party APIs, never your
own persistence.

A user is seeded fresh per test; every assertion reads the user
back through the repository, not from a mock's call log.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.db.repositories.users import user_repository
from app.models.user_models import OnboardingPreferences, UserDocument
from app.services import account_settings, voice_service
from app.services.platform_link_service import (
    PlatformLinkService,
    disconnect_platform_account,
    start_platform_connect,
)
from app.utils.errors import AppError
from tests.helpers import present

pytestmark = pytest.mark.service

USER_ID = "6acc0dac0cc0a00000000001"


@pytest.fixture(autouse=True)
async def _user():
    await user_repository.delete(USER_ID)
    await user_repository.create(
        UserDocument(id=USER_ID, email="account-real@gaia.local", name="Real Infra", timezone="UTC")
    )
    await user_repository.update_onboarding_preferences(
        USER_ID, OnboardingPreferences(profession="Developer", response_style="casual")
    )
    yield
    await user_repository.delete(USER_ID)


async def stored_user() -> UserDocument:
    """Read the user back through the repository — assertions never trust mocks."""
    user = await user_repository.get(USER_ID)
    assert user is not None
    return user


class TestNotificationChannels:
    async def test_flags_persist_and_unset_channels_survive(self):
        await user_repository.set_channel_preferences(
            USER_ID, {"telegram": True, "email": True, "discord": True}
        )

        await account_settings.set_notification_channels(USER_ID, email=False)

        prefs = (await stored_user()).notification_channel_prefs
        # email flipped; telegram/discord untouched — the real row proves it.
        assert prefs is not None
        assert prefs["email"] is False
        assert prefs["telegram"] is True
        assert prefs["discord"] is True


class TestPreferences:
    async def test_style_patch_leaves_profession_intact_in_the_real_row(self):
        await account_settings.set_preferences(USER_ID, response_style="brief")

        onboarding = (await stored_user()).onboarding
        assert onboarding is not None
        assert onboarding.preferences is not None
        assert onboarding.preferences.response_style == "brief"
        assert onboarding.preferences.profession == "Developer"

    async def test_timezone_lands_on_the_root_field(self):
        await account_settings.set_preferences(USER_ID, timezone="Asia/Kolkata")

        assert (await stored_user()).timezone == "Asia/Kolkata"


class TestVoiceSelection:
    async def test_selected_voice_id_persists_through_the_real_validator(self):
        """Mock only the ElevenLabs data source; the real set_user_voice validation and repository write run."""
        canned_catalog = SimpleNamespace(
            voices=[SimpleNamespace(voice_id="v-real-1", name="Rachel", starred=False)],
            selected_voice_id=None,
        )
        with (
            patch.object(account_settings, "list_voices", return_value=canned_catalog),
            patch.object(
                voice_service,
                "get_elevenlabs_voices",
                return_value=[SimpleNamespace(voice_id="v-real-1")],
            ),
            patch.object(voice_service, "get_shared_voices", return_value=[]),
        ):
            result = await account_settings.select_voice(USER_ID, voice="Rachel")

        assert "Rachel" in result
        assert (await stored_user()).selected_voice_id == "v-real-1"

    async def test_unknown_voice_writes_nothing(self):
        canned_catalog = SimpleNamespace(voices=[], selected_voice_id=None)
        with (
            patch.object(account_settings, "list_voices", return_value=canned_catalog),
            patch.object(voice_service, "get_elevenlabs_voices", return_value=[]),
            patch.object(voice_service, "get_shared_voices", return_value=[]),
        ):
            with pytest.raises(AppError):
                await account_settings.select_voice(USER_ID, voice="Ghost")

        assert (await stored_user()).selected_voice_id is None


class TestLinkedAccounts:
    async def test_generate_link_returns_instructions_without_touching_the_row(self):
        response = await start_platform_connect(USER_ID, "telegram")

        assert response.auth_type == "manual"
        assert "/auth" in present(response.instructions)
        assert not (await stored_user()).platform_links

    async def test_disconnect_removes_the_link_from_the_real_row(self):
        # Seeded through the write path the bots use, so the entity cache and
        # the document agree before the disconnect is exercised.
        await user_repository.link_platform(
            USER_ID,
            "telegram",
            {"id": "tg-1", "username": "realuser"},
            datetime(2026, 8, 24, tzinfo=UTC),
        )
        linked = await PlatformLinkService.get_linked_platforms(USER_ID)
        assert "telegram" in linked  # seeded truth

        result = await disconnect_platform_account(USER_ID, "telegram")

        assert result.status == "disconnected"
        stored = await stored_user()
        assert "telegram" not in (stored.platform_links or {})
        assert "telegram" not in (stored.platform_links_connected_at or {})

    async def test_disconnect_of_an_unlinked_platform_raises_404(self):
        with pytest.raises(AppError):
            await disconnect_platform_account(USER_ID, "slack")
