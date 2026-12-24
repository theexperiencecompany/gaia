"""Structured-output schemas for the memory extraction and reconcile LLM calls.

These models are internal to the write path (app.memory.extraction).
Their Field descriptions are part of the prompt — the LLM reads them when
filling the schema, so they are written to steer extraction quality, not
just to document the code. The public API contract lives in
app.models.memory_models.
"""

from datetime import UTC, date, datetime
from typing import Annotated, cast

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from pydantic_core import ErrorDetails

from app.constants.memory import (
    MemoryEntityType,
    MemoryKind,
    MemoryShelfLife,
    ReconcileOutcome,
)
from shared.py.wide_events import log


def _as_stated(value: datetime) -> datetime:
    """Keep the clock reading the model wrote, as UTC, so a stored date reads back as the same day.

    The model writes dates with no zone or a guessed one; converting a guess moves midnight a day.
    """
    return value.replace(tzinfo=UTC)


#: When something happened, as the model stated it.
StatedDatetime = Annotated[datetime, AfterValidator(_as_stated)]


def event_day(kind: str, occurred_start: datetime | None) -> date | None:
    """Return the day of something that happened; None for a fact, whose date can change."""
    if kind != MemoryKind.EXPERIENCE or occurred_start is None:
        return None
    return occurred_start.date()


class ExtractedEntity(BaseModel):
    """A named entity mentioned by a fact (person, place, project, ...)."""

    name: str = Field(
        description=(
            "Canonical name of the entity exactly as the user refers to it, "
            "e.g. 'Nadia', 'Acme Corp', 'San Francisco', 'GAIA'. Use the most "
            "complete form seen in the conversation (prefer 'Sarah Chen' over 'Sarah')."
        )
    )
    entity_type: MemoryEntityType = Field(
        description="What kind of thing this entity is: person, place, organization, project, topic, or other."
    )


class ExtractedEdge(BaseModel):
    """A directed relationship between two entities, with provenance in the fact."""

    source: str = Field(
        description="Name of the source entity. Must match the name of an entity listed on the same fact."
    )
    relationship: str = Field(
        description=(
            "Short lowercase verb phrase describing how source relates to target, "
            "e.g. 'is dating', 'works at', 'lives in', 'is building', 'manages'."
        )
    )
    target: str = Field(
        description="Name of the target entity. Must match the name of an entity listed on the same fact."
    )


class ExtractedFact(BaseModel):
    """One atomic assertion extracted from the conversation, with its shelf life."""

    content: str = Field(
        description=(
            "The fact as a single atomic assertion: one claim only, fully "
            "self-contained, written in third person with all pronouns resolved "
            "to real names, and including concrete names and absolute dates. "
            "Example: \"Sam's girlfriend Nadia's birthday is March 12.\" "
            "Never write vague fragments like 'likes it' or 'her birthday is soon'."
        )
    )
    shelf_life: MemoryShelfLife = Field(
        description=(
            "Decide this first: it routes the assertion. One of 'durable', "
            "'state', 'task' or 'journal', and only here, never in 'kind'. "
            "How long this assertion stays true. 'durable': identity, "
            "relationships, preferences, style, health, values, long-run goals, and "
            "anything that happened in the user's life outside this chat (a visit, an "
            "event attended, a purchase, a gift, someone met), with its date. Never expires. 'state': a value that was only true as of a "
            "moment (counts, balances, metrics, connection status, deployment "
            "state, open bugs, in-flight applications, anything you would write "
            "'as of <date>'); never a past event. Expires. 'task': a commitment, deadline or "
            "intention. Becomes an agenda item, never a plain fact. 'journal': "
            "what this conversation was about, anything GAIA itself recommended, produced, "
            "drafted or advised, or a world fact merely looked up. Becomes a "
            "journal line, never a fact. When torn between durable and state, "
            "choose state."
        )
    )
    kind: MemoryKind = Field(
        description=(
            "Exactly 'fact' or 'experience', nothing else: a task or journal "
            "item still takes one of these two here, its shelf life goes in "
            "'shelf_life'. 'fact' for knowledge about the user and their world "
            "(preferences, relationships, identity mappings, context, commitments); "
            "'experience' for something that happened, big or small (an event attended, a "
            "trip, a purchase, a gift, someone met, a decision made)."
        )
    )
    category_path: str = Field(
        description=(
            "Folder this fact files under, lowercase-kebab-case, at most three "
            "segments separated by '/', e.g. 'relationships', 'work/gaia', "
            "'preferences/restaurants'. You MUST reuse an existing folder from "
            "the provided folder tree whenever one fits; only create a new "
            "folder when nothing existing is appropriate."
        )
    )
    entities: list[ExtractedEntity] = Field(
        default_factory=list,
        description="Named entities this fact mentions. Empty if the fact mentions none.",
    )
    edges: list[ExtractedEdge] = Field(
        default_factory=list,
        description=(
            "Entity-to-entity relationships this fact asserts, using names from "
            "'entities'. Empty if the fact asserts no relationship."
        ),
    )
    occurred_start: StatedDatetime | None = Field(
        default=None,
        description=(
            "When the described event starts/started, as an absolute datetime "
            "resolved against today's date. Null for timeless facts like preferences."
        ),
    )
    occurred_end: StatedDatetime | None = Field(
        default=None,
        description="When the described event ends/ended, if it spans time. Usually null.",
    )
    importance: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            "How much this fact matters long-term: 0.9-1.0 life-defining "
            "(partner, job, home city, health), 0.6-0.8 stable preferences and "
            "recurring context, 0.3-0.5 incidental but worth keeping."
        ),
    )

    @property
    def happened_on(self) -> date | None:
        """The day this happened, when it is something that happened."""
        return event_day(self.kind, self.occurred_start)


