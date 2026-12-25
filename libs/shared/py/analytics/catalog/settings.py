"""Settings, profile, account and feature-flag events."""

from datetime import timedelta
from typing import ClassVar, Literal

from shared.py.analytics.catalog.base import ServerEvent, WebEvent
from shared.py.analytics.catalog.properties import Identifier

__all__ = [
    "AccountSettingChanged",
    "BriefChannelName",
    "BriefingScheduleChangedVia",
    "DailyBriefDaysName",
    "FeatureDiscovered",
    "FeatureFlagEvaluated",
    "FeatureToggled",
    "FlagFallbackReason",
    "InstructionsConflict",
    "InstructionsScopeKind",
    "InstructionsUpdated",
    "ProfileLinkCopied",
    "ProfileUpdated",
    "SettingsBriefingEditionsUpdated",
    "SettingsBriefingScheduleUpdated",
    "SettingsEmailTopicsToggled",
    "SettingsBriefsOffBlocked",
    "SettingsBriefsOffResolved",
    "SettingsChatChannelPriorityUpdated",
    "SettingsDesktopPreferenceChanged",
    "SettingsMascotUpdated",
    "SettingsNotificationsToggled",
    "SettingsPreferencesChanged",
    "SettingsQuietHoursUpdated",
    "SettingsThemeChanged",
]

#: Which kind of scope a set of standing instructions covers; never the integration's own id.
InstructionsScopeKind = Literal["global", "integration"]

FlagFallbackReason = Literal[
    "posthog_unconfigured", "evaluation_error", "flag_unevaluated", "killed", "user_choice"
]


class SettingsChatChannelPriorityUpdated(ServerEvent):
    """A user reordered which platform GAIA texts first; platform names and count only."""

    event: ClassVar[str] = "settings:chat_channel_priority_updated"
    budget_per_user_day: ClassVar[int] = 50

    first: Identifier
    count: int


class SettingsQuietHoursUpdated(ServerEvent):
    """A user changed their quiet hours: whether they are on and the local hours they span."""

    event: ClassVar[str] = "settings:quiet_hours_updated"
    budget_per_user_day: ClassVar[int] = 50

    enabled: bool
    start_hour: int
    end_hour: int


class SettingsMascotUpdated(ServerEvent):
    """A user saved their own GAIA: the look they gave it, never the name."""

    event: ClassVar[str] = "settings:mascot_updated"
    budget_per_user_day: ClassVar[int] = 50

    is_first: bool
    is_renamed: bool
    skin: Identifier
    accessory_count: int
    eye_style: Literal["smooth", "pixel"]
    has_eye_colour: bool


class SettingsNotificationsToggled(ServerEvent):
    """A user changed which notification channels are on."""

    event: ClassVar[str] = "settings:notifications_toggled"
    budget_per_user_day: ClassVar[int] = 10

    changed_channel_count: int
    channels_enabled: list[Identifier]
    channels_disabled: list[Identifier]


class SettingsEmailTopicsToggled(ServerEvent):
    """A user changed which sorts of email GAIA sends them."""

    event: ClassVar[str] = "settings:email_topics_toggled"
    budget_per_user_day: ClassVar[int] = 10

    topics_enabled: list[Identifier]
    topics_disabled: list[Identifier]


BriefingScheduleChangedVia = Literal["settings", "agent", "unsubscribe"]
#: The daily brief's weekdays: DailyBriefDays's values, kept equal by a test in apps/api.
DailyBriefDaysName = Literal["every_day", "weekdays"]
#: Where a brief goes beyond in-app: BriefChannel's values, kept equal by a test in apps/api.
BriefChannelName = Literal["email", "chat"]


class SettingsBriefingScheduleUpdated(ServerEvent):
    """A user changed their daily brief or weekly digest settings, in settings or by asking GAIA."""

    event: ClassVar[str] = "settings:briefing_schedule_updated"
    budget_per_user_day: ClassVar[int] = 20

    daily_enabled: bool
    daily_days: DailyBriefDaysName
    hour: int
    daily_channels: list[BriefChannelName]
    weekly_enabled: bool
    weekly_channels: list[BriefChannelName]
    via: BriefingScheduleChangedVia


class SettingsBriefingEditionsUpdated(ServerEvent):
    """A user chose which daily edition families their brief draws: how many off and favourited."""

    event: ClassVar[str] = "settings:briefing_editions_updated"
    budget_per_user_day: ClassVar[int] = 50

    editions_off: int
    editions_favourited: int
    editions_total: int


