"""Starting a watch: only on a source GAIA can really read, with what is there now as the start."""

from dataclasses import dataclass
from datetime import datetime

from app.constants.tasks import (
    CODE_RUNGS,
    UPTIME_FLOOR_MINUTES,
    WATCH_FLOOR_MINUTES,
    WATCH_SEARCH_FLOOR_MINUTES,
    BlindReason,
    WatchRung,
    WatchTemplate,
)
from app.models.task_models import TaskWatch, WatchNote, WatchSource
from app.models.watch_models import WatchMemory, WatchPick
from app.schemas.tasks import WatchTriggerInput
from app.services.tasks.errors import rule_broken
from app.services.tasks.watching import questions
from app.services.tasks.watching.fetching import Unseen, answers, fetch
from app.services.tasks.watching.list_look import entries_seen, list_seen
from app.services.tasks.watching.lists import EntryList, lists_on
from app.services.tasks.watching.looked import Look, Proven, Unproven, Watched, everything_on
from app.services.tasks.watching.looking import look
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.seen import Seen
from app.services.tasks.watching.spots import are_all_sure
from app.services.tasks.watching.timing import UP, first_note
from app.utils.url_safety import assert_safe_url_shape

#: What code cannot be asked to do: whether someone wrote back, or something with no place to read.
GAIA_LOOKS = frozenset({WatchTemplate.OPEN, WatchTemplate.REPLY_BY})


@dataclass(frozen=True)
class Watching:
    """A watch ready to store, with what it knows of its source."""

    watch: TaskWatch
    noted: WatchNote
    #: What was asked for is so already, and is told at the first check instead of the next change.
    is_due_now: bool = False


async def begin_watching(user_id: str, asked: WatchTriggerInput, now: datetime) -> Watching:
    """Check a watch makes sense and read it once; one that cannot be read is refused."""
    watch = watch_of(asked)
    if not is_read_by_code(watch):
        return Watching(watch, WatchNote())
    url = watch.source.url
    if watch.template is WatchTemplate.UPTIME and url is not None:
        down = await answers(url)
        if down is not None:
            raise rule_broken(f"GAIA can't watch {watch.source.label} yet: {down.why} right now")
        return Watching(watch, first_note(watch, UP, now))
    page = await fetch(user_id, watch.source)
    if isinstance(page, Unseen):
        raise rule_broken(f"GAIA can't watch {watch.source.label}: {page.why}")
    begun = await first_look(user_id, watch, page, now)
    if isinstance(begun, Unproven):
        why = begun.why or "what you asked about isn't there"
        raise rule_broken(f"GAIA can't watch {watch.source.label}: {why}")
    noted = first_note(watch, begun.value, now).model_copy(
        update={
            "memory": begun.memory.model_copy(update={"is_true": False}),
            "seen": begun.seen.pack(),
        }
    )
    return Watching(watch, noted, is_due_now=begun.finding is not None)


def is_read_by_code(watch: TaskWatch) -> bool:
    """Whether code makes this watch's checks, and not a run of GAIA's own."""
    return watch.source.rung in CODE_RUNGS and watch.template not in GAIA_LOOKS


async def first_look(user_id: str, watch: TaskWatch, page: Page, now: datetime) -> Look:
    """Read a source for the first time: all it shows now is where the watch starts from."""
    pick = watch.source.pick or WatchPick()
    seen = Seen().with_these(everything_on(page), now)
    watched = Watched(user_id, watch, WatchMemory(pick=pick), seen)
    if watch.template is not WatchTemplate.NEW_ITEMS:
        return await look(watched, page, now)
    current, spots = next((x for x in lists_on(page) if x.path == pick.list_path), None), pick.spots
    if current is None and are_all_sure(spots, page):
        current = EntryList(pick.list_path or "", ())
    elif current is None:
        sight = await questions.find_the_list(user_id, watch, pick, page)
        if (found := list_seen(sight, page, pick)) is None:
            return Unproven(BlindReason.PAGE_CHANGED, sight.why, watched.memory)
        current, spots = found
    kept = WatchPick(title=page.title, spots=spots, list_path=current.path or None)
    entries = seen.with_these(entries_seen(current.entries), now)
    return Proven(WatchMemory(pick=kept), entries, f"{len(current.entries)} there now")


def watch_of(asked: WatchTriggerInput) -> TaskWatch:
    """Build the watch, refusing what its template cannot do without."""
    source, condition = asked.source, asked.condition
    if asked.template is WatchTemplate.THRESHOLD and (
        condition.value is None or condition.direction is None
    ):
        raise rule_broken("Say what number to watch for, and which side of it")
    if asked.template is WatchTemplate.REPLY_BY and condition.reply_by is None:
        raise rule_broken("Say when the reply is due")
    watch = TaskWatch(
        sentence=asked.sentence,
        template=asked.template,
        source=source,
        condition=condition,
        every_minutes=max(asked.every_minutes, slowest_allowed(asked.template, source)),
    )
    if is_read_by_code(watch):
        _require_source(watch)
    return watch


def slowest_allowed(template: WatchTemplate, source: WatchSource) -> int:
    """Return how often, at most, a source of this kind may be read, in minutes."""
    if template is WatchTemplate.UPTIME:
        return UPTIME_FLOOR_MINUTES
    if template in GAIA_LOOKS:
        return WATCH_FLOOR_MINUTES[WatchRung.AGENT]
    if source.query is not None:
        return WATCH_SEARCH_FLOOR_MINUTES
    return WATCH_FLOOR_MINUTES[source.rung]


def _require_source(watch: TaskWatch) -> None:
    source = watch.source
    if source.url is None and source.query is None and source.tool is None:
        raise rule_broken("This watch needs the address of what it watches")
    if source.url is not None:
        try:
            assert_safe_url_shape(source.url)
        except ValueError as unsafe:
            raise rule_broken("GAIA can only watch public web addresses") from unsafe
    if watch.template is not WatchTemplate.UPTIME and source.pick is None:
        raise rule_broken("This watch doesn't say what to read there")
