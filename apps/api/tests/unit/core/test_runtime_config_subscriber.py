"""Unit tests for the runtime-config subscriber (cross-pod invalidation).

The credential service publishes provider-scope updates on the runtime config
channel; this listener applies each through pod-local invalidation without
publishing itself, ignores malformed payloads, and never takes boot down.
"""

import json
from unittest.mock import patch

import pytest

from app.constants.log_tags import LogTag
from app.constants.providers import CredentialProviderName
from app.core import runtime_config_subscriber as subscriber_module
from app.services.runtime.config_updates import RUNTIME_CONFIG_CHANNEL, USER_TOOLKITS_SCOPE
from tests.helpers import DroppingPubSub, WideEventRecorder, captured_wide_event, subscriptions


@pytest.fixture
def applied(monkeypatch) -> list[str]:
    """Record invalidate_locally calls.

    The fan-out itself is covered by the provider-credentials-service tests; these
    pin the listener's wiring.
    """
    calls: list[str] = []

    def _record(*providers: str) -> None:
        calls.extend(providers)

    monkeypatch.setattr(subscriber_module, "invalidate_locally", _record)
    return calls


# ---------------------------------------------------------------------------
# payload parsing + dispatch
# ---------------------------------------------------------------------------


async def test_valid_payload_applies_invalidation(applied: list[str]) -> None:
    await subscriber_module._apply_update(json.dumps({"scope": "provider:openrouter"}))

    assert applied == ["openrouter"]


async def test_bytes_payload_is_decoded(applied: list[str]) -> None:
    await subscriber_module._apply_update(b'{"scope": "provider:gemini"}')

    assert applied == ["gemini"]


async def test_malformed_json_is_ignored_not_fatal(applied: list[str]) -> None:
    await subscriber_module._apply_update("not-json{")

    assert applied == []


async def test_non_provider_scope_is_ignored(applied: list[str]) -> None:
    await subscriber_module._apply_update(json.dumps({"scope": "something-else"}))

    assert applied == []


async def test_non_dict_payload_is_ignored(applied: list[str]) -> None:
    await subscriber_module._apply_update('["not", "an", "object"]')

    assert applied == []


async def test_a_list_naming_scope_is_not_a_payload(applied: list[str]) -> None:
    await subscriber_module._apply_update('["scope"]')

    assert applied == []


async def test_undecodable_bytes_are_replaced_not_fatal(applied: list[str]) -> None:
    await subscriber_module._apply_update(b'{"scope": "provider:gemini", "note": "g\xffx"}')

    assert applied == ["gemini"]


async def test_malformed_json_leaves_a_warning(applied: list[str]) -> None:
    async with captured_wide_event() as event:
        await subscriber_module._apply_update("not-json{")

    assert event["warnings"] == [
        {
            "msg": f"{LogTag.API} Malformed runtime-config update ignored",
            "channel": RUNTIME_CONFIG_CHANNEL,
            "error": "Expecting value: line 1 column 1 (char 0)",
        }
    ]


async def test_each_update_emits_its_scope_and_flags_an_unknown_one(
    applied: list[str],
) -> None:
    recorder = WideEventRecorder()
    with patch("shared.py.wide_events._loguru", recorder):
        await subscriber_module._apply_update(json.dumps({"scope": "something-else"}))

    event = recorder.event("runtime_config_update")
    assert event["runtime_config"] == {"scope": "something-else"}
    assert event["warnings"] == [
        {
            "msg": f"{LogTag.API} Runtime-config update with unknown scope ignored",
            "channel": RUNTIME_CONFIG_CHANNEL,
            "scope": "something-else",
        }
    ]


async def test_a_composio_auth_config_save_on_another_pod_drops_this_pods_set(
    applied: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    dropped: list[int] = []
    monkeypatch.setattr(
        subscriber_module, "invalidate_auth_config_cache", lambda: dropped.append(1)
    )

    await subscriber_module._apply_update(json.dumps({"scope": "composio_auth_configs"}))

    assert dropped == [1]
    assert applied == []


async def test_a_user_toolkit_save_on_another_pod_reloads_this_pods_definitions(
    applied: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    reloads: list[int] = []

    async def _reload() -> None:
        reloads.append(1)

    monkeypatch.setattr(subscriber_module, "load_user_toolkits", _reload)

    await subscriber_module._apply_update(json.dumps({"scope": USER_TOOLKITS_SCOPE}))

    assert reloads == [1]
    assert applied == []


# ---------------------------------------------------------------------------
# catching up
# ---------------------------------------------------------------------------


async def test_an_update_nobody_heard_is_applied_on_the_next_subscribe(
    applied: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A toolkit saved while the connection was down stayed missing here until a restart."""
    reloads: list[str] = []

    async def instance() -> None:
        reloads.append("instance")

    async def user() -> None:
        reloads.append("user")

    monkeypatch.setattr(subscriber_module, "load_instance_toolkits", instance)
    monkeypatch.setattr(subscriber_module, "load_user_toolkits", user)
    monkeypatch.setattr(
        subscriber_module, "invalidate_auth_config_cache", lambda: reloads.append("auth")
    )
    pubsub = DroppingPubSub([])

    with subscriptions(pubsub), pytest.raises(ConnectionError):
        await subscriber_module.runtime_config_listener._listen()

    assert pubsub.subscribed == [RUNTIME_CONFIG_CHANNEL]
    assert applied == list(CredentialProviderName)
    # The user toolkits load last: they may not shadow an instance one.
    assert reloads == ["auth", "instance", "user"]


async def test_a_heard_update_is_applied(
    applied: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    update = {"type": "message", "data": json.dumps({"scope": "provider:gemini"})}
    monkeypatch.setattr(subscriber_module.runtime_config_listener, "_catch_up", None)

    with subscriptions(DroppingPubSub([update])), pytest.raises(ConnectionError):
        await subscriber_module.runtime_config_listener._listen()

    assert applied == ["gemini"]
