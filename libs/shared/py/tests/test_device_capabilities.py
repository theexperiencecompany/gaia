"""Tests for the Android bridge capability catalog."""

from __future__ import annotations

from shared.py.device.capabilities import (
    ALL_CAPABILITIES,
    ANDROID_EVENT_TYPES,
    ANDROID_TOOL_NAMES,
    CATALOG_VERSION,
    EVENT_CAPABILITIES,
    SERVER_KEY,
    SPECIAL_CAPABILITIES,
    TOOL_CAPABILITIES,
    dump_capabilities_payload,
    event_type_from_grant,
    get_capability,
    grant_key_for_event,
    is_android_tool_capability,
    is_known_capability,
)


def test_catalog_has_the_expected_counts_and_server_key() -> None:
    assert CATALOG_VERSION == 1
    assert SERVER_KEY == "android"
    assert len(TOOL_CAPABILITIES) == 38
    assert len(SPECIAL_CAPABILITIES) == 2
    assert len(EVENT_CAPABILITIES) == 12
    assert len(ALL_CAPABILITIES) == 52


def test_tool_names_tuple_matches_the_tool_dict_in_order() -> None:
    assert tuple(TOOL_CAPABILITIES) == ANDROID_TOOL_NAMES
    assert tuple(event.event_type for event in EVENT_CAPABILITIES.values()) == ANDROID_EVENT_TYPES


def test_every_tool_key_is_its_own_map_key_and_namespace_prefixed() -> None:
    for key, tool in TOOL_CAPABILITIES.items():
        assert key == tool.key
        assert key.startswith(f"{tool.namespace}_")
        assert tool.backend


def test_every_event_key_is_its_own_map_key_and_events_prefixed() -> None:
    for key, event in EVENT_CAPABILITIES.items():
        assert key == event.key
        assert key == f"events.{event.event_type}"


def test_special_keys_are_their_own_map_keys() -> None:
    for key, special in SPECIAL_CAPABILITIES.items():
        assert key == special.key
    assert set(SPECIAL_CAPABILITIES) == {"shell", "sms.otp"}


def test_works_locked_set_is_exactly_the_documented_exceptions() -> None:
    unlocked = {key for key, tool in TOOL_CAPABILITIES.items() if not tool.works_locked}
    assert unlocked == {
        "screen_read_tree",
        "screen_capture",
        "input_tap",
        "input_swipe",
        "input_type",
        "input_key",
        "apps_launch",
        "intent_send",
        "calls_place",
        "clipboard_read",
        "clipboard_write",
    }
    assert all(special.works_locked for special in SPECIAL_CAPABILITIES.values())
    assert all(event.works_locked for event in EVENT_CAPABILITIES.values())


def test_capability_lookup_helpers_agree_with_the_maps() -> None:
    assert get_capability("sms_send") is TOOL_CAPABILITIES["sms_send"]
    assert get_capability("events.sms.received") is EVENT_CAPABILITIES["events.sms.received"]
    assert get_capability("shell") is SPECIAL_CAPABILITIES["shell"]
    assert get_capability("not.a.capability") is None

    assert is_known_capability("files_read")
    assert not is_known_capability("files_teleport")
    assert is_android_tool_capability("files_read")
    assert not is_android_tool_capability("shell")
    assert not is_android_tool_capability("events.sms.received")


def test_event_grant_helpers_round_trip() -> None:
    assert grant_key_for_event("sms.received") == "events.sms.received"
    assert event_type_from_grant("events.sms.received") == "sms.received"
    assert event_type_from_grant("sms.received") is None
    assert event_type_from_grant("files_read") is None


def test_payload_uses_camel_case_and_one_entry_per_capability() -> None:
    payload = dump_capabilities_payload()

    assert payload["version"] == CATALOG_VERSION
    assert payload["serverKey"] == SERVER_KEY

    first_tool = payload["tools"][0]
    assert set(first_tool) == {
        "name",
        "namespace",
        "kind",
        "worksLocked",
        "backend",
        "setupHint",
        "description",
        "params",
    }
    first_param = first_tool["params"][0]
    assert set(first_param) == {
        "name",
        "jsonType",
        "description",
        "required",
        "enumValues",
    }

    first_event = payload["events"][0]
    assert set(first_event) == {
        "key",
        "eventType",
        "kind",
        "worksLocked",
        "description",
        "fields",
    }
    assert set(payload["special"][0]) == {"name", "kind", "worksLocked", "description"}


def test_payload_lists_every_capability_exactly_once() -> None:
    payload = dump_capabilities_payload()

    names = [tool["name"] for tool in payload["tools"]]
    assert len(names) == len(set(names)) == 38
    assert names == list(TOOL_CAPABILITIES)

    event_keys = [event["key"] for event in payload["events"]]
    assert event_keys == list(EVENT_CAPABILITIES)
