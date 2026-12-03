"""HIL treats run_on_device per device: its own key, and an Android phone always asks."""

from unittest.mock import AsyncMock, patch

import pytest

from app.models.hil_models import HILPreferences
from app.services.hil.policy import forces_ask, gated_tool_key, resolve_policy
from app.services.hil.tool_key import hil_tool_key

from .conftest import USER_ID, make_request, make_tool

MODULE = "app.services.hil.policy"
DEVICE = "app.services.hil.policy.get_active_device"


def _device(platform: str | None) -> AsyncMock:
    return AsyncMock(return_value=AsyncMock(platform=platform))


class TestPerDeviceKey:
    def test_run_on_device_keys_per_device(self) -> None:
        assert hil_tool_key("run_on_device", None, {"device_id": "d1"}) == "run_on_device:d1"

    def test_two_devices_never_share_a_key(self) -> None:
        assert hil_tool_key("run_on_device", None, {"device_id": "d1"}) != hil_tool_key(
            "run_on_device", None, {"device_id": "d2"}
        )

    @pytest.mark.parametrize("args", [None, {}, {"device_id": ""}, {"device_id": 7}])
    def test_without_a_usable_device_id_the_key_is_the_bare_name(self, args) -> None:
        assert hil_tool_key("run_on_device", None, args) == "run_on_device"

    def test_another_tool_with_a_device_id_arg_keeps_its_own_key(self) -> None:
        assert hil_tool_key("list_files", None, {"device_id": "d1"}) == "list_files"

    async def test_the_gate_stores_the_key_under_the_calls_device(self) -> None:
        request = make_request(
            name="run_on_device",
            args={"device_id": "d1", "command": "ls"},
            tool=make_tool(name="run_on_device"),
        )

        assert await gated_tool_key(request, USER_ID, "run_on_device") == "run_on_device:d1"

    async def test_a_never_ask_rule_on_one_device_does_not_cover_another(self) -> None:
        prefs = HILPreferences(mode="always_ask", tool_overrides={"run_on_device:d1": False})
        d1 = make_request(
            name="run_on_device",
            args={"device_id": "d1", "command": "ls"},
            tool=make_tool(name="run_on_device"),
        )
        d2 = make_request(
            name="run_on_device",
            args={"device_id": "d2", "command": "ls"},
            tool=make_tool(name="run_on_device"),
        )
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs)),
            patch(DEVICE, new=_device("darwin")),
            patch(f"{MODULE}.is_tool_destructive", new=AsyncMock(return_value=True)),
        ):
            assert await resolve_policy(d1, USER_ID, "run_on_device") == "allow"
            assert await resolve_policy(d2, USER_ID, "run_on_device") == "ask"


class TestAndroidAlwaysAsks:
    async def test_a_shell_on_an_android_phone_asks_even_when_hil_is_off(self) -> None:
        request = make_request(
            name="run_on_device",
            args={"device_id": "phone", "command": "ls"},
            tool=make_tool(name="run_on_device"),
        )
        with (
            patch(
                f"{MODULE}.get_hil_preferences",
                new=AsyncMock(return_value=HILPreferences(mode="always_allow")),
            ),
            patch(DEVICE, new=_device("android")),
        ):
            assert await resolve_policy(request, USER_ID, "run_on_device") == "ask"

    async def test_an_override_never_asks_does_not_lift_the_android_ask(self) -> None:
        prefs = HILPreferences(mode="always_allow", tool_overrides={"run_on_device:phone": False})
        request = make_request(
            name="run_on_device",
            args={"device_id": "phone", "command": "ls"},
            tool=make_tool(name="run_on_device"),
        )
        with (
            patch(f"{MODULE}.get_hil_preferences", new=AsyncMock(return_value=prefs)),
            patch(DEVICE, new=_device("android")),
        ):
            assert await resolve_policy(request, USER_ID, "run_on_device") == "ask"

    async def test_a_failed_device_lookup_fails_closed_to_ask(self) -> None:
        with patch(DEVICE, new=AsyncMock(side_effect=ConnectionError("db down"))):
            assert await forces_ask("run_on_device", {"device_id": "phone"}) is True

    async def test_a_desktop_shell_is_not_forced_to_ask(self) -> None:
        with patch(DEVICE, new=_device("darwin")):
            assert await forces_ask("run_on_device", {"device_id": "desk"}) is False

    async def test_another_tool_never_looks_the_device_up(self) -> None:
        lookup = AsyncMock()
        with patch(DEVICE, new=lookup):
            assert await forces_ask("list_files", {"device_id": "phone"}) is False
        lookup.assert_not_awaited()
