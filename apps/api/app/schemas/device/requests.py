"""Request schemas for the device bridge (pairing, token exchange, servers)."""

from pydantic import BaseModel, Field

from app.constants.device_bridge import DEVICE_CAPABILITY_PATTERN, DeviceServerKind
from shared.py.analytics.catalog.properties import Identifier


class StartPairingRequest(BaseModel):
    """Daemon kicks off pairing, announcing itself (RFC 8628 device flow)."""

    name: str = Field(min_length=1, max_length=120, description="Human label for this device")
    platform: str | None = Field(default=None, max_length=60)
    daemon_version: str | None = Field(default=None, max_length=40)


class PollPairingRequest(BaseModel):
    """Daemon polls for the user's browser approval."""

    device_code: str = Field(min_length=1)


class ApprovePairingRequest(BaseModel):
    """The signed-in browser approves a pairing by its short user_code."""

    user_code: str = Field(min_length=1, max_length=32)


class SelfPairRequest(BaseModel):
    """An authenticated host pairs itself as a device in one call (no user_code).

    Requiring a JSON body is load-bearing: it forces a CORS preflight the
    allowlist rejects, which is the CSRF control for this cookie-authenticated
    route. Do not relax it to a GET or an empty body.
    """

    name: str = Field(min_length=1, max_length=120, description="Human label for this device")
    # Identifier-shaped (e.g. "darwin") so device:self_paired can carry it; a bad one 422s before pairing.
    platform: Identifier = Field(min_length=1, max_length=60)
    # Which host paired the device (e.g. "desktop"); stored on the row so the
    # agent and UI can prefer the always-on in-app device over a CLI daemon.
    client: Identifier = Field(min_length=1, max_length=20)
    daemon_version: str | None = Field(default=None, max_length=40)


class DeviceTokenRequest(BaseModel):
    """Daemon exchanges its refresh credential for a short-lived connect JWT."""

    refresh_token: str = Field(min_length=1)


class RegisterWakeTokenRequest(BaseModel):
    """Android app registers the push token used to wake it when the tunnel is down.

    Authenticated by the device connect JWT; there is no user session on the
    phone. FCM tokens are opaque and can be long, so the bound is generous.
    """

    token: str = Field(min_length=1, max_length=512)


class DeviceGrantRequest(BaseModel):
    """Grant one capability on a paired device.

    The value is validated against the catalog in the route (an unknown key is a
    400); the pattern and bounds here only reject obviously malformed input before
    it reaches the catalog lookup.
    """

    capability: str = Field(
        min_length=1,
        pattern=DEVICE_CAPABILITY_PATTERN,
        description="A capability key from GET /device/capabilities",
    )


class RegisterServerRequest(BaseModel):
    """Daemon registers (or re-registers) one exposed MCP server for this device.

    Authenticated by the device connect JWT, not a user session — the daemon owns
    the list of servers it exposes. ``server_key`` is stable per device.
    """

    server_key: str = Field(min_length=1, max_length=120, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    display_name: str = Field(min_length=1, max_length=120)
    # What the key resolves to on the device; defaults to "stdio" so older daemons
    # that don't send it keep registering.
    kind: DeviceServerKind = "stdio"
