"""Brief scouts: what a scout learned to watch, the signals it found, and what the brief remembers.

A scout answers one question per connected integration: what needs the user's attention
now or soon, read from the integration's current state. Its first (learn) run is a
read-only agent; the calls that run made are frozen as a playbook the daily brief replays
with no model, and each frozen result is read into signals by the paths the learn run named.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, NamedTuple, Protocol

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.constants.scouts import SCOUT_CRITERION_MAX_CHARS
from app.models.brief_item_models import ItemState
from app.models.document_models import StoredDocument, UserScopedDocument
from app.models.field_types import FiniteFloat, Int32, NonBlankStr
from app.models.playbook_models import MAX_FOR_EACH_ITEMS, ForEachStep, PlaybookBody, ToolStep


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


class LearnedSignal(BaseModel):
    """A signal as the learn run reports it, before the app name is stamped on."""

    external_id: str = Field(min_length=1)
    kind: str
    title: str = Field(min_length=1)
    why: str
    importance: SignalImportance
    due_at: datetime | None = None
    people: list[str] = Field(default_factory=list)
    people_role: PeopleRole | None = None
    url: str | None = None
    state: str | None = None
    amount: float | None = None
    amount_unit: str | None = None
    due_label: str | None = None
    text: str | None = None
    author: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ScoutStep(BaseModel):
    """One call the learn run made and wants repeated, as its report writes it."""

    id: str = Field(default="", description="Name later steps and sources read this step by")
    tool: str = Field(min_length=1, description="Exact name of the tool this step calls")
    args: dict[str, JsonValue] = Field(
        default_factory=dict, description="The arguments the call ran with"
    )
    for_each: str | None = Field(
        default=None, description="A $steps path to a list; the call repeats once per element"
    )
    max_items: int | None = Field(
        default=None, ge=1, le=MAX_FOR_EACH_ITEMS, description="Most elements a for_each runs"
    )

    def to_step(self) -> ToolStep | ForEachStep:
        """Return the executed step this call replays as."""
        if self.for_each is None:
            return ToolStep(id=self.id, tool=self.tool, args=self.args)
        if self.max_items is None:
            raise ValueError(
                f"step {self.id or self.tool}: for_each needs max_items, at most "
                f"{MAX_FOR_EACH_ITEMS}, so the replay's cost is known before it runs"
            )
        return ForEachStep(
            id=self.id,
            tool=self.tool,
            args=self.args,
            for_each=self.for_each,
            max_items=self.max_items,
        )


def _one_line(value: object) -> object:
    """Collapse a criterion to one line of plain text, cut at the cap."""
    if not isinstance(value, str):
        return value
    return " ".join(value.split())[:SCOUT_CRITERION_MAX_CHARS]


#: One criterion: written by a learn run from the app's own data, so never trusted as free text.
Criterion = Annotated[
    str,
    BeforeValidator(_one_line),
    StringConstraints(min_length=1, max_length=SCOUT_CRITERION_MAX_CHARS),
]


class ScoutCriteria(BaseModel):
    """How a scout tells which of its app's items matter, as three capped one-line fields.

    Every read re-validates them, so a stored criterion can never grow past its cap or
    break onto a new line inside the brief's prompt.
    """

    model_config = ConfigDict(extra="forbid")

    needs_you: Criterion = Field(description="Which items need this user")
    important: Criterion = Field(description="Which of those are important")
    leave_out: Criterion = Field(description="What to leave out")

    def line(self) -> str:
        """Return the criteria as the one line the brief's selection reads."""
        return (
            f"needs you: {self.needs_you}; important: {self.important}; leave out: {self.leave_out}"
        )


class _ReportedFields(BaseModel):
    """The two paths a source needs, as the learner reported them: either may be null."""

    external_id: str | None = None
    title: str | None = None


class _ReportedSource(BaseModel):
    """A source as reported, read only for whether its fields name an id and a title path."""

    fields: _ReportedFields | None = None

    @property
    def is_mapped(self) -> bool:
        """Report whether the source names both an id and a title path, or reports no fields to judge."""
        return self.fields is None or bool(self.fields.external_id and self.fields.title)


def _is_mapped(source: object) -> bool:
    try:
        return _ReportedSource.model_validate(source).is_mapped
    except ValidationError:
        return True  # a malformed source stays in for SignalSource to reject with its own error


def _mapped_sources(value: object) -> object:
    """Drop the reported sources that name no id or title path: a list empty at learn shows no item."""
    if not isinstance(value, list):
        return value
    return [source for source in value if _is_mapped(source)]


