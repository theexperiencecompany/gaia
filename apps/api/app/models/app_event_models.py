"""An event on its way from an app to the tasks that listen for it."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AppEvent:
    """One event as its app sent it."""

    trigger_name: str
    payload: dict[str, object]
    #: What makes it this event and no other: the same one sent again, or seen twice, has the same key.
    key: str
    user_id: str | None = None
    provider_trigger_id: str | None = None
    #: It is about a moment, like a meeting starting, so it cannot wait for others to join it.
    is_timed: bool = False