class AgendaUpdate(BaseModel):
    """One open loop this conversation opened or closed."""

    item: str = Field(
        description=(
            "The open loop itself, phrased as the commitment: 'Sam owes the "
            "landlord a signed lease by March 3', not 'Sam mentioned the lease'. "
            "Self-contained and in third person, like a fact. When closing an "
            "item, copy its line from the open agenda you were given."
        )
    )
    due: StatedDatetime | None = Field(
        default=None,
        description=(
            "The day it must be done by, or the day it happens, as an absolute date resolved "
            "against today: 'by Friday', 'on March 3', 'tomorrow'. Null when none was said."
        ),
    )
    resolved: bool = Field(
        description=(
            "True when this conversation CLOSED the loop (it was delivered, "
            "cancelled, or otherwise finished), the matching agenda item is "
            "then retired. False when it opens or restates an open loop."
        )
    )


class ExtractedMemoryBatch(BaseModel):
    """Everything the extractor pulls out of one conversation."""

    facts: list[ExtractedFact] = Field(
        default_factory=list,
        description="All durable atomic facts extracted from the conversation. Empty if nothing is worth remembering.",
    )
    episode_entries: list[str] = Field(
        default_factory=list,
        description=(
            "3-8 terse past-tense journal lines covering what the user did or "
            "discussed AND what GAIA did for them, e.g. 'Asked GAIA to draft a "
            "birthday email for Nadia' / 'GAIA scheduled the dentist appointment "
            "for Friday 3pm'."
        ),
    )
    agenda_updates: list[AgendaUpdate] = Field(
        default_factory=list,
        description=(
            "Open loops opened or closed in this conversation: new commitments, "
            "deadlines, things GAIA owes the user, or previously open items now "
            "resolved. Empty if the conversation changed no open loops."
        ),
    )

    @field_validator("facts", mode="wrap")
    @classmethod
    def _drop_invalid_facts(
        cls, value: object, handler: ValidatorFunctionWrapHandler
    ) -> list[ExtractedFact]:
        """Validate each fact alone: a malformed one is dropped and logged, the rest are kept."""
        if not isinstance(value, list):
            return cast(list[ExtractedFact], handler(value))
        kept: list[ExtractedFact] = []
        reasons: list[str] = []
        for index, item in enumerate(value):
            try:
                kept.extend(handler([item]))
            except ValidationError as error:
                details: list[ErrorDetails] = error.errors()
                for detail in details:
                    location = ".".join(map(str, ("facts", index, *detail["loc"][1:])))
                    reasons.append(f"{location}: {detail['msg']}")
        if reasons:
            log.warning(
                "memory_facts_rejected",
                rejected_count=len(value) - len(kept),
                kept_count=len(kept),
                reasons=reasons,
            )
        return kept


class LearnedPattern(BaseModel):
    """One habit or tendency, with the numbered memories that show it."""

    evidence: list[int] = Field(
        description=(
            "Fill this first: the numbers of the memories that each, on their own, are one "
            "instance of the pattern. At least three, from three different days."
        )
    )
    statement: str = Field(
        description=(
            "The pattern in one third-person sentence with the user's real name, worded as a "
            "tendency: 'Sam usually orders Thai food on Fridays.' Only as specific as the "
            "evidence: leave out a day, place or number the instances do not share."
        )
    )
    category_path: str = Field(
        description="The folder of the memories it comes from, e.g. 'food-preferences'."
    )


