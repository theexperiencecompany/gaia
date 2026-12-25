from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum, StrEnum
import re
from typing import Annotated, Any, NotRequired, TypedDict

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)
from workos.types.user_management.authentication_response import AuthenticationMethod

from app.config.feature_flags import FeatureFlag
from app.constants.auth import InstanceRole
from app.models.chat_channel_models import ChatChannel
from app.models.document_models import StoredDocument
from app.models.field_types import Int32, StoredEmail
from app.models.first_steps_models import FirstStepsState
from app.models.hil_models import HILPreferences
from app.models.mascot_models import Mascot
from app.models.nurture_models import NurtureState
from app.models.quiet_hours_models import HoldsQuietHours, QuietHours
from app.schemas.common import ResponseModel
from app.schemas.usage import BadgeTier
from app.utils.timezone import ValidTimezone
from shared.py.analytics.catalog.onboarding import (
    HeardFrom,
    OnboardingStep,
    ReportedOnboardingStep,
)

# Shared field doc for the `message` field on the success/message response models.
_RESPONSE_MESSAGE_DESC = "Response message"

#: Onboarding Q2 "Something else": one short line, sent verbatim in the first message.
OTHER_NEED_MAX_LENGTH = 120
#: Q2 is "pick up to three": every extra pick dilutes the first thread's opener and
#: the bot's first message down to a feature list. Mirrored in the shared TS questions.
NEEDS_MAX_SELECTION = 3
#: Q1 is answered in sentences, not job titles, so this is a "one line" cap,
#: not a "job title" one. Mirrored by PROFESSION_MAX_LENGTH in the shared
#: TS onboarding questions — the field's maxLength must match or typing goes dead.
PROFESSION_MAX_LENGTH = 80

_KNOWN_FEATURE_FLAGS = frozenset(FeatureFlag)


def _drop_retired_flags(value: object) -> object:
    # Choices outlive their flag; a retired key must not fail the auth read of the user.
    if isinstance(value, Mapping):
        return {flag: enabled for flag, enabled in value.items() if flag in _KNOWN_FEATURE_FLAGS}
    return value


#: A user's own on/off choices for user-facing flags (see app/config/feature_flags.py).
FeatureFlagChoices = Annotated[dict[FeatureFlag, bool], BeforeValidator(_drop_retired_flags)]


