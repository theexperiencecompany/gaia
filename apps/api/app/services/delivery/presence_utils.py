"""Pure rules and phrasing for telling an agent where the user is and where its messages land."""

from datetime import UTC, datetime

from app.constants.chat import UNRENDERED_SOURCES
from app.models.agent_config import ExecutionMode
from app.models.chat_models import ConversationSource, SourceCategory
from app.models.presence_models import PresenceSnapshot
from app.services.delivery.chat_channel import ChatChannel, InApp, Phone, ProactiveTarget
from app.services.delivery.presence import previous_surface, surfaces_by_recency
from shared.py.analytics.catalog.attribution import EntrySurface


def format_utc(epoch: int) -> str:
    """Render an epoch as an absolute UTC time."""
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%d %H:%M UTC")


def describe_last_seen(entries: list[tuple[ConversationSource, int]]) -> str:
    """List surfaces with when the user last wrote on each."""
    return ", ".join(f"{source.display_name} at {format_utc(at)}" for source, at in entries)


def destination_phrase(target: ProactiveTarget) -> str:
    """Where a background run's message lands."""
    match target:
        case ChatChannel(source=source):
            return f"goes to {source.display_name}, first in their chat order"
        case Phone():
            return "goes to the GAIA app on their phone, first in their chat order"
        case InApp():
            return "only shows in the GAIA app (no phone or chat app reaches them)"


#: The messages GAIA sends with nobody asking, as one subject.
_OWN_MESSAGES = "Messages you send on your own (reminders, tracked todo updates, workflow results)"


def own_messages_phrase(target: ProactiveTarget) -> str:
    """Where the messages GAIA sends on its own land: the one place target names, reminders included."""
    match target:
        case ChatChannel(source=source):
            return f"{_OWN_MESSAGES} go to {source.display_name}, first in their chat order."
        case Phone():
            return f"{_OWN_MESSAGES} go to the GAIA app on their phone, first in their chat order."
        case InApp():
            return f"{_OWN_MESSAGES} only show in the GAIA app (no phone or chat app reaches them)."


def is_live_chat(source: str | None, execution_mode: ExecutionMode) -> bool:
    """Whether the run is a turn the user is sending right now from a real surface."""
    surface = ConversationSource.coerce(source)
    return (
        execution_mode != "background"
        and surface is not None
        and SourceCategory.from_source(surface) is not SourceCategory.BG
    )


_UNMESSAGEABLE_SURFACES = frozenset(source.entry_surface for source in UNRENDERED_SOURCES)


def is_presence_surface(entry_surface: EntrySurface) -> bool:
    """Whether a turn entering here counts as presence; a call or an outside app cannot be messaged, so it never does."""
    return entry_surface not in _UNMESSAGEABLE_SURFACES


def note_is_due(
    presence: PresenceSnapshot | None,
    source: str | None,
    execution_mode: ExecutionMode,
    opens_thread: bool,
    *,
    entry_surface: EntrySurface,
) -> bool:
    """Whether a run gets a presence note: a background run, a live surface switch, or a thread's first turn."""
    if not presence or not surfaces_by_recency(presence):
        return False
    # A call or an outside app cannot be messaged, so it switched nowhere.
    if execution_mode != "background" and not is_presence_surface(entry_surface):
        return False
    if not is_live_chat(source, execution_mode) or opens_thread:
        return True
    surface = ConversationSource.coerce(source)
    return surface is not None and previous_surface(presence, surface) is not None