class RevealingRecords(BaseModel):
    """Which numbered records give away what the user wants forgotten."""

    # Written first: judged against "started looking in October, because of the pay", a record that
    # shows the job search but not the reason was kept in 4 of 6 runs, and in none with this.
    fact: str = Field(description="What they want forgotten, as one bare fact.")
    numbers: list[int] = Field(
        default_factory=list, description="The numbers of the records that give it away."
    )


class LearnedPatterns(BaseModel):
    """What the user's recorded life shows they tend to do."""

    patterns: list[LearnedPattern] = Field(
        default_factory=list, description="Usually empty: most weeks show no new pattern."
    )


class PatternCheck(BaseModel):
    """An independent reading of one proposed pattern."""

    private: bool = Field(
        description=(
            "True when the pattern touches mood, mental or physical health, body, sleep, sexuality, "
            "religion, politics, ethnicity, money trouble, addiction, or how a relationship is "
            "going, in any wording; or when it is about someone other than the user."
        )
    )
    same_thing: bool = Field(
        description=(
            "True only when every example is the same kind of thing done for the same kind of "
            "reason. Coffee with a friend, a coffee at the airport and coffee beans bought as a "
            "gift share a word, not a habit: false."
        )
    )
    useful: bool = Field(
        description="True when knowing it would change what an assistant suggests, asks or prepares."
    )


class PatternChecks(BaseModel):
    """One check per proposed pattern, in the order given."""

    checks: list[PatternCheck] = Field(description="Exactly one per pattern, in order.")


class FactCategorization(BaseModel):
    """Filing decision for a single manually added fact (add_memory path)."""

    category_path: str = Field(
        description=(
            "Folder this fact files under, lowercase-kebab-case, at most three "
            "segments separated by '/'. Reuse an existing folder from the "
            "provided tree whenever one fits."
        )
    )
    kind: MemoryKind = Field(
        description="'fact' for stable knowledge; 'experience' for something that happened."
    )
    importance: float = Field(
        ge=0.0,
        le=1.0,
        description="Long-term importance: 0.9+ life-defining, 0.6-0.8 stable, 0.3-0.5 incidental.",
    )
    entities: list[ExtractedEntity] = Field(
        default_factory=list,
        description="Named entities this fact mentions. Empty if none.",
    )
    edges: list[ExtractedEdge] = Field(
        default_factory=list,
        description="Entity-to-entity relationships this fact asserts, using names from 'entities'.",
    )


class EpisodeSummary(BaseModel):
    """Day-rollover summary of one journal page."""

    summary: str = Field(
        description="2-4 sentence past-tense summary of the day's journal entries."
    )


class ConsolidatedDocument(BaseModel):
    """Rewritten body of one core memory document (consolidation pass)."""

    content: str = Field(
        description=(
            "The full rewritten markdown body of the document, following the "
            "section skeleton and rules in the system prompt. No code fences, "
            "no commentary, the document body only."
        )
    )


class VerifiedDocument(BaseModel):
    """A consolidated document with unsupported lines struck out."""

    content: str = Field(
        description=(
            "The document with every unsupported line removed and every "
            "supported line left byte-identical. Headings are always kept."
        )
    )
    struck: list[str] = Field(
        default_factory=list,
        description="The lines that were removed. Empty when everything was supported.",
    )


class ReconcileDecision(BaseModel):
    """How one newly extracted fact relates to the existing memory store."""

    new_fact_index: int = Field(
        description="Zero-based index of the new fact this decision is about."
    )
    decision: ReconcileOutcome = Field(
        description=(
            "DUPLICATE if an existing memory already makes the same assertion; "
            "UPDATES if the new fact contradicts or replaces an existing memory "
            "(e.g. moved cities, changed preference); EXTENDS if it adds detail "
            "to the same subject without contradicting; NEW if it is a different "
            "assertion. When uncertain between EXTENDS and NEW, choose NEW."
        )
    )
    target_memory_id: str | None = Field(
        default=None,
        description=(
            "ID of the existing memory this decision targets. Required for "
            "DUPLICATE, UPDATES and EXTENDS; null for NEW."
        ),
    )

    @model_validator(mode="after")
    def _require_target_unless_new(self) -> "ReconcileDecision":
        """Downgrade to NEW if the LLM picked a relation but omitted the target."""
        if self.decision is not ReconcileOutcome.NEW and self.target_memory_id is None:
            self.decision = ReconcileOutcome.NEW
        return self


class ReconcileBatchResult(BaseModel):
    """One reconcile decision per new fact, in fact order."""

    decisions: list[ReconcileDecision] = Field(
        default_factory=list,
        description="Exactly one decision for every new fact, ordered by new_fact_index.",
    )
