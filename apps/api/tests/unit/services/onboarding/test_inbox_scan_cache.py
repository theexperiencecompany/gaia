"""The inbox-scan cache stores a non-empty scan under its (user, format) key for five minutes."""

from unittest.mock import AsyncMock, patch

from app.services.onboarding import inbox_scan_cache

EMAILS: list[dict[str, object]] = [{"id": "m1", "subject": "Invoice"}]


async def test_a_scan_is_cached_under_its_user_and_format_for_five_minutes() -> None:
    with patch.object(inbox_scan_cache, "set_cache", AsyncMock()) as set_cache:
        await inbox_scan_cache.put("u1", "full", EMAILS)

    set_cache.assert_awaited_once_with("onboarding:inbox_scan:u1:full", EMAILS, ttl=300)


async def test_an_empty_scan_is_not_cached() -> None:
    with patch.object(inbox_scan_cache, "set_cache", AsyncMock()) as set_cache:
        await inbox_scan_cache.put("u1", "full", [])

    set_cache.assert_not_awaited()


async def test_a_cached_scan_is_read_back_from_the_same_key() -> None:
    with patch.object(inbox_scan_cache, "get_cache", AsyncMock(return_value=EMAILS)) as get_cache:
        assert await inbox_scan_cache.get("u1", "full") == EMAILS

    get_cache.assert_awaited_once_with("onboarding:inbox_scan:u1:full")
