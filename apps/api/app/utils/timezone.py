"""Canonical timezone module — the single source of truth for the API.

Timezones bite because a bare str can secretly be an IANA name, a fixed
offset, "UTC", "" or None. Timezone is always valid (constructed only via
parse/try_parse), so .tzinfo always resolves. Bare str survives only at the
database/HTTP/LangGraph-config boundaries.

Two distinct concepts: home timezone (where the user lives; drives "now",
notifications, todos, and the default for a new schedule; resolved by
resolve_home_timezone) and schedule timezone (the zone one specific cron
fires in; defaults to home at creation, independent thereafter).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone as _timezone, tzinfo as _tzinfo
from enum import Enum
import functools
import re
from typing import Annotated
from zoneinfo import ZoneInfo, available_timezones

from pydantic import AfterValidator

from app.constants.log_tags import LogTag
from app.models.agent_config import AgentRunConfig, read_agent_configurable
from shared.py.wide_events import log


# ``±HH:MM`` fixed-offset form (e.g. "+05:30", "-08:00").
@functools.cache
def _known_zone_names() -> frozenset[str]:
    """Read the tz database's key list once; membership never touches the filesystem."""
    return frozenset(available_timezones())


_OFFSET_RE = re.compile(r"^(?P<sign>[+-])(?P<hours>\d{2}):(?P<minutes>\d{2})$")


def _offset_value(total_seconds: int) -> str:
    """Render a whole-second UTC offset as a canonical ±HH:MM string."""
    sign = "+" if total_seconds >= 0 else "-"
    total_seconds = abs(total_seconds)
    return f"{sign}{total_seconds // 3600:02d}:{total_seconds % 3600 // 60:02d}"


def _canonical_from_tzinfo(tz: _tzinfo) -> str:
    """Best canonical string for an arbitrary tzinfo (IANA key or offset)."""
    key = getattr(tz, "key", None)  # ZoneInfo exposes its IANA name here
    if key:
        return str(key)
    if tz is UTC:
        return "UTC"
    offset = tz.utcoffset(None)
    return _offset_value(int(offset.total_seconds())) if offset is not None else "UTC"


class Timezone:
    """An always-valid timezone: an IANA name, a fixed UTC offset, or UTC.

    There is no public way to hold an invalid Timezone — construct via
    :meth:parse / :meth:try_parse, so every consumer can rely on
    :attr:tzinfo resolving and never re-parse a raw string itself.
    """

    __slots__ = ("tzinfo", "value")

    value: str
    tzinfo: _tzinfo

    def __init__(self, value: str, tzinfo: _tzinfo) -> None:
        # Construct through parse()/try_parse()/utc(); these guarantee validity.
        self.value = value
        self.tzinfo = tzinfo

    @classmethod
    def utc(cls) -> Timezone:
        """Return the UTC timezone."""
        return cls("UTC", UTC)

    @classmethod
    def parse(cls, raw: str | _tzinfo | Timezone | None) -> Timezone:
        """Parse any reasonable input into a Timezone.

        Accepts an existing Timezone (idempotent), a tzinfo, an IANA
        name, a ±HH:MM offset, "UTC", or None. Falls back to UTC
        (with a warning) for blank/unrecognized input, so format and
        notification paths never raise on a bad stored preference.
        """
        parsed = cls.try_parse(raw)
        if parsed is not None:
            return parsed
        if raw is not None and not isinstance(raw, (Timezone, _tzinfo)):
            log.warning(
                f"{LogTag.STARTUP} Timezone.parse: unrecognized timezone, using UTC", timezone=raw
            )
        return cls.utc()

    @classmethod
    def try_parse(cls, raw: str | _tzinfo | Timezone | None) -> Timezone | None:
        """Like :meth:parse but returns None for blank/invalid input.

        Distinguishes "no usable zone" from an explicit "UTC" (which yields
        Timezone.utc()) — required by :func:resolve_home_timezone.
        """
        if isinstance(raw, Timezone):
            return raw
        if raw is None:
            return None
        if isinstance(raw, _tzinfo):
            return cls(_canonical_from_tzinfo(raw), raw)
        candidate = raw.strip()
        if not candidate:
            return None
        if candidate.upper() == "UTC":
            return cls.utc()
        offset = _OFFSET_RE.match(candidate)
        if offset:
            return cls._from_offset(candidate, offset)
        return cls._from_zone_name(candidate)

    @classmethod
    def _from_offset(cls, candidate: str, match: re.Match[str]) -> Timezone | None:
        """±HH:MM → fixed-offset zone; None when out of range."""
        hours = int(match.group("hours"))
        minutes = int(match.group("minutes"))
        if hours > 23 or minutes > 59:
            return None
        sign = 1 if match.group("sign") == "+" else -1
        return cls(candidate, _timezone(sign * timedelta(hours=hours, minutes=minutes)))

    @classmethod
    def _from_zone_name(cls, candidate: str) -> Timezone | None:
        """IANA name to zone; None when the tz database does not list it.

        Membership is checked against the database's key list first, so an
        unknown name, a bad shape ("../x") or one too long for a path never
        touches the filesystem, and a read that fails on a real key raises.
        """
        if candidate not in _known_zone_names():
            return None
        return cls(candidate, ZoneInfo(candidate))

    @property
    def is_utc(self) -> bool:
        return self.value.upper() == "UTC"

    def now(self) -> datetime:
        """Return the current instant expressed in this zone (tz-aware)."""
        return datetime.now(self.tzinfo)

    def localize(self, instant: datetime) -> datetime:
        """Instant (any tz-aware datetime) re-expressed in this zone."""
        return instant.astimezone(self.tzinfo)

    def format(self, instant: datetime, fmt: str = "%I:%M %p %Z") -> str:
        """Render instant as local time, leading zero stripped ("9:05 AM")."""
        return self.localize(instant).strftime(fmt).lstrip("0")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Timezone) and other.value == self.value

    def __hash__(self) -> int:
        return hash(self.value)

    def __repr__(self) -> str:
        return f"Timezone({self.value!r})"

    def __str__(self) -> str:
        return self.value


