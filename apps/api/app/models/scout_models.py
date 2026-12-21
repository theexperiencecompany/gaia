"""Brief scouts: the calls a scout learned for an app, the records it reads, and what the brief remembers.

A scout reads one connected integration by five questions: what needs the user, what is broken
or at risk, what changed in their things or things they follow, the numbers that matter, and
what is coming up. One model call learns which of the app's read-only calls answer them for this
user; the brief replays those calls with no model and reads each answer into records.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import NamedTuple, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from app.models.brief_item_models import ItemState
from app.models.document_models import StoredDocument, UserScopedDocument
from app.models.field_types import FiniteFloat, Int32, NonBlankStr
from app.models.playbook_models import ForEachStep, ToolStep


class LearnQuestion(StrEnum):
    """The five questions a scout's calls answer about an app, in the order they matter."""

    NEEDS_ME = "needs_me"
    BROKEN = "broken"
    CHANGED = "changed"
    NUMBERS = "numbers"
    COMING_UP = "coming_up"


class SignalImportance(StrEnum):
    """Whether a signal earns its own line in the brief, or a place in its app's group."""

    HIGH = "high"
    NORMAL = "normal"


class PeopleRole(StrEnum):
    """What the people an app names on an item are to it, when the app says."""

    AUTHOR = "author"
    ASSIGNEE = "assignee"
    REQUESTER = "requester"
    REVIEWER = "reviewer"
    RECIPIENT = "recipient"


class Signal(BaseModel):
    """One thing in one integration that needs the user's attention now or soon."""

    integration_id: str
    app: str = Field(description="The integration's display name")
    external_id: str = Field(min_length=1, description="The item's id inside the integration")
    kind: str = Field(description="What the item is to the user, in a few words of the app's terms")
    title: str = Field(min_length=1)
    why: str | None = Field(default=None, description="Why it needs attention now")
    importance: SignalImportance = SignalImportance.NORMAL
    due_at: datetime | None = None
    people: list[str] = Field(default_factory=list)
    #: What those people are to the item, when the app says; None when it does not.
    people_role: PeopleRole | None = None
    #: Which of people is the user, by the identity of the account they connected; empty when
    #: none is, or when the app's account carries no identity to tell.
    people_you: list[str] = Field(default_factory=list)
    url: str | None = None
    state: str | None = Field(default=None, description="The item's status as the app shows it")
    #: The item's own figure (an invoice's total, a payout), when it carries one.
    amount: FiniteFloat | None = None
    #: What the amount counts, as the app's values read ("USD", "USD cents", "points").
    amount_unit: str | None = None
    #: Labelled figures the item or the account holds (credits_left, error_rate_percent).
    figures: dict[str, float] = Field(default_factory=dict)
    #: What due_at is to the user when it is no plain deadline ("next follow-up scheduled").
    due_label: str | None = None
    #: The item's own words (a message, a comment), verbatim; None when it has none.
    text: str | None = None
    #: Who wrote those words, read from the same item; None when the app does not say.
    author: str | None = None
    #: When the item was created and last changed in the app; None when the app does not say.
    created_at: datetime | None = None
    updated_at: datetime | None = None
    #: The conversation, channel or thread the item belongs to, when the app has one.
    thread: str | None = None
    #: Which of the five questions the call that read it answers; None for a read by no question.
    question: LearnQuestion | None = None


class SignalFields(BaseModel):
    """Dotted paths inside one item to each signal field; the optional ones may be absent."""

    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    url: str | None = None
    due_at: str | None = None
    state: str | None = None
    people: str | None = None
    #: What the people at that path are to the item; None when the app does not say.
    people_role: PeopleRole | None = None
    amount: str | None = None
    text: str | None = None
    #: The path to who wrote the text; a quote is attributed only through it.
    author: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    #: The path to the channel, conversation or thread the item belongs to.
    thread: str | None = None
    #: Each figure's label and its path: "credits_left": "data.remaining".
    figures: dict[str, str] = Field(default_factory=dict)


class SignalSource(BaseModel):
    """Where one frozen step's result holds items that need attention, and how to read them."""

    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(min_length=1, description="The id of the step whose result holds items")
    kind: str = Field(min_length=1, description="What each item is to the user")
    items_path: str = Field(
        default="", description="Dotted path from the step's result to the list; '' is the result"
    )
    fields: SignalFields
    amount_unit: str | None = Field(
        default=None, description="What each item's amount counts, as its values read"
    )
    due_label: str | None = Field(
        default=None,
        description="What each item's due date is to the user when it is no plain deadline",
    )
    #: The answer is one account-wide record (usage, balance): its figures, named by the step.
    account: bool = False


