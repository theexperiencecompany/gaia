"""Trigger subscriptions: the vocabulary a task uses to watch an event.

Split from ``todo_models`` because none of it is task-specific — the matchable-field
catalog, the operator table, and the condition shape all describe triggers, and the
dispatch path needs them without importing the task domain.
"""

from collections.abc import Mapping
from enum import StrEnum
from types import UnionType
from typing import Final, Self, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.field_types import FiniteFloat


class MatchableFieldType(StrEnum):
    """The payload types a condition can be written against.

    ``INTEGER`` and ``NUMBER`` share an operator set but stay distinct so the
    catalog can be checked against the payload model's real annotation.
    """

    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    STRING_LIST = "string_list"
    BOOLEAN = "boolean"


class ConditionOperator(StrEnum):
    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    STARTS_WITH = "starts_with"
    ENDS_WITH = "ends_with"
    GREATER_THAN = "greater_than"
    GREATER_OR_EQUAL = "greater_or_equal"
    LESS_THAN = "less_than"
    LESS_OR_EQUAL = "less_or_equal"


_TEXT_OPERATORS = frozenset(
    {
        ConditionOperator.EQUALS,
        ConditionOperator.NOT_EQUALS,
        ConditionOperator.CONTAINS,
        ConditionOperator.NOT_CONTAINS,
        ConditionOperator.STARTS_WITH,
        ConditionOperator.ENDS_WITH,
    }
)

_NUMERIC_OPERATORS = frozenset(
    {
        ConditionOperator.EQUALS,
        ConditionOperator.NOT_EQUALS,
        ConditionOperator.GREATER_THAN,
        ConditionOperator.GREATER_OR_EQUAL,
        ConditionOperator.LESS_THAN,
        ConditionOperator.LESS_OR_EQUAL,
    }
)

_BOOLEAN_OPERATORS = frozenset({ConditionOperator.EQUALS, ConditionOperator.NOT_EQUALS})

# On a list field the operators test membership, not substring.
_LIST_OPERATORS = frozenset({ConditionOperator.CONTAINS, ConditionOperator.NOT_CONTAINS})

OPERATORS_BY_FIELD_TYPE: Mapping[MatchableFieldType, frozenset[ConditionOperator]] = {
    MatchableFieldType.STRING: _TEXT_OPERATORS,
    MatchableFieldType.INTEGER: _NUMERIC_OPERATORS,
    MatchableFieldType.NUMBER: _NUMERIC_OPERATORS,
    MatchableFieldType.STRING_LIST: _LIST_OPERATORS,
    MatchableFieldType.BOOLEAN: _BOOLEAN_OPERATORS,
}


class MatchableField(BaseModel):
    """One payload field a condition may reference, as the model will see it."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: MatchableFieldType
    description: str
    example: str


#: The annotation a payload model gives a field of each type.
_CARRIED_AS: Mapping[MatchableFieldType, object] = {
    MatchableFieldType.STRING: str,
    MatchableFieldType.INTEGER: int,
    MatchableFieldType.NUMBER: float,
    MatchableFieldType.STRING_LIST: list[str],
    MatchableFieldType.BOOLEAN: bool,
}


def _carried_as(payload: type[BaseModel], dotted_name: str) -> object:
    """Return the annotation, None left out, of a field or of one inside a typed nested model."""
    found: object = payload
    for name in dotted_name.split("."):
        if not (isinstance(found, type) and issubclass(found, BaseModel)):
            return None
        info = found.model_fields.get(name)
        found = info.annotation if info is not None else None
        if get_origin(found) in (Union, UnionType):
            given = [each for each in get_args(found) if each is not type(None)]
            found = given[0] if len(given) == 1 else found
    return found


class MatchableTrigger(BaseModel):
    """A trigger's curated field set, plus why anything verified was left out.

    payload_model is the schema the fields were derived from and are held to; it is excluded
    from serialization because the catalog is handed to an LLM as data.
    """

    model_config = ConfigDict(frozen=True)

    payload_model: type[BaseModel] = Field(exclude=True)
    fields: tuple[MatchableField, ...]
    excluded: Mapping[str, str] = Field(
        default_factory=dict,
        description="Payload field name -> why it is not matchable",
    )
    title_field: str | None = Field(
        default=None,
        exclude=True,
        description="The field that names one event to the user, as a skipped run does",
    )

    @model_validator(mode="after")
    def _hold_to_the_payload(self) -> Self:
        """Refuse a field its payload does not carry as that type: a condition on it never matches."""
        for field in self.fields:
            carried = _carried_as(self.payload_model, field.name)
            if carried != _CARRIED_AS[field.type]:
                raise ValueError(
                    f"{self.payload_model.__name__}.{field.name} is {carried!r}, not {field.type}"
                )
        return self

    def field(self, name: str) -> MatchableField | None:
        return next((f for f in self.fields if f.name == name), None)

    @property
    def field_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)


class SubscriptionAction(StrEnum):
    """What firing a subscription does to its task."""

    EXECUTE = "execute"
    NOTIFY = "notify"
    COMPLETE = "complete"
    UNBLOCK = "unblock"


class SubscriptionResolution(StrEnum):
    """How dispatch finds this subscription when its trigger fires.

    Account-level triggers (Gmail) register no per-subscriber Composio instance,
    so they can only be resolved by user and trigger name.
    """

    TRIGGER_ID = "trigger_id"
    ACCOUNT = "account"


class ConditionMatch(StrEnum):
    """How a subscription's conditions combine.

    ``ALL`` is the AND-chain default. ``ANY`` is a flat OR — one true condition
    fires it. There is deliberately no nesting: an OR-of-ANDs is expressed as
    several ``ALL`` subscriptions on the same task, which already covers every
    boolean shape these payloads need without an expression language in the hot
    path that evaluates every webhook for every subscriber.
    """

    ALL = "all"
    ANY = "any"


class SubscriptionCondition(BaseModel):
    """One ``field op value`` test against a trigger payload."""

    model_config = ConfigDict(frozen=True)

    field_name: str = Field(description="A field name from the trigger's matchable catalog")
    operator: ConditionOperator
    # bool first: in a smart union an int field would otherwise read True as 1.
    value: bool | str | int | FiniteFloat


# Dispatch subtracts the hold from now to claim; a hold longer than a year has no meaning
# for a watch and the subtraction would eventually walk off the calendar entirely.
REPEAT_COOLDOWN_MAX_SECONDS: Final[int] = 366 * 24 * 60 * 60


class RepeatCooldown(BaseModel):
    """Hold off a repeat of one subject: an event whose key fields match one that fired within seconds."""

    key_fields: list[str] = Field(
        min_length=1,
        description="Payload fields from the trigger's matchable catalog that name what an event is about",
    )
    seconds: int = Field(
        ge=1,
        le=REPEAT_COOLDOWN_MAX_SECONDS,
        description="How long one subject's fire holds off its repeats",
    )