def clean_profession(value: str) -> str:
    """One rule for every surface that stores a job title.

    Q1's "Other" field asks "What do you do?", and people answer in sentences
    ("I'm a founder, building a startup"), so punctuation and digits are fine.
    What is not fine is a second line: the text is spoken back inside GAIA's
    first message. The completion request and the preferences PATCH once had
    different rules here, and the wizard hung on the stricter one.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Profession cannot be empty")
    if len(cleaned) > PROFESSION_MAX_LENGTH:
        raise ValueError(f"Profession must be {PROFESSION_MAX_LENGTH} characters or less")
    if any(ch.isspace() and ch != " " for ch in cleaned) or not any(ch.isalpha() for ch in cleaned):
        raise ValueError("Profession must be one line of words")
    return cleaned


def clean_other_need(value: str | None) -> str | None:
    """Whitespace-only is "nothing typed", not a need."""
    if value is None:
        return None
    return value.strip() or None


#: A BCP-47 primary language subtag: two or three ASCII letters ("de", "pt", "fil").
_LANGUAGE_SUBTAG = re.compile(r"[a-z]{2,3}")


def clean_language(value: str | None) -> str | None:
    """Reduce a browser locale ("de-DE", "pt_BR") to its lowercase primary subtag, or None."""
    if value is None:
        return None
    primary = value.strip().replace("_", "-").split("-")[0].lower()
    return primary if _LANGUAGE_SUBTAG.fullmatch(primary) else None


class OnboardingPhase(str, Enum):
    """Tracks the current phase of user onboarding"""

    INITIAL = "initial"  # Name, profession, timezone entered
    PERSONALIZATION_PENDING = "personalization_pending"  # Waiting for bio, house, etc.
    PERSONALIZATION_COMPLETE = "personalization_complete"  # House, bio generated
    GETTING_STARTED = "getting_started"  # User clicked "Show me around"
    COMPLETED = "completed"  # All onboarding finished


class BioStatus(str, Enum):
    """Tracks the status of bio generation"""

    PENDING = "pending"  # Not yet started
    PROCESSING = "processing"  # Actively generating from memories
    COMPLETED = "completed"  # Successfully generated
    NO_GMAIL = "no_gmail"  # No Gmail connected, showing placeholder


class UserUpdateResponse(BaseModel):
    user_id: str = Field(..., description="Unique identifier for the user")
    name: str = Field(..., description="Name of the user")
    email: str = Field(..., description="Email address of the user")
    picture: str | None = Field(None, description="URL of the user's profile picture")
    updated_at: datetime | None = Field(None, description="Last update timestamp")


class UpdateTimezoneResponse(BaseModel):
    success: bool = Field(..., description="Whether the timezone update succeeded")
    message: str = Field(..., description=_RESPONSE_MESSAGE_DESC)
    timezone: ValidTimezone = Field(..., description="The timezone that was set")


class OnboardingNeed(StrEnum):
    """The pains the user handed GAIA during onboarding (Q2, up to three picks).

    Six are shown to everyone; the rest come in pairs, one pair per Q1 role, and
    only that role sees its pair (``ROLE_NEEDS``). Each value is a different job
    GAIA can start on, so the picks carry signal into the first thread, the
    bot opener and the comms playbooks.
    """

    # Shared
    INBOX = "inbox"
    CALENDAR = "calendar"
    MORNINGS = "mornings"
    REMINDERS = "reminders"
    GRUNT_WORK = "grunt_work"
    TOOLS = "tools"
    # Per role
    FOUNDER_TEAM_UPDATES = "founder_team_updates"
    FOUNDER_COMPETITORS = "founder_competitors"
    EXECUTIVE_REPORTS = "executive_reports"
    EXECUTIVE_DECISIONS = "executive_decisions"
    SALES_LEADS = "sales_leads"
    SALES_CALL_RESEARCH = "sales_call_research"
    PRODUCT_FEEDBACK = "product_feedback"
    PRODUCT_SPECS = "product_specs"
    MARKETING_CONTENT = "marketing_content"
    MARKETING_REPORTS = "marketing_reports"
    ENGINEERING_PRS = "engineering_prs"
    ENGINEERING_NOTIFICATIONS = "engineering_notifications"
    FINANCE_NUMBERS = "finance_numbers"
    FINANCE_REPORTS = "finance_reports"
    CREATIVE_REVISIONS = "creative_revisions"
    CREATIVE_DEADLINES = "creative_deadlines"
    STUDENT_ASSIGNMENTS = "student_assignments"
    STUDENT_EXAMS = "student_exams"


#: The two role-specific pains each Q1 slug unlocks. Keys are the
#: professionOptions values in the shared onboarding options ("other" unlocks
#: none); mirrored one-for-one by roleNeedOptions there.
ROLE_NEEDS: dict[str, tuple[OnboardingNeed, OnboardingNeed]] = {
    "founder": (OnboardingNeed.FOUNDER_TEAM_UPDATES, OnboardingNeed.FOUNDER_COMPETITORS),
    "executive": (OnboardingNeed.EXECUTIVE_REPORTS, OnboardingNeed.EXECUTIVE_DECISIONS),
    "sales": (OnboardingNeed.SALES_LEADS, OnboardingNeed.SALES_CALL_RESEARCH),
    "product": (OnboardingNeed.PRODUCT_FEEDBACK, OnboardingNeed.PRODUCT_SPECS),
    "marketing": (OnboardingNeed.MARKETING_CONTENT, OnboardingNeed.MARKETING_REPORTS),
    "engineering": (OnboardingNeed.ENGINEERING_PRS, OnboardingNeed.ENGINEERING_NOTIFICATIONS),
    "finance": (OnboardingNeed.FINANCE_NUMBERS, OnboardingNeed.FINANCE_REPORTS),
    "creative": (OnboardingNeed.CREATIVE_REVISIONS, OnboardingNeed.CREATIVE_DEADLINES),
    "student": (OnboardingNeed.STUDENT_ASSIGNMENTS, OnboardingNeed.STUDENT_EXAMS),
}

_NEED_ROLE: dict[OnboardingNeed, str] = {
    need: role for role, pair in ROLE_NEEDS.items() for need in pair
}


def role_of_need(need: OnboardingNeed) -> str | None:
    """The Q1 role a need belongs to, or ``None`` for the six everyone sees."""
    return _NEED_ROLE.get(need)


class OnboardingPreferences(BaseModel):
    profession: str | None = Field(
        # default= by keyword: the checker's dataclass-transform support ignores a
        # positional default, so Field(None, ...) typed as REQUIRED while runtime
        # defaulted it — red for the checker, green for pydantic. Keyword form both agree on.
        default=None,
        description="User's profession or main area of focus",
    )
    needs: list[OnboardingNeed] | None = Field(
        default=None,
        max_length=NEEDS_MAX_SELECTION,
        description="The jobs the user handed GAIA (onboarding Q2, up to three)",
    )

    response_style: str | None = Field(
        default=None,
        description="Preferred communication style: brief, detailed, casual, professional",
    )
    other_need: str | None = Field(
        default=None,
        max_length=OTHER_NEED_MAX_LENGTH,
        description="What the user typed under 'Something else' in onboarding Q2, verbatim",
    )
    language: str | None = Field(
        default=None,
        description='The user\'s browser language as a primary subtag ("de", "pt"), set at onboarding',
    )
    heard_from: HeardFrom | None = Field(
        default=None,
        description="Where the user says they first heard about GAIA (onboarding Q3)",
    )
    # Removed timezone field - now only stored at user.timezone root level

    @field_validator("language", mode="before")
    @classmethod
    def validate_language(cls, v: object) -> object:
        """Keep only the primary subtag of a browser locale."""
        return clean_language(v) if isinstance(v, str) else v

    @field_validator("other_need")
    @classmethod
    def validate_other_need(cls, v: str | None) -> str | None:
        """Tidy what the user typed; nothing left reads as no answer."""
        return clean_other_need(v)

    @field_validator("profession")
    @classmethod
    def validate_profession(cls, v: str | None) -> str | None:
        """Tidy the profession; an empty one reads as unset."""
        # Empty string normalises to None: "unset", not "set to nothing".
        if v is None or v == "":
            return None
        return clean_profession(v)

    @field_validator("response_style")
    @classmethod
    def validate_response_style(cls, v: str | None) -> str | None:
        """Trim the style, which may be a preset or the user's own words; an empty one reads as unset."""
        if v is not None and v != "":
            valid_styles = {"brief", "detailed", "casual", "professional"}
            v = v.strip()
            # Allow custom response styles (anything that's not in the predefined list)
            if v not in valid_styles and len(v) == 0:
                raise ValueError("Response style cannot be empty")
            return v
        # Return None for empty strings to normalize the data
        return None if v == "" else v


