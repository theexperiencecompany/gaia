"""Unit tests for scripts.dump_device_protocol."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.dump_device_protocol import device_protocol_constants

REPO_ROOT = Path(__file__).resolve().parents[5]
GENERATED_PROTOCOL = (
    REPO_ROOT
    / "apps"
    / "android-bridge"
    / "core"
    / "src"
    / "main"
    / "resources"
    / "device-protocol.generated.json"
)


def test_device_protocol_constants_covers_all_frames_and_android_liveness() -> None:
    payload = device_protocol_constants()

    assert payload["androidPlatform"] == "android"
    assert payload["androidLiveness"] == {
        "heartbeatIntervalSeconds": 240.0,
        "heartbeatTimeoutSeconds": 540.0,
        "presenceTtlSeconds": 600,
    }
    assert payload["pairing"]["userCodeLength"] == 8
    assert payload["exec"]["maxOutputBytes"] == 1_000_000
    assert set(payload["frames"]) == {
        "ping",
        "pong",
        "hello",
        "eventsSubscribe",
        "event",
        "eventAck",
        "mcpOpen",
        "mcpOpened",
        "mcpClose",
        "mcpMsg",
        "mcpError",
        "revoke",
        "serverRemove",
        "execOpen",
        "execStarted",
        "execStdout",
        "execStderr",
        "execExit",
        "tunnelClosed",
        "wake",
    }


def test_committed_device_protocol_json_matches_script() -> None:
    assert GENERATED_PROTOCOL.is_file(), (
        f"Missing {GENERATED_PROTOCOL}; run `mise android:protocol`"
    )
    assert json.loads(GENERATED_PROTOCOL.read_text(encoding="utf-8")) == device_protocol_constants()
