"""Settings the browser host process reads, and nothing else.

The host renders attacker-controlled pages, so it never loads app.config.settings:
that would need the Infisical identity, which unlocks every production secret,
and dozens of fields the host never uses. The API and worker inherit these fields
through their own settings, so both sides read one declaration.
"""

import os
from typing import Annotated, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv
import httpx
from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.config.deployment import DeploymentKind
from app.constants.browser import BrowserEngine
from app.constants.fortress import (
    FORTRESS_DEFAULT_LANGUAGES,
    FORTRESS_DEFAULT_TIMEZONE,
    FORTRESS_REQUIRED_FIRST_LANGUAGE,
)
from app.utils.url_safety import http_origin

#: Obscura's own switch that lets it fetch loopback and private addresses.
OBSCURA_PRIVATE_NETWORK_ENV = "OBSCURA_ALLOW_PRIVATE_NETWORK"


class BrowserHostSettings(BaseSettings):
    """The browser host's configuration, read from its own environment only."""

    model_config = SettingsConfigDict(extra="ignore")

    # Declared once, at the top of the hierarchy: the API and worker settings inherit it.
    ENV: DeploymentKind = DeploymentKind.PRODUCTION

    # Interface the host binds. Loopback for a native run; the api image sets
    # 0.0.0.0, where the container sits on the internal network, port unpublished.
    BROWSER_HOST_BIND_ADDRESS: str = "127.0.0.1"
    # Port this process serves on when it runs as a browser host.
    BROWSER_HOST_PORT: int = 8930
    # Concurrent sessions one browser host accepts before it answers 429.
    BROWSER_HOST_MAX_SESSIONS: int = 200
    BROWSER_HOST_URL: str = "http://browser-host:8930"  # NOSONAR python:S5332 — internal docker service, plain HTTP on the private network by design (TLS terminates at the edge)
    # Where the user's sandbox reaches this host's token-gated /cdp route, from outside the
    # private network; unset when the sandbox shares it, and BROWSER_HOST_URL serves.
    BROWSER_HOST_SANDBOX_URL: str | None = None
    # Shared secret the API/worker must present to every host endpoint. Required
    # in production: the host renders attacker-controlled pages in the SAME
    # container, so a page could otherwise reach the control plane on localhost.
    BROWSER_HOST_KEY: str | None = None
    # Memory-based admission reading the cgroup's working set and limit: admits while
    # a new session's projected cost stays under HIGH_WATERMARK. LIMIT_MB pins the budget.
    BROWSER_HOST_MEMORY_LIMIT_MB: int | None = None
    BROWSER_HOST_MEMORY_HIGH_WATERMARK: float = 0.85
    # Run Chromium headed (under Xvfb) instead of --headless=new, for anti-bot.
    BROWSER_HOST_HEADED: bool = False
    # Which engine the host at BROWSER_HOST_URL runs: Obscura (a low-RAM Rust CDP
    # server) or Chromium (headless-shell). Browsers open on Chromium, at
    # BROWSER_CHROME_HOST_URL when this host runs Obscura.
    BROWSER_ENGINE: BrowserEngine = BrowserEngine.OBSCURA
    # Path to the Obscura binary; required when BROWSER_ENGINE=obscura (the gaia
    # image sets it via ENV). Missing it fails the host launch loud, no fallback.
    OBSCURA_BIN: str | None = None
    # How long Obscura gives a page's script phase before it stops running them.
    OBSCURA_SCRIPT_DEADLINE_SECONDS: int = 60
    # An engine over this many MB is replaced; the fresh one takes new sessions
    # while the old one drains. A safety bound on growth (patch 0033 keeps 60
    # churned sessions at ~170 MB); None disables it.
    BROWSER_ENGINE_RECYCLE_MB: int | None = 1500
    # Path to a Chromium/Chrome binary for BROWSER_ENGINE=chromium; a dev box points
    # it at any Chromium it has. Unset, the host resolves Playwright's headless shell,
    # or with BROWSER_HOST_FORTRESS the image's Fortress launcher.
    CHROMIUM_BIN: str | None = None
    # Off by default: run the Chromium engine as Fortress (a Chromium fork that sets the
    # fingerprint in C++) with the one pinned persona of app/constants/fortress.py, every
    # context presenting it. CHROMIUM_BIN then names Fortress's launcher, else the image's.
    BROWSER_HOST_FORTRESS: bool = False
    # Off by default: launch CHROMIUM_BIN, a full Chromium, as an ordinary Linux desktop
    # (app/constants/desktop_chromium.py). Uses the timezone and languages below.
    BROWSER_HOST_DESKTOP: bool = False
    # Off by default: download the Google Chrome of app/constants/google_chrome.py at startup
    # and launch it that same way. Needs the gaia-fortress image, whose Mesa and fonts it uses.
    BROWSER_HOST_GOOGLE_CHROME: bool = False
    # The persona's timezone and languages. A pinned timezone turns off Fortress's
    # egress-geo matching, so production sets both to its egress country's.
    FORTRESS_TIMEZONE: str = FORTRESS_DEFAULT_TIMEZONE
    FORTRESS_LANGUAGES: Annotated[tuple[str, ...], NoDecode] = FORTRESS_DEFAULT_LANGUAGES
    # Fortress's license, which its binary verifies offline at launch. The pinned
    # release runs its strongest engine with or without it (measured 2026-12-03).
    TILION_LICENSE_KEY: SecretStr | None = None
    # The proxy sites are reached through, http://[user:password@]host:port, checked at startup.
    # Several, apart by spaces, give each user one of their own; all should sit in FORTRESS_TIMEZONE.
    # The credentials stay in the host (app/browser_host/egress_proxy.py), off argv and logs.
    BROWSER_HOST_EGRESS_PROXY: SecretStr | None = None
    # Test-only: exact origins (scheme://host:port, comma-separated) a navigation may
    # reach though they resolve private, for the hermetic browser stack's fixture site.
    # Production refuses to boot with any set (see _no_private_reach_in_production).
    BROWSER_HOST_ALLOW_PRIVATE_ORIGINS: Annotated[frozenset[str], NoDecode] = frozenset()
    # Test-only: a PEM CA certificate both engines trust, for the hermetic stack's https
    # fixture site (a secret is typed only on https). Production refuses to boot with it set.
    BROWSER_HOST_TEST_CA_FILE: str | None = None

    @field_validator(
        "BROWSER_HOST_KEY", "TILION_LICENSE_KEY", "BROWSER_HOST_EGRESS_PROXY", mode="before"
    )
    @classmethod
    def _blank_key_is_unset(cls, v: str | None) -> str | None:
        # Compose spells an unset key ${BROWSER_HOST_KEY:-}, an empty string: that is no key.
        return v or None

    @field_validator("BROWSER_HOST_SANDBOX_URL", mode="before")
    @classmethod
    def _sandbox_url_over_https(cls, v: str | None) -> str | None:
        """Blank is unset; a set one is dialed over the internet with a session's token, so https only."""
        if not v:
            return None
        if httpx.URL(v).scheme != "https":
            raise ValueError(f"BROWSER_HOST_SANDBOX_URL must be an https URL, got {v!r}")
        return v

    @field_validator("FORTRESS_TIMEZONE", mode="before")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        # Compose spells an unset one ${FORTRESS_TIMEZONE:-}: blank is the persona's own.
        timezone = v or FORTRESS_DEFAULT_TIMEZONE
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"FORTRESS_TIMEZONE {timezone!r} is not an IANA timezone") from exc
        return timezone

    @field_validator("FORTRESS_LANGUAGES", mode="before")
    @classmethod
    def _en_us_first(cls, v: str | tuple[str, ...]) -> tuple[str, ...]:
        """Read the comma-separated list (blank is the persona's own); en-US must lead, or headers drift."""
        entries = v.split(",") if isinstance(v, str) else v
        languages = tuple(entry.strip() for entry in entries if entry.strip())
        languages = languages or FORTRESS_DEFAULT_LANGUAGES
        if languages[0] != FORTRESS_REQUIRED_FIRST_LANGUAGE:
            raise ValueError(
                f"FORTRESS_LANGUAGES must start with {FORTRESS_REQUIRED_FIRST_LANGUAGE}, got {v!r}"
            )
        return languages

    @field_validator("BROWSER_HOST_ALLOW_PRIVATE_ORIGINS", mode="before")
    @classmethod
    def _exact_origins(cls, v: str | frozenset[str]) -> frozenset[str]:
        """Read the list as exact origins: an entry with a path or query, or without its port, is refused."""
        entries = v.split(",") if isinstance(v, str) else v
        origins = {entry.strip() for entry in entries} - {""}
        for origin in origins:
            # Written exactly as http_origin writes it, or a path or a missing port slipped in.
            if http_origin(origin) != origin:
                raise ValueError(
                    f"{origin!r} is not an exact origin; write it as {http_origin(origin)!r}"
                )
        return frozenset(origins)

    @model_validator(mode="after")
    def _one_identity(self) -> Self:
        """Refuse two identities at once, or a desktop with no full Chromium to launch."""
        if self.BROWSER_HOST_GOOGLE_CHROME and (self.BROWSER_HOST_FORTRESS or self.CHROMIUM_BIN):
            raise ValueError(
                "BROWSER_HOST_GOOGLE_CHROME installs its own browser: unset "
                "BROWSER_HOST_FORTRESS and CHROMIUM_BIN"
            )
        if self.BROWSER_HOST_DESKTOP and self.BROWSER_HOST_FORTRESS:
            raise ValueError("BROWSER_HOST_DESKTOP and BROWSER_HOST_FORTRESS are both set")
        if self.BROWSER_HOST_DESKTOP and not self.CHROMIUM_BIN:
            raise ValueError("BROWSER_HOST_DESKTOP needs CHROMIUM_BIN, a full Chromium")
        return self

    @model_validator(mode="after")
    def _no_private_reach_in_production(self) -> Self:
        """Refuse to boot a production process that could browse to private addresses."""
        if self.ENV == DeploymentKind.PRODUCTION and self.BROWSER_HOST_TEST_CA_FILE:
            raise ValueError("BROWSER_HOST_TEST_CA_FILE is set but ENV=production")
        if self.ENV == DeploymentKind.PRODUCTION and self.BROWSER_HOST_ALLOW_PRIVATE_ORIGINS:
            raise ValueError("BROWSER_HOST_ALLOW_PRIVATE_ORIGINS is set but ENV=production")
        if self.ENV == DeploymentKind.PRODUCTION and os.environ.get(OBSCURA_PRIVATE_NETWORK_ENV):
            raise ValueError(f"{OBSCURA_PRIVATE_NETWORK_ENV} is set but ENV=production")
        return self


load_dotenv()
browser_host_settings = BrowserHostSettings()