class OnboardingDraft(BaseModel):
    """The answers given so far, saved as each question is confirmed."""

    profession: str = Field(
        ..., min_length=1, max_length=PROFESSION_MAX_LENGTH, description="User's profession"
    )
    needs: list[OnboardingNeed] = Field(
        default_factory=list,
        max_length=NEEDS_MAX_SELECTION,
        description="The jobs the user handed GAIA (onboarding Q2, up to three)",
    )
    other_need: str | None = Field(
        default=None,
        max_length=OTHER_NEED_MAX_LENGTH,
        description="What the user typed under 'Something else' in Q2, verbatim",
    )

    @field_validator("needs", mode="before")
    @classmethod
    def dedupe_needs(cls, v: object) -> object:
        """First-occurrence order, no duplicates — the UI is a toggle grid, so
        a repeated value is a client bug, not a meaningful selection. Runs
        before the pick cap so a double tap counts as one pick, not three."""
        if isinstance(v, list):
            return list(dict.fromkeys(v))
        return v

    @field_validator("profession")
    @classmethod
    def validate_profession(cls, v: str) -> str:
        """Tidy the profession, refusing one with nothing in it."""
        return clean_profession(v)

    @field_validator("other_need")
    @classmethod
    def validate_other_need(cls, v: str | None) -> str | None:
        """Tidy what the user typed; nothing left reads as no answer."""
        return clean_other_need(v)


