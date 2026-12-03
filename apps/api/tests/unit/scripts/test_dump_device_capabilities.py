"""Unit tests for scripts.dump_device_capabilities."""

from __future__ import annotations

import json
from pathlib import Path

from app.constants.device_bridge import ANDROID_SERVER_KEY
from shared.py.device.capabilities import SERVER_KEY, dump_capabilities_payload

REPO_ROOT = Path(__file__).resolve().parents[5]
GENERATED_CAPABILITIES = (
    REPO_ROOT
    / "apps"
    / "android-bridge"
    / "core"
    / "src"
    / "main"
    / "resources"
    / "device-capabilities.generated.json"
)


def test_payload_carries_version_server_key_and_counts() -> None:
    payload = dump_capabilities_payload()

    assert payload["version"] == 1
    assert payload["serverKey"] == ANDROID_SERVER_KEY
    assert payload["serverKey"] == SERVER_KEY
    assert len(payload["tools"]) == 38
    assert len(payload["special"]) == 2
    assert len(payload["events"]) == 12


def test_payload_names_every_event_by_its_grant_key() -> None:
    payload = dump_capabilities_payload()

    for event in payload["events"]:
        assert event["key"] == f"events.{event['eventType']}"


def test_committed_device_capabilities_json_matches_script() -> None:
    assert GENERATED_CAPABILITIES.is_file(), (
        f"Missing {GENERATED_CAPABILITIES}; run `mise android:capabilities`"
    )
    assert (
        json.loads(GENERATED_CAPABILITIES.read_text(encoding="utf-8"))
        == dump_capabilities_payload()
    )
