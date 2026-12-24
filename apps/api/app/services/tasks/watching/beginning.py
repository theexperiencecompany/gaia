"""Starting a watch: only on a source GAIA can really read, with what is there now as the start."""

from dataclasses import dataclass, field

from app.constants.tasks import (
    CODE_RUNGS,
    UPTIME_FLOOR_MINUTES,
    WATCH_FLOOR_MINUTES,
    BlindReason,
    PickKind,
    WatchRung,
    WatchTemplate,
)
from app.models.task_models import TaskWatch
from app.schemas.tasks import WatchTriggerInput
from app.services.tasks.errors import rule_broken
from app.services.tasks.watching.judging import number_in
from app.services.tasks.watching.sources import Seen, Unseen, read
from app.utils.url_safety import assert_safe_url_shape

#: What reading by code cannot be asked to do.
_NEEDS_GAIA = frozenset({WatchTemplate.OPEN, WatchTemplate.REPLY_BY})
_WHY = {
    BlindReason.SIGNED_OUT: "it asks for a sign-in",
    BlindReason.BLOCKED: "it turned GAIA away",
    BlindReason.PAGE_CHANGED: "what you asked about isn't where GAIA looked",
    BlindReason.UNREACHABLE: "it didn't answer",
}


@dataclass(frozen=True)
class Watching:
    """A watch ready to store, and what its list held when it began."""

    watch: TaskWatch
    keys: frozenset[str] = field(default_factory=frozenset)
    #: What it says now, which a limit already passed keeps out of the watch.
    says: str | None = None


async def begin_watching(asked: WatchTriggerInput) -> Watching:
    """Check a watch makes sense and read it once; one that cannot be read is refused."""
    watch = _made(asked)
    if watch.template in _NEEDS_GAIA or watch.source.rung not in CODE_RUNGS:
        return Watching(watch)
    seen = await read(watch)
    if isinstance(seen, Unseen):
        raise rule_broken(f"GAIA can't watch {watch.source.label}: {_WHY[seen.reason]}")
    return Watching(
        watch.model_copy(update={"last_value": _start_value(watch, seen)}),
        frozenset(item.key for item in seen.items),
        seen.value,
    )


def _start_value(watch: TaskWatch, seen: Seen) -> str | None:
    """Return what the first check compares with; a limit already passed is told at that check."""
    if watch.template is not WatchTemplate.THRESHOLD or seen.value is None:
        return seen.value
    number, limit = number_in(seen.value), watch.condition.value
    if number is None or limit is None:
        raise rule_broken(f"{watch.source.label} doesn't read as a number")
    has_passed = number > limit if watch.condition.direction == "above" else number < limit
    return None if has_passed else seen.value


def _made(asked: WatchTriggerInput) -> TaskWatch:
    """Build the watch, refusing what its template cannot do without."""
    source, condition = asked.source, asked.condition
    if asked.template is WatchTemplate.THRESHOLD and (
        condition.value is None or condition.direction is None
    ):
        raise rule_broken("Say what number to watch for, and which side of it")
    if asked.template is WatchTemplate.REPLY_BY and condition.reply_by is None:
        raise rule_broken("Say when the reply is due")
    by_code = source.rung in CODE_RUNGS and asked.template not in _NEEDS_GAIA
    if by_code:
        _require_address(asked)
    floor = (
        UPTIME_FLOOR_MINUTES
        if asked.template is WatchTemplate.UPTIME
        else WATCH_FLOOR_MINUTES[source.rung if by_code else WatchRung.AGENT]
    )
    return TaskWatch(
        sentence=asked.sentence,
        template=asked.template,
        source=source,
        condition=condition,
        every_minutes=max(asked.every_minutes, floor),
        # A page can show a wrong price for a moment, and a site can miss one request.
        confirm_twice=asked.template is WatchTemplate.UPTIME
        or (
            by_code
            and source.rung is WatchRung.PAGE
            and asked.template is not WatchTemplate.NEW_ITEMS
        ),
    )


def _require_address(asked: WatchTriggerInput) -> None:
    source = asked.source
    if source.url is None:
        raise rule_broken("This watch needs the address of what it watches")
    try:
        assert_safe_url_shape(source.url)
    except ValueError as unsafe:
        raise rule_broken("GAIA can only watch public web addresses") from unsafe
    if asked.template is WatchTemplate.UPTIME or source.rung is WatchRung.FEED:
        return
    if source.pick is None:
        raise rule_broken("This watch doesn't say what to read there")
    if source.rung is WatchRung.API and source.pick.kind is not PickKind.JSON:
        raise rule_broken("An API is read by a path into its answer")
