"""How a brief item stands, and the group it reads in: the one vocabulary every brief surface shares."""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class GroupState(StrEnum):
    """What every item of a composed group is: waiting on the user, done, or still running."""

    NEEDS_YOU = "needs_you"
    DONE = "done"
    IN_PROGRESS = "in_progress"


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
    def group(self) -> GroupState | None:
        """Return the group the state reads in; None for a note, which no group holds."""
        return _GROUPS[self]

    @property
    def needs_you(self) -> bool:
        """Whether the item waits on the reader: their own asks and work that failed."""
        return self.group is GroupState.NEEDS_YOU


_LABELS: Mapping[ItemState, str] = MappingProxyType(
    {
        ItemState.YOU: "Waiting on you",
        ItemState.GAIA: "In progress",
        ItemState.LOOKBACK: "Done",
        ItemState.FAILED: "Failed",
        ItemState.NOTE: "Note",
    }
)
_GROUPS: Mapping[ItemState, GroupState | None] = MappingProxyType(
    {
        ItemState.YOU: GroupState.NEEDS_YOU,
        ItemState.FAILED: GroupState.NEEDS_YOU,
        ItemState.LOOKBACK: GroupState.DONE,
        ItemState.GAIA: GroupState.IN_PROGRESS,
        ItemState.NOTE: None,
    }
)
