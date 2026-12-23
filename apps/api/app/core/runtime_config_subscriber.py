"""One shared per-pod subscription to the runtime-config channel.

Credential writes publish on Redis so a Settings or setup-wizard save reaches
every pod: each applies the update through the service's own pod-local
invalidation. Whatever was saved while this pod was not listening is applied by
re-reading everything on each subscribe.
"""

import json
from typing import TypedDict, cast

from app.constants.log_tags import LogTag
from app.constants.providers import CredentialProviderName
from app.core.channel_listener import ChannelListener
from app.services.composio.auth_config_resolver import invalidate_auth_config_cache
from app.services.composio.instance_toolkits import load_instance_toolkits
from app.services.composio.user_toolkits import load_user_toolkits
from app.services.providers.provider_credentials_service import invalidate_locally
from app.services.runtime.config_updates import (
    COMPOSIO_AUTH_CONFIGS_SCOPE,
    INSTANCE_TOOLKITS_SCOPE,
    PROVIDER_SCOPE_PREFIX,
    RUNTIME_CONFIG_CHANNEL,
    USER_TOOLKITS_SCOPE,
)
from shared.py.wide_events import log, log_context


class _InvalidationPayload(TypedDict):
    """The published invalidation message this listener reads.

    Wire shape is one scope, as publish_config_update sends it.
    """

    scope: str


def _parse_scope(data: str | bytes) -> str | None:
    """Return the scope named in a published payload, or None when malformed.

    A malformed message must never take the listener down: log loud, skip.
    """
    raw = data.decode(errors="replace") if isinstance(data, bytes) else data
    try:
        payload: object = json.loads(raw)
    except json.JSONDecodeError as e:
        log.warning(
            f"{LogTag.API} Malformed runtime-config update ignored",
            channel=RUNTIME_CONFIG_CHANNEL,
            error=str(e),
        )
        return None
    # Validated into the declared shape once, at this boundary, rather than read
    # off a bare json.loads dict.
    parsed: _InvalidationPayload | None = (
        cast(_InvalidationPayload, payload)
        if isinstance(payload, dict) and "scope" in payload
        else None
    )
    scope = parsed.get("scope") if parsed else None
    return scope if isinstance(scope, str) else None


# The scope a credential save publishes, per provider; any other provider: scope is unknown.
_PROVIDER_SCOPES: dict[str, CredentialProviderName] = {
    f"{PROVIDER_SCOPE_PREFIX}{provider}": provider for provider in CredentialProviderName
}


async def _apply_update(data: str | bytes) -> None:
    """Apply one remote invalidation under its own wide-event boundary."""
    scope = _parse_scope(data)
    async with log_context("runtime_config_update", runtime_config={"scope": scope}):
        # The same pod-local drop a save runs on the saving pod, so the next
        # read here re-reads Postgres and rebuilds its clients.
        if scope == COMPOSIO_AUTH_CONFIGS_SCOPE:
            invalidate_auth_config_cache()
        elif scope == INSTANCE_TOOLKITS_SCOPE:
            await load_instance_toolkits()
        elif scope == USER_TOOLKITS_SCOPE:
            await load_user_toolkits()
        elif scope is not None and scope in _PROVIDER_SCOPES:
            invalidate_locally(_PROVIDER_SCOPES[scope])
        else:
            log.warning(
                f"{LogTag.API} Runtime-config update with unknown scope ignored",
                channel=RUNTIME_CONFIG_CHANNEL,
                scope=scope,
            )
            return
        log.info(f"{LogTag.API} Applied runtime-config update from another pod")


async def _reload_everything() -> None:
    """Re-read all runtime configuration: a missed update names no scope, and a built client never expires."""
    for provider in CredentialProviderName:
        invalidate_locally(provider)
    invalidate_auth_config_cache()
    await load_instance_toolkits()
    await load_user_toolkits()


runtime_config_listener = ChannelListener(
    "runtime_config_subscription",
    RUNTIME_CONFIG_CHANNEL,
    _apply_update,
    catch_up=_reload_everything,
)