class OnboardingAnswers(OnboardingDraft):
    """The wizard's answers — Q1 (profession), Q2 (needs) and Q3 (where they heard of GAIA).

    The name is derived from the email server-side, so it is not submitted;
    nothing else is generated at onboarding, so nothing else is collected.
    """

    language: str | None = Field(
        default=None,
        description='The web locale the wizard ran in, reduced to a primary subtag ("de", "pt")',
    )
    heard_from: HeardFrom | None = Field(
        default=None,
        description="Where the user says they first heard about GAIA (onboarding Q3)",
    )

    @field_validator("language", mode="before")
    @classmethod
    def validate_language(cls, v: object) -> object:
        """Keep only the primary subtag of a browser locale."""
        return clean_language(v) if isinstance(v, str) else v

    @model_validator(mode="after")
    def require_an_answer_to_q2(self) -> "OnboardingAnswers":
        """Refuse a wizard run that skipped Q2."""
        # Q2 is answered by a pick or by typed words; an empty Q2 leaves the
        # first message with nothing to ask about.
        if not self.needs and not self.other_need:
            raise ValueError("Pick at least one need or say it in your own words")
        return self

    @model_validator(mode="after")
    def role_needs_match_the_profession(self) -> "OnboardingAnswers":
        """Refuse a need that is only offered to another role."""
        # A role pair is only ever shown to its role, so a mismatch is a client
        # bug or a replayed request, and the playbooks would coach the wrong job.
        for need in self.needs:
            role = role_of_need(need)
            if role is not None and role != self.profession.lower():
                raise ValueError(f"{need.value} is only offered to {role}")
        return self


class OnboardingRequest(OnboardingAnswers):
    """The onboarding submission: the answers again, plus the browser's timezone."""

    timezone: ValidTimezone | None = Field(
        default=None, description="User's detected timezone (e.g., 'America/New_York', 'UTC')"
    )


class LogoutResponse(ResponseModel):
    """``POST /user/logout``: where the client sends the browser next."""

    logout_url: str | None = Field(None, description="Identity-provider logout URL to redirect to")


class OnboardingPhaseUpdateRequest(BaseModel):
    """A wizard step the browser reached; the server stamps and reports it once per onboarding run."""

    phase: ReportedOnboardingStep = Field(..., description="The wizard step the user reached")


class PlatformLinkRecord(TypedDict):
    """One linked chat-platform account (a user_platform_links row); profile keys only when supplied."""

    id: str
    username: NotRequired[str]
    display_name: NotRequired[str]


class StartingJobs(BaseModel):
    """``users.onboarding.starting_jobs``: the jobs drafted from the answers at the Q2 save.

    answers_fingerprint names the answers they were written from, so a changed
    answer reads as no jobs instead of someone else's.
    """

    answers_fingerprint: str
    chips: list[str]


class OnboardingSubdocument(BaseModel):
    """A user's onboarding (the user_onboarding row and its reached steps).

    The wizard's answers plus everything the Gmail personalization pipeline stamps on the
    user. The JSONB fields (writing_style, triage_summary, social_profiles, clarify_answers)
    are read whole and validated into their real models where used.
    """

    model_config = ConfigDict(extra="forbid")

    # Wizard state.
    completed: bool = False
    completed_at: datetime | None = None
    phase: OnboardingPhase | None = None
    preferences: OnboardingPreferences | None = None
    clarify_answers: list[dict[str, Any]] = Field(default_factory=list)
    #: When each wizard step was first reached this run; the stamp is what makes its event fire once.
    steps_reached: dict[OnboardingStep, datetime] = Field(default_factory=dict)

    # Seeded conversations, kept so a reset can tear them down again.
    first_message_conversation_id: str | None = None
    getting_started_conversation_id: str | None = None
    starting_jobs: StartingJobs | None = None
    holo_conversation_id: str | None = None
    first_message: str | None = None

    # Gmail personalization pipeline.
    gmail_personalization_at: datetime | None = None
    bio_status: BioStatus | None = None
    writing_style: dict[str, Any] | None = None
    triage_summary: dict[str, Any] | None = None
    social_profiles: list[dict[str, Any]] = Field(default_factory=list)
    suggested_workflows: list[str] = Field(default_factory=list)

    # Holo card.
    house: str | None = None
    personality_phrase: str | None = None
    user_bio: str = ""
    overlay_color: str = "rgba(0,0,0,0)"
    overlay_opacity: int = 40


class AccountDeletionState(BaseModel):
    """An account its owner asked to delete: locked, and erased once erase_after passes."""

    model_config = ConfigDict(frozen=True)

    erase_after: datetime = Field(..., description="When the account is erased for good")