class SettingsBriefsOffBlocked(ServerEvent):
    """Turning briefs off was refused because workflows still deliver their results to the brief."""

    event: ClassVar[str] = "settings:briefs_off_blocked"
    budget_per_user_day: ClassVar[int] = 20

    workflow_count: int
    via: BriefingScheduleChangedVia


class SettingsBriefsOffResolved(ServerEvent):
    """Briefs were turned off after the user moved every brief-delivery workflow elsewhere."""

    event: ClassVar[str] = "settings:briefs_off_resolved"
    budget_per_user_day: ClassVar[int] = 20

    moved_to_now: int
    moved_to_silent: int
    via: BriefingScheduleChangedVia


class SettingsPreferencesChanged(ServerEvent):
    """A user changed a preference: onboarding answers, voice, or approval behaviour."""

    event: ClassVar[str] = "settings:preferences_changed"
    budget_per_user_day: ClassVar[int] = 50

    setting: Literal[
        "onboarding_preferences", "voice", "voice_star", "hil_approvals", "tool_approval"
    ]
    fields: list[Identifier] | None = None
    voice_id: Identifier | None = None
    is_starred: bool | None = None
    mode: Identifier | None = None
    tool_name: Identifier | None = None
    require_approval: bool | None = None


class SettingsDesktopPreferenceChanged(WebEvent):
    """A desktop-only preference changed over Electron IPC, which never reaches the API."""

    event: ClassVar[str] = "settings:desktop_preference_changed"
    budget_per_user_day: ClassVar[int] = 50

    setting: Literal["popup_shortcut", "app_icon", "wake_word"]
    app_icon_id: Identifier | None = None
    enabled: bool | None = None


class SettingsThemeChanged(WebEvent):
    """A user picked a theme in Settings; it is kept on the device, so the API never sees it."""

    event: ClassVar[str] = "settings:theme_changed"
    budget_per_user_day: ClassVar[int] = 50

    theme: Literal["system", "light", "dark"]


class ProfileUpdated(ServerEvent):
    """A user updated their profile."""

    event: ClassVar[str] = "profile:updated"
    budget_per_user_day: ClassVar[int] = 10

    changed_field_count: int
    has_picture_upload: bool | None = None


class ProfileLinkCopied(WebEvent):
    """A user copied their public profile card link."""

    event: ClassVar[str] = "profile:link_copied"
    budget_per_user_day: ClassVar[int] = 10

    holo_card_id: Identifier


class AccountSettingChanged(ServerEvent):
    """The agent changed an account setting through its account tools."""

    event: ClassVar[str] = "account:setting_changed"
    budget_per_user_day: ClassVar[int] = 10

    area: Literal["notifications", "preferences", "custom_instructions", "voice", "brief_app_rules"]


class FeatureDiscovered(WebEvent):
    """A user used a feature for the first time."""

    event: ClassVar[str] = "feature:discovered"
    budget_per_user_day: ClassVar[int] = 10

    feature: Literal["voice_agent", "workflows"]


class FeatureToggled(ServerEvent):
    """A user switched a user-facing flag in Settings."""

    event: ClassVar[str] = "feature:toggled"
    budget_per_user_day: ClassVar[int] = 50

    flag: Identifier
    enabled: bool


class FeatureFlagEvaluated(ServerEvent):
    """A flag resolved on a path PostHog never saw; the complement of $feature_flag_called."""

    event: ClassVar[str] = "feature_flag:evaluated"
    budget_per_user_day: ClassVar[int] = 10
    # Once per user, flag and reason a day; outlives the day it keys.
    at_most_once_ttl: ClassVar[timedelta | None] = timedelta(hours=48)

    flag: Identifier
    enabled: bool
    fallback_reason: FlagFallbackReason


class InstructionsUpdated(ServerEvent):
    """A set of standing instructions (global or one integration's) was saved or cleared."""

    event: ClassVar[str] = "instructions:updated"
    previous_names: ClassVar[tuple[str, ...]] = ("integration:instructions_updated",)
    budget_per_user_day: ClassVar[int] = 30

    scope_kind: InstructionsScopeKind
    # Who wrote it: "user" in Settings, or "agent" for GAIA's instructions tools.
    updated_by: Identifier
    cleared: bool


class InstructionsConflict(ServerEvent):
    """A standing-instructions save was refused because another write landed first."""

    event: ClassVar[str] = "instructions:conflict"
    budget_per_user_day: ClassVar[int] = 20

    scope_kind: InstructionsScopeKind