class ScoutStatus(StrEnum):
    """Whether a scout replays its calls, reads an app that answers none of the questions, or is broken."""

    WATCHING = "watching"
    #: No call answers any of the five questions for this user (search, docs, public data).
    UTILITY = "utility"
    #: A relearn found no call that answers: learned again only when the tools, the account or
    #: the learn change.
    BROKEN = "broken"


class AppState(StrEnum):
    """How one app stood in one brief: the one thing that decides its user-visible line."""

    #: Its calls answered and records read.
    OK = "ok"
    #: Its calls answered with nothing: never mentioned.
    QUIET = "quiet"
    #: It answers none of the questions: never read, never named.
    UTILITY = "utility"
    #: The sign-in expired: an ask to reconnect.
    SIGNED_OUT = "signed_out"
    #: The app refuses GAIA an object (a Notion page): an ask to share it.
    NOT_SHARED = "not_shared"
    #: Our reading stopped working and a relearn did not fix it: one footer line.
    BROKEN = "broken"
    #: The app did not answer (timeout, 5xx, rate limit): named that day.
    DOWN = "down"


class RecipeCall(BaseModel):
    """One call a scout replays for one question: its steps (a lookup first when it fans out) and how to read it.

    source is None when the call answered empty at learn: its answer is mapped by its keys
    each replay until it holds something.
    """

    model_config = ConfigDict(extra="forbid")

    question: LearnQuestion
    kind: str = Field(min_length=1, description="What each record is, in a few words")
    steps: list[ToolStep | ForEachStep] = Field(min_length=1)
    source: SignalSource | None = None

    @property
    def step_id(self) -> str:
        """The id of the step whose answer holds the records: always the last one."""
        return self.steps[-1].label

    @property
    def fans_out(self) -> bool:
        return isinstance(self.steps[-1], ForEachStep)


class ScoutWatch(BaseModel):
    """A learned watch: the calls a scout replays, each answering one of the five questions."""

    calls: list[RecipeCall] = Field(min_length=1)


class ScoutRecipeDocument(StoredDocument):
    """A learned watch for one integration's tool list, replayed by every user who adopts it.

    Keyed by (integration_id, tool_fingerprint, user_id). user_id is None on a shared recipe,
    one whose calls carry no value read from the learner's own data, so any user of the
    integration replays it as is; a recipe that does carry one is that user's alone (and goes
    with their account). watch is None for a utility verdict, which is never shared.
    """

    integration_id: str
    tool_fingerprint: NonBlankStr
    user_id: str | None = None
    watch: ScoutWatch | None = None
    learned_at: datetime


class ScoutRecipeUpdate(BaseModel):
    """A recipe is replaced whole on every learn; failures are added by their own writer."""

    model_config = ConfigDict(extra="forbid")


class ScoutDocument(UserScopedDocument):
    """One user's scout for one integration, keyed by (user_id, integration_id).

    tool_fingerprint is the integration's tool list when the scout learned or adopted; a
    different list means the frozen calls may no longer exist, so the scout adopts or learns
    again. A watching scout replays the recipe named by recipe_id; the recipe holds the watch.
    A broken scout waits for its tools, its account or the learn to change. down_since is when its
    app first did not answer in the run of briefs it has not answered; None while it answers.
    """

    integration_id: str
    status: ScoutStatus
    tool_fingerprint: str
    recipe_id: str | None = None
    learned_at: datetime
    down_since: datetime | None = None


class ScoutUpdate(BaseModel):
    """A scout is replaced whole on every learn, never patched."""

    model_config = ConfigDict(extra="forbid")


class ScoutOutcome(StrEnum):
    """How one scout's turn in a brief ended."""

    REPLAYED = "replayed"
    LEARNED = "learned"
    #: Took a recipe another user's learn made, with no model call; replayed as its baseline.
    ADOPTED = "adopted"
    #: The app answers none of the five questions for this user: never read, never named.
    UTILITY = "utility"
    SKIPPED = "skipped"


class ScoutSkipReason(StrEnum):
    """Why a scout contributed nothing to this brief."""

    FAILED = "failed"
    #: No tool of the integration is classified read-only, so a scout may call none.
    NO_READ_ONLY_TOOLS = "no_read_only_tools"
    #: The connection record names an integration that no longer exists.
    UNKNOWN_INTEGRATION = "unknown_integration"
    #: The app's sign-in expired or was revoked: only the user reconnecting it brings it back.
    SIGNED_OUT = "signed_out"
    #: The app refuses GAIA an object its calls read: the user shares it in the app.
    NOT_SHARED = "not_shared"
    #: Our reading of the app stopped working and a relearn did not fix it.
    BROKEN = "broken"
    #: The app did not answer: an outage, a timeout, a rate limit.
    DOWN = "down"
    #: The brief's scouts reached their total time cap before this one finished, or began.
    OUT_OF_TIME = "out_of_time"
    #: Scouts are a Pro feature: a free user's brief runs none.
    FREE_PLAN = "free_plan"
    #: A dormant user's brief runs none: nobody would read what they found.
    DORMANT = "dormant"