class UserDocument(StoredDocument, HoldsQuietHours):
    """A user: the users row with its onboarding and platform links (their own tables) composed in.

    quiet_hours and first_steps are composed from users columns; onboarding, platform_links,
    platform_links_connected_at and deletion from child tables (see repositories/users.py).
    """

    email: StoredEmail
    name: str | None = None
    picture: str | None = None
    timezone: ValidTimezone | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None
    last_active_at: datetime | None = None
    #: How the account was created and how it last signed in; NULL for accounts that predate the stamps.
    signup_method: AuthenticationMethod | None = None
    last_login_at: datetime | None = None
    last_login_method: AuthenticationMethod | None = None
    onboarding: OnboardingSubdocument | None = None
    hil_preferences: HILPreferences | None = None
    notification_channel_prefs: dict[str, bool] | None = None
    #: Each EmailTopic turned on or off by itself; an unset one is on. A newer build's topic stays
    #: as it was stored, so an account loads after a rollback and its opt-out is not lost.
    email_topic_prefs: dict[str, bool] | None = None
    platform_links: dict[str, PlatformLinkRecord] | None = None
    platform_links_connected_at: dict[str, datetime] | None = None
    # Order in which a proactive message picks its ONE chat platform; unset
    # means DEFAULT_CHAT_CHANNEL_PRIORITY.
    chat_channel_priority: list[ChatChannel] | None = None
    starred_voice_ids: list[str] | None = None
    selected_voice_id: str | None = None
    # Email-to-memory processing markers (helpers/agents).
    email_memory_processed_at: datetime | None = None
    email_memory_count: Int32 | None = None
    gmail_scanned_at: datetime | None = None

    @computed_field
    @property
    def email_memory_processed(self) -> bool:
        """Whether the user's email has been turned into memories: exactly when it was stamped done."""
        return self.email_memory_processed_at is not None

    # Lifecycle / re-engagement markers (workers).
    memory_backfilled: datetime | None = None
    last_inactive_email_sent: datetime | None = None
    inactive_email_count: Int32 = 0
    # Best activity-badge tier ever reached (monotonic; drives first-time
    # promotion emails — see usage_activity.sync_activity_tiers).
    highest_activity_tier: BadgeTier | None = None
    highest_activity_tier_at: datetime | None = None
    # Nurture email sequence state (workers): completed_steps + send history.
    nurture: NurtureState | None = None
    # Activation checklist collapse (first_steps_service).
    first_steps: FirstStepsState | None = None
    # Signup's two outbound ESP deliveries, stamped when each lands (see
    # signup_email_tasks.py). Names must match constants.email.SignupDelivery,
    # which the repository/sweep key on; dev-minted users are pre-stamped to skip the sweep.
    welcome_email_sent_at: datetime | None = None
    marketing_contact_added_at: datetime | None = None
    feature_flags: FeatureFlagChoices | None = None
    # Self-host (local auth) accounts only; hosted users never carry a role.
    role: InstanceRole | None = None
    #: Set while the account waits to be erased; every surface but restore and sign out is locked.
    deletion: AccountDeletionState | None = None


class UserHours(HoldsQuietHours):
    """Projection of a user's timezone and quiet hours: all placing a daily schedule reads."""

    timezone: ValidTimezone | None = None


class NamedEmailRow(BaseModel):
    """Projection of a user's id, name and email: all the derived-name cleanup reads."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    email: str


class Impersonator(BaseModel):
    """The WorkOS dashboard member signed in as this user, and the reason they gave."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    email: str
    reason: str