def is_valid_timezone(raw: str | None) -> bool:
    """Whether raw is a usable IANA name or ±HH:MM offset ("UTC" ok)."""
    return Timezone.try_parse(raw) is not None


def _require_valid_timezone(raw: str) -> str:
    if not is_valid_timezone(raw):
        raise ValueError(f"unknown timezone {raw!r}: use an IANA name or a ±HH:MM offset")
    return raw


#: A timezone field's type: an IANA name or ±HH:MM offset, refused at the boundary otherwise.
ValidTimezone = Annotated[str, AfterValidator(_require_valid_timezone)]


def as_utc(dt: datetime | None) -> datetime | None:
    """Normalize a possibly-naive datetime (a naive value from storage or input) to UTC-aware."""
    return dt.replace(tzinfo=UTC) if dt and dt.tzinfo is None else dt


def age_since(moment: datetime, until: datetime | None = None) -> str:
    """How long moment was before until (default now), as whole hours and minutes ("72h5m")."""
    elapsed_minutes = int(((until or datetime.now(UTC)) - moment).total_seconds()) // 60
    hours, minutes = divmod(elapsed_minutes, 60)
    return f"{hours}h{minutes}m"


class TimezoneSource(str, Enum):
    """Which input produced a resolved home timezone (emitted for observability)."""

    USER_PROFILE = "user_profile"
    X_TIMEZONE_HEADER = "x_timezone_header"
    AGENT_CONFIG = "agent_config"
    FALLBACK_UTC = "fallback_utc"


@dataclass(frozen=True, slots=True)
class ResolvedTimezone:
    """Result of resolving a user's home timezone."""

    timezone: Timezone
    source: TimezoneSource
    should_heal: bool  # write the resolved zone back to user.timezone (DB)


def resolve_home_timezone(stored: str | None, header: str | None) -> ResolvedTimezone:
    """Apply the one home-timezone precedence rule, pure and side-effect-free.

    A real (non-UTC) stored user.timezone wins; else a valid non-UTC header
    wins (should_heal tells the caller to backfill the DB); else a genuine
    stored "UTC", else UTC.
    """
    stored_tz = Timezone.try_parse(stored)
    if stored_tz is not None and not stored_tz.is_utc:
        return ResolvedTimezone(stored_tz, TimezoneSource.USER_PROFILE, should_heal=False)

    header_tz = Timezone.try_parse(header)
    if header_tz is not None and not header_tz.is_utc:
        return ResolvedTimezone(header_tz, TimezoneSource.X_TIMEZONE_HEADER, should_heal=True)

    return ResolvedTimezone(
        stored_tz or Timezone.utc(), TimezoneSource.FALLBACK_UTC, should_heal=False
    )


def home_timezone_from_config(config: AgentRunConfig) -> Timezone:
    """Home timezone from a LangGraph configurable (agent runs).

    The agent config carries a ±HH:MM user_timezone set at run assembly.
    Falls back to UTC with a loud warning — the silent-UTC drift that fires
    scheduled work at the wrong hour.
    """
    raw = read_agent_configurable(config).user_timezone
    if raw:
        log.set(timezone_source=TimezoneSource.AGENT_CONFIG.value, user_timezone=raw)
        return Timezone.parse(raw)
    log.set(timezone_source=TimezoneSource.FALLBACK_UTC.value, user_timezone="+00:00")
    log.warning(
        f"{LogTag.STARTUP} home_timezone_from_config: no user_timezone in config; using UTC"
    )
    return Timezone.utc()


def format_local_time(
    instant: datetime, timezone_name: str | None, fmt: str = "%I:%M %p %Z"
) -> str:
    """Render instant (tz-aware) as local time in timezone_name.

    Convenience wrapper over Timezone.parse(...).format(...) for the many
    string-in callers (notifications); offset-aware and never raises.
    """
    return Timezone.parse(timezone_name).format(instant, fmt)


def is_within_local_daytime(
    instant: datetime, timezone_name: str | None, start_hour: int, end_hour: int
) -> bool:
    """Whether instant falls inside [start_hour, end_hour) local time."""
    local_hour = Timezone.parse(timezone_name).localize(instant).hour
    return start_hour <= local_hour < end_hour


# Commonly used timezone constants for convenience.
TIMEZONE_UTC = UTC
TIMEZONE_KOLKATA = "Asia/Kolkata"
TIMEZONE_NEW_YORK = "America/New_York"
TIMEZONE_LONDON = "Europe/London"
TIMEZONE_TOKYO = "Asia/Tokyo"
