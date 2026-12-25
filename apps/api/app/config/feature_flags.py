"""The feature flag registry: every flag GAIA evaluates is declared here, once.

A flag is a FeatureFlag member plus one FlagSpec entry in FEATURE_FLAGS. The
spec carries the dashboard description and the env default (read at call time,
so the setting stays the kill switch when PostHog cannot decide). A flag with a
user_toggle is user-facing: it is listed in Settings and a user's stored choice
beats the PostHog rollout, and it gets a second dashboard flag for free, the
kill switch named by kill_switch_key, which forces it off over every choice.
A flag without one is internal: evaluated by PostHog only, never exposed to
users, and a stored choice for it is ignored.
Evaluation lives in app/services/feature_flags.py.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from app.config.settings import settings


class FeatureFlag(StrEnum):
    """PostHog flag keys GAIA evaluates; member name is the code handle, value the dashboard key."""

    CODE_MODE = "CODE_MODE"
    TRIGGER_GATES = "TRIGGER_GATES"
    AGENT_LAB = "AGENT_LAB"
    ACCOUNT_DELETION = "ACCOUNT_DELETION"


# A separate boolean flag, not a value of the rollout flag: stored choices beat the
# rollout by design, so only a flag evaluated before them can override them.
KILL_SWITCH_SUFFIX = "_KILL"

#: Shown beside a killed flag's disabled switch in Settings.
KILL_SWITCH_REASON = "Paused for everyone while we fix a problem. Your choice is kept."


def kill_switch_key(flag: FeatureFlag) -> str:
    """Return the dashboard key that forces a user-facing flag off for everyone (<FLAG>_KILL)."""
    return f"{flag.value}{KILL_SWITCH_SUFFIX}"


class FeatureStage(StrEnum):
    """How finished a user-facing feature is, shown next to its toggle."""

    EXPERIMENTAL = "experimental"


@dataclass(frozen=True, kw_only=True)
class UserToggle:
    """The Settings copy for a flag users may switch themselves."""

    label: str
    description: str
    stage: FeatureStage


@dataclass(frozen=True, kw_only=True)
class FlagSpec:
    """One flag: its dashboard description, its default, and whether users may toggle it."""

    description: str
    default: Callable[[], bool]
    user_toggle: UserToggle | None = None


FEATURE_FLAGS: dict[FeatureFlag, FlagSpec] = {
    FeatureFlag.CODE_MODE: FlagSpec(
        description=(
            "Bash runs seed the `gaia.execute` client and mint a per-invocation "
            "token; off runs bash with no GAIA_EXECUTE_* env. On by default "
            "(see ENABLE_CODE_MODE)."
        ),
        default=lambda: settings.ENABLE_CODE_MODE,
    ),
    FeatureFlag.TRIGGER_GATES: FlagSpec(
        description=(
            "Kill switch for trigger gates: on, a confident skip from an enforced gate kind "
            "stops the run and records it as skipped; off, every gate is still evaluated and "
            "recorded but every run goes ahead (see ENABLE_TRIGGER_GATES)."
        ),
        default=lambda: settings.ENABLE_TRIGGER_GATES,
    ),
    FeatureFlag.AGENT_LAB: FlagSpec(
        description=(
            "Private agent lab runs Claude Code and OpenCode CLIs inside "
            "the per-user E2B sandbox, controllable from chat. Off by default "
            "(see ENABLE_AGENT_LAB)."
        ),
        default=lambda: settings.ENABLE_AGENT_LAB,
    ),
    FeatureFlag.ACCOUNT_DELETION: FlagSpec(
        description=(
            "People can delete their own account from Settings: locked at once, erased after "
            "14 days. Off hides the button and refuses the request; an account already waiting "
            "can still be restored and is still erased (see ENABLE_ACCOUNT_DELETION)."
        ),
        default=lambda: settings.ENABLE_ACCOUNT_DELETION,
    ),
}