class AuthenticatedUser(BaseModel):
    """``request.state.user`` — what every ``Depends(get_current_user)`` yields.

    Frozen and closed: ``build_user_context`` is the one constructor for every
    auth path (WorkOS session, agent token, bots, the dev bypass), and the
    workers/system paths that act on a user's behalf build one from the same
    ``UserDocument``. ``user_id`` is always present; the per-path flags default
    to ``False`` so a reader never has to ask whether a key exists.

    The profile fields mirror ``UserDocument``'s declared fields one-for-one,
    because ``GET /me`` serves this object and its wire shape is those fields.
    The agent reads ``timezone`` and ``onboarding`` (preferences, writing
    style) — hand-picking a subset is what once made voice
    mode and the bots silently drop the user's system instructions.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: str
    #: ``"workos"`` for a session/agent token, ``"bot:<platform>"`` for a bot;
    #: ``None`` for a context our own code assembled for a background run on the
    #: user's behalf — no auth path produced it.
    auth_provider: str | None = None
    impersonated: bool = False
    bot_authenticated: bool = False
    dev_bypass: bool = False
    #: Set when a WorkOS admin started this session from the dashboard; distinct
    #: from ``impersonated``, which marks the voice worker's agent token.
    impersonator: Impersonator | None = None

    email: str | None = None
    name: str | None = None
    picture: str | None = None
    timezone: ValidTimezone | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    last_active_at: datetime | None = None
    onboarding: OnboardingSubdocument | None = None
    # Nothing in ``app/`` reads these off the auth context; they are carried only so
    # ``GET /me`` keeps serving them.
    hil_preferences: HILPreferences | None = None
    notification_channel_prefs: dict[str, bool] | None = None
    email_topic_prefs: dict[str, bool] | None = None
    platform_links: dict[str, PlatformLinkRecord] | None = None
    platform_links_connected_at: dict[str, datetime] | None = None
    chat_channel_priority: list[ChatChannel] | None = None
    starred_voice_ids: list[str] | None = None
    selected_voice_id: str | None = None
    email_memory_processed: bool | None = None
    email_memory_processed_at: datetime | None = None
    email_memory_count: int | None = None
    gmail_scanned_at: datetime | None = None
    memory_backfilled: datetime | None = None
    last_inactive_email_sent: datetime | None = None
    inactive_email_count: int | None = None
    highest_activity_tier: BadgeTier | None = None
    highest_activity_tier_at: datetime | None = None
    nurture: NurtureState | None = None
    first_steps: FirstStepsState | None = None
    welcome_email_sent_at: datetime | None = None
    marketing_contact_added_at: datetime | None = None
    feature_flags: FeatureFlagChoices | None = None
    role: InstanceRole | None = None
    quiet_hours: QuietHours | None = None
    signup_method: AuthenticationMethod | None = None
    last_login_at: datetime | None = None
    last_login_method: AuthenticationMethod | None = None
    deletion: AccountDeletionState | None = None

    def with_timezone(self, timezone: str) -> "AuthenticatedUser":
        """A copy carrying the resolved home timezone (the model is frozen)."""
        return self.model_copy(update={"timezone": timezone})


class OnboardingStatusResponse(BaseModel):
    """``get_user_onboarding_status()``'s processed shape.

    Lives here rather than in ``onboarding_models`` because it embeds
    ``OnboardingPreferences`` (above) and is embedded by
    ``AuthenticatedUserResponse`` (below) — defining it there would make
    ``user_models`` import ``onboarding_models``, which already imports back.
    """

    completed: bool
    completed_at: datetime | None
    # str, not OnboardingPhase: mobile treats an error response as "onboarding
    # complete", so a validation failure on an unrecognised historical value
    # would silently skip a user past onboarding — a loose string is safer here.
    phase: str | None
    preferences: OnboardingPreferences
    # The pre-relocation holo-card conversation. Still served because users who
    # ran that flow carry it; nothing writes it any more.
    first_message_conversation_id: str | None
    # The "Getting started" conversation seeded at completion — what the web
    # redirects into once the wizard closes.
    getting_started_conversation_id: str | None = None
    # How far this run got on any device, so a screen seen on one is not repeated on another.
    steps_reached: list[OnboardingStep] = Field(default_factory=list)


class OwnOnboardingStatus(OnboardingStatusResponse):
    """GET /onboarding/status: the same, and whether the user has ever used GAIA."""

    # Someone who has, but never finished onboarding, is not asked the new-person questions.
    has_used_gaia: bool


class OnboardingUser(BaseModel):
    """The user an onboarding write updated: its id and the onboarding state it left."""

    user_id: str
    onboarding: OnboardingStatusResponse


class OnboardingResponse(ResponseModel):
    success: bool = Field(..., description="Whether onboarding was successful")
    message: str = Field(..., description=_RESPONSE_MESSAGE_DESC)
    user: OnboardingUser = Field(..., description="Updated user data")


class AuthenticatedUserResponse(BaseModel):
    """The full ``GET /me`` payload.

    ``build_user_context()`` (``app/utils/auth_utils.py``) spreads the entire
    ``UserDocument`` into ``request.state.user`` (see that class's docstring)
    plus a handful of auth-context fields layered on top: ``user_id``
    (replacing ``_id``), ``auth_provider``, and per-auth-path flags present on
    only *some* paths — a plain WorkOS session sets none of them, the agent
    token path sets ``impersonated``, bots set ``bot_authenticated``, and the
    dev bypass sets ``dev_bypass``. This model mirrors ``UserDocument``'s
    declared fields at the point where the endpoint returns them, rather than
    subclassing it, so the DB document's shape and this response's shape can
    evolve independently. ``extra="allow"`` for the same reason
    ``UserDocument`` has it: undeclared historical fields on the document
    still need to reach this response. ``onboarding`` holds
    ``get_user_onboarding_status()``'s processed shape, not the raw
    ``UserDocument.onboarding`` blob it overwrites.
    """

    model_config = ConfigDict(extra="allow")

    message: str
    user_id: str
    auth_provider: str
    impersonated: bool | None = None
    bot_authenticated: bool | None = None
    dev_bypass: bool | None = None
    impersonator: Impersonator | None = None
    onboarding: OnboardingStatusResponse

    email: str | None = None
    name: str | None = None
    picture: str | None = None
    timezone: ValidTimezone | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    last_active_at: datetime | None = None
    hil_preferences: HILPreferences | None = None
    notification_channel_prefs: dict[str, bool] | None = None
    email_topic_prefs: dict[str, bool] | None = None
    platform_links: dict[str, PlatformLinkRecord] | None = None
    platform_links_connected_at: dict[str, datetime] | None = None
    starred_voice_ids: list[str] | None = None
    selected_voice_id: str | None = None
    email_memory_processed: bool | None = None
    email_memory_processed_at: datetime | None = None
    email_memory_count: int | None = None
    memory_backfilled: datetime | None = None
    last_inactive_email_sent: datetime | None = None
    inactive_email_count: int | None = None
    first_steps: FirstStepsState | None = None
    role: InstanceRole | None = None
    #: The user's own GAIA; absent until they have met it.
    mascot: Mascot | None = None
    deletion: AccountDeletionState | None = Field(
        default=None, description="Set while the account waits to be erased; only restore is open"
    )


class PersonalizationBundle(BaseModel):
    """The holo-card fields the Gmail pipeline generates and persists in one write."""

    house: str
    personality_phrase: str
    user_bio: str
    bio_status: BioStatus
    overlay_color: str
    overlay_opacity: int


class UpdateHoloCardColorsResponse(BaseModel):
    """Response for a holo-card overlay colour update, echoing the stored values."""

    success: bool = Field(..., description="Whether the update succeeded")
    message: str = Field(..., description=_RESPONSE_MESSAGE_DESC)
    overlay_color: str = Field(..., description="Overlay color that was stored")
    overlay_opacity: int = Field(..., description="Overlay opacity that was stored (0-100)")


class PublicHoloCardResponse(BaseModel):
    """Public-facing subset of a user's profile, keyed by user id (``card_id``).

    Deliberately excludes everything else on ``UserDocument`` (email, workflows,
    integration state, etc.) — this endpoint is unauthenticated.
    """

    house: str | None = Field(None, description="User's chosen onboarding house")
    personality_phrase: str | None = Field(
        None, description="Personality phrase generated during onboarding"
    )
    user_bio: str | None = Field(None, description="User's onboarding bio")
    account_number: int = Field(..., description="Sequential account number")
    member_since: str = Field(..., description="Formatted account creation date")
    name: str | None = Field(None, description="User's display name")
    overlay_color: str = Field("rgba(0,0,0,0)", description="Holo card overlay color")
    overlay_opacity: int = Field(40, description="Holo card overlay opacity (0-100)")


class UserUpdate(BaseModel):
    """Flat top-level user fields updatable through the generic ``update`` path.

    Nested ``onboarding.*`` / ``platform_links.*`` changes go through the
    repository's named methods, not this model.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    timezone: ValidTimezone | None = None
    picture: str | None = None
    last_login_at: datetime | None = None
    last_login_method: AuthenticationMethod | None = None


@dataclass(frozen=True, slots=True)
class ProfilePictureUpload:
    """A validated profile picture: its bytes and its image MIME type."""

    data: bytes
    content_type: str
