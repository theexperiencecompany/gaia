"""How a brief item stands, and the group it reads in: the one vocabulary every brief surface shares."""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from app.constants.briefing import BriefAction, BriefOutcome


class GroupState(StrEnum):
    """What every item of a composed group is: waiting on the user, done, still running, or news."""

    NEEDS_YOU = "needs_you"
    DONE = "done"
    IN_PROGRESS = "in_progress"
    WORTH_KNOWING = "worth_knowing"


#: The outcomes each group state holds; a needs_you group holds actions, and a failed outcome
#: belongs nowhere, since a failure needs the user to retry it.
GROUP_OUTCOMES: Mapping[GroupState, frozenset[BriefOutcome]] = MappingProxyType(
    {
        GroupState.DONE: frozenset(
            {
                BriefOutcome.APPROVED,
                BriefOutcome.LANDED,
                BriefOutcome.DRAFTED,
                BriefOutcome.BOOKED,
                BriefOutcome.SENT,
                BriefOutcome.FINISHED,
            }
        ),
        GroupState.IN_PROGRESS: frozenset({BriefOutcome.STARTED}),
        GroupState.WORTH_KNOWING: frozenset(
            {
                BriefOutcome.CHANGED,
                BriefOutcome.NEW,
                BriefOutcome.PAID,
                BriefOutcome.MERGED,
                BriefOutcome.CLOSED,
                BriefOutcome.RECOVERED,
            }
        ),
    }
)


def side_state(action: BriefAction | None, outcome: BriefOutcome | None) -> GroupState | None:
    """Return the group state an item's action or outcome reads in; None for a failed outcome."""
    if action is not None:
        return GroupState.NEEDS_YOU
    return next((state for state, held in GROUP_OUTCOMES.items() if outcome in held), None)


class ItemState(StrEnum):
    """How an item stands: a GAIA action, a user ask, a look-back, work that failed, a plain note.

    An item's text is only its title, so no renderer repeats its state.
    """

    GAIA = "gaia"
    YOU = "you"
    LOOKBACK = "lookback"
    FAILED = "failed"
    NOTE = "note"

    @property
    def label(self) -> str:
        """Return how the state reads where plain text is all there is."""
        return _LABELS[self]

    @property
    def group(self) -> GroupState:
        """Return the group the state reads in."""
        return _GROUPS[self]

    @property
    def needs_you(self) -> bool:
        """Whether the item waits on the reader: their own asks and work that failed."""
        return self.group is GroupState.NEEDS_YOU

    @property
    def unsaid_outcome(self) -> BriefOutcome:
        """Return the outcome an item gets when its producer named none."""
        return _UNSAID_OUTCOMES[self]


_LABELS: Mapping[ItemState, str] = MappingProxyType(
    {
        ItemState.YOU: "Waiting on you",
        ItemState.GAIA: "In progress",
        ItemState.LOOKBACK: "Done",
        ItemState.FAILED: "Failed",
        ItemState.NOTE: "Note",
    }
)
_GROUPS: Mapping[ItemState, GroupState] = MappingProxyType(
    {
        ItemState.YOU: GroupState.NEEDS_YOU,
        ItemState.FAILED: GroupState.NEEDS_YOU,
        ItemState.LOOKBACK: GroupState.DONE,
        ItemState.GAIA: GroupState.IN_PROGRESS,
        ItemState.NOTE: GroupState.WORTH_KNOWING,
    }
)
# Done work finished, GAIA's open work started, the rest changed.
_UNSAID_OUTCOMES: Mapping[ItemState, BriefOutcome] = MappingProxyType(
    {
        ItemState.LOOKBACK: BriefOutcome.FINISHED,
        ItemState.GAIA: BriefOutcome.STARTED,
        ItemState.NOTE: BriefOutcome.CHANGED,
        ItemState.YOU: BriefOutcome.CHANGED,
        ItemState.FAILED: BriefOutcome.CHANGED,
    }
)