class ScoutResult(BaseModel):
    """One scout's contribution to a brief; a skipped scout says why and never stops the rest."""

    integration_id: str
    #: The integration's display name.
    app: str
    outcome: ScoutOutcome
    signals: list[Signal] = Field(default_factory=list)
    skip_reason: ScoutSkipReason | None = None
    #: How the app stood: OK or QUIET when read, else why not.
    state: AppState = AppState.OK
    #: Briefs in a row (this one included) the app has not answered; 0 while it answers.
    down_days: Int32 = 0
    error: str | None = None
    #: Whether the integration has tools that change things, so GAIA can act in it, not only read.
    can_write: bool = False
    #: A replay whose read holds every item its watch covers: a row it no longer returns is gone.
    complete: bool = False
    #: When the watch that read it was learned: only rows it has seen since can go.
    watched_since: datetime | None = None


class SignalMemoryDocument(UserScopedDocument):
    """What the brief remembers about one signal, keyed by (user_id, integration_id, external_id)."""

    #: None for GAIA's own items (todos, workflow runs), which no integration owns.
    integration_id: str | None
    external_id: NonBlankStr
    first_seen: datetime = Field(default_factory=lambda: datetime.now(UTC))
    #: The latest brief that saw it; a memory not seen for SIGNAL_MEMORY_RETENTION expires.
    last_seen: datetime = Field(default_factory=lambda: datetime.now(UTC))
    times_shown: Int32 = 0
    last_shown: datetime | None = None
    last_state: str | None = None
    #: A scout row's due date, title, assignees and amount at its last sighting.
    last_due_at: datetime | None = None
    last_title: str | None = None
    last_assignees: list[str] = Field(default_factory=list)
    last_amount: FiniteFloat | None = None
    #: When its state, due date, title, assignees or amount last changed, as GAIA saw it.
    changed_at: datetime | None = None
    #: The first complete read of its app that no longer returned it, and its state then.
    gone_at: datetime | None = None
    gone_state: str | None = None

    @model_validator(mode="after")
    def _gaias_own_item_holds_an_item_state(self) -> "SignalMemoryDocument":
        if self.integration_id is None and any(
            state is not None and state not in set(ItemState)
            for state in (self.last_state, self.gone_state)
        ):
            raise ValueError("an item no integration owns holds an ItemState")
        return self


class Sighted(Protocol):
    """Anything signal memory remembers: its key, and the state it was seen in."""

    @property
    def integration_id(self) -> str | None: ...
    @property
    def external_id(self) -> str: ...
    @property
    def state(self) -> str | None: ...


class Sighting(NamedTuple):
    """One brief item as signal memory keys it: GAIA's own work under no integration."""

    integration_id: str | None
    external_id: str
    state: str | None


class SignalMemoryUpdate(BaseModel):
    """Signal memory is written by upserts, never patched by id."""

    model_config = ConfigDict(extra="forbid")


def assignees_of(signal: "Signal") -> list[str]:
    """Return who an app names as an item's assignees; [] when it names none as such."""
    return list(signal.people) if signal.people_role is PeopleRole.ASSIGNEE else []


class SignalChanges(BaseModel):
    """What a scout row's due date, title, assignees and amount were before they changed; None where unchanged."""

    #: The due date before it moved or was cleared.
    due_at: datetime | None = None
    title: str | None = None
    assignees: list[str] | None = None
    amount: float | None = None


class RememberedSignal(BaseModel):
    """A signal the writer sees, with what the brief remembers about it."""

    signal: Signal
    memory: SignalMemoryDocument | None = None
    #: The state memory held before today's, when it moved.
    previous_state: str | None = None
    #: What memory held before today for each tracked field that changed; None when it did not.
    previous: "SignalChanges | None" = None
    #: Read by its scout's first replay after a learn: open before GAIA ever read the app.
    baseline: bool = False


class RefreshedScouts(BaseModel):
    """One brief's scout results, refreshed ahead of its slot and kept until the brief takes them."""

    results: list[ScoutResult]
    #: When the refresh started reading the apps: the rows' sighting time, not the brief's.
    fetched_at: datetime