class ScoutReport(BaseModel):
    """The learn run's final answer: what it watches, how to repeat it, what it found today.

    A step whose list was empty at learn has no item to map, so the source the learner
    reports for it, with null paths, is left out; the step still freezes and replays.
    """

    watching: str = Field(description="One line: what in this app can need the user")
    criteria: ScoutCriteria | None = Field(
        default=None,
        description="How to tell which items need this user and which are important",
    )
    nothing_to_watch: bool = False
    steps: list[ScoutStep] = Field(default_factory=list)
    sources: Annotated[list[SignalSource], BeforeValidator(_mapped_sources)] = Field(
        default_factory=list
    )
    signals: list[LearnedSignal] = Field(default_factory=list)


class ScoutStatus(StrEnum):
    """Whether a scout replays a frozen watch, found nothing to watch, or waits to learn again."""

    WATCHING = "watching"
    NOTHING_TO_WATCH = "nothing_to_watch"
    LEARN_FAILED = "learn_failed"


class ScoutWatch(BaseModel):
    """A learned watch: the calls a scout replays, where their results hold items, and how to judge them."""

    playbook: PlaybookBody
    sources: list[SignalSource] = Field(default_factory=list)
    criteria: ScoutCriteria


class ScoutRecipeDocument(StoredDocument):
    """A learned watch for one integration's tool list, replayed by every user who adopts it.

    Keyed by (integration_id, tool_fingerprint, user_id). user_id is None on a shared recipe,
    one whose calls carry no value read from the learner's own data, so any user of the
    integration replays it as is; a recipe that does carry one is that user's alone (and goes
    with their account). watch is None when the app has nothing to watch. failed_user_ids
    names the users whose replays failed it since it was learned.
    """

    integration_id: str
    tool_fingerprint: NonBlankStr
    user_id: str | None = None
    watch: ScoutWatch | None = None
    learned_at: datetime
    failed_user_ids: set[str] = Field(default_factory=set)


class ScoutRecipeUpdate(BaseModel):
    """A recipe is replaced whole on every learn; failures are added by their own writer."""

    model_config = ConfigDict(extra="forbid")


class ScoutDocument(UserScopedDocument):
    """One user's scout for one integration, keyed by (user_id, integration_id).

    tool_fingerprint is the integration's tool list when the scout learned or adopted; a
    different list means the frozen calls may no longer exist, so the scout adopts or learns
    again. A watching scout replays the recipe named by recipe_id; the recipe holds the watch.
    A failed learn waits until next_learn_at, unless the tools change: a working scout keeps its
    recipe meanwhile, any other is left LEARN_FAILED. failed_replays counts briefs in a row its
    app did not answer.
    """

    integration_id: str
    status: ScoutStatus
    tool_fingerprint: str
    recipe_id: str | None = None
    learned_at: datetime
    failed_learns: Int32 = 0
    next_learn_at: datetime | None = None
    failed_replays: Int32 = 0


class ScoutUpdate(BaseModel):
    """A scout is replaced whole on every learn, never patched."""

    model_config = ConfigDict(extra="forbid")


class ScoutOutcome(StrEnum):
    """How one scout's turn in a brief ended."""

    REPLAYED = "replayed"
    LEARNED = "learned"
    #: Took a recipe another user's learn made, with no model call; replayed as its baseline.
    ADOPTED = "adopted"
    NOTHING_TO_WATCH = "nothing_to_watch"
    #: Read by its baseline call: no recipe yet, or the recipe could not read it this time.
    BASELINE = "baseline"
    SKIPPED = "skipped"


class ScoutSkipReason(StrEnum):
    """Why a scout contributed nothing to this brief."""

    FAILED = "failed"
    BUDGET = "budget"
    #: The brief already started its one learn; this scout learns on a later brief.
    LEARN_DEFERRED = "learn_deferred"
    #: Learning failed recently; the scout waits out its backoff before learning again.
    BACKOFF = "backoff"
    #: This brief's learn raised; it backs off like a learn that froze nothing.
    LEARN_FAILED = "learn_failed"
    #: The app did not answer the frozen calls; the scout keeps them for the next brief.
    SOURCE_FAILED = "source_failed"
    #: No tool of the integration is classified read-only, so a scout may call none.
    NO_READ_ONLY_TOOLS = "no_read_only_tools"
    #: The connection record names an integration that no longer exists.
    UNKNOWN_INTEGRATION = "unknown_integration"
    #: The app's sign-in expired or was revoked: only the user reconnecting it brings it back.
    SIGNED_OUT = "signed_out"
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
    #: A frozen scout's criteria, which the brief's selection judge reads its replayed rows by.
    criteria: ScoutCriteria | None = None
    skip_reason: ScoutSkipReason | None = None
    #: Why the recipe did not read the app on a BASELINE turn, which its baseline call read instead.
    missed: ScoutSkipReason | None = None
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
