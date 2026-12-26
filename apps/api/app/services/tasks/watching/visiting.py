"""One visit to a watched source: the page as it is sent, as a browser draws it, and elsewhere once it is lost."""

from dataclasses import replace
from datetime import datetime

from app.constants.tasks import WATCH_DRAWN_EVERY, WatchRung, WatchTemplate
from app.models.task_models import WatchSource
from app.services.tasks.watching.fetching import Fetches, Unseen, answers
from app.services.tasks.watching.looked import Look, Proven, Unproven, Watched, everything_on
from app.services.tasks.watching.looking import look, says_the_same
from app.services.tasks.watching.moving import found_again, found_elsewhere, is_time_to_seek
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.timing import UP


async def visit(watched: Watched, fetches: Fetches, now: datetime) -> tuple[Look, WatchSource]:
    """Look at a watch's source, and return where it was last seen: another place when the old one was lost."""
    looked, source = await _look(watched, fetches, now)
    if isinstance(looked, Proven) or not is_time_to_seek(watched.watch, looked.memory, now):
        return looked, source
    looked = replace(looked, memory=looked.memory.model_copy(update={"sought_at": now}))
    lost = replace(watched, memory=looked.memory)
    found = await found_again(lost, now)
    if found is not None:
        return found
    return replace(looked, offer=await found_elsewhere(lost, now)), source


async def _look(watched: Watched, fetches: Fetches, now: datetime) -> tuple[Look, WatchSource]:
    """Look at a watch's source: as its server sends it, and at times as a browser draws it.

    A site that turned GAIA away is not tried another way.
    """
    watch, memory = watched.watch, watched.memory
    source = watch.source
    if watch.template is WatchTemplate.UPTIME:
        down = await answers(source.url or "")
        if down is None:
            return Proven(memory, watched.seen, UP), source
        return Unproven(down.reason, down.why, memory), source
    page = await fetches.fetch(watched.user_id, source)
    if isinstance(page, Unseen):
        return Unproven(page.reason, page.why, memory), source
    looked = await look(watched, page, now)
    if not (
        source.rung is WatchRung.PAGE and page.is_web_page and _is_drawing_worth_it(looked, now)
    ):
        return looked, source
    drawn_source = source.model_copy(update={"rung": WatchRung.BROWSER})
    drawn = await fetches.fetch(watched.user_id, drawn_source)
    looked = replace(looked, memory=looked.memory.model_copy(update={"drawn_at": now}))
    if not isinstance(drawn, Page):
        return looked, source
    return await _look_as_drawn(watched, looked, drawn, now)


def _is_drawing_worth_it(looked: Look, now: datetime) -> bool:
    """Whether to see the page as people do: it could not tell from what was sent, or a day has passed."""
    if isinstance(looked, Unproven):
        return True
    drawn_at = looked.memory.drawn_at
    return looked.finding is None and (drawn_at is None or now - drawn_at >= WATCH_DRAWN_EVERY)


async def _look_as_drawn(
    watched: Watched, sent: Look, drawn: Page, now: datetime
) -> tuple[Look, WatchSource]:
    """Look at the page a browser shows, and read that one from now on when it says something else.

    A server may send an old copy or a placeholder that the page's own scripts then replace.
    """
    watch, source = watched.watch, watched.watch.source
    seen = sent.seen if isinstance(sent, Proven) else watched.seen
    if isinstance(sent, Proven) and watched.memory.drawn_at is None:
        # What only a browser shows was there from the start, and is no news.
        seen = seen.with_these(everything_on(drawn), now)
    looked = await look(Watched(watched.user_id, watch, sent.memory, seen), drawn, now)
    if isinstance(looked, Proven):
        if isinstance(sent, Proven) and says_the_same(watch, sent, looked):
            return replace(sent, seen=looked.seen), source
        return looked, source.model_copy(update={"rung": WatchRung.BROWSER})
    if isinstance(sent, Proven):
        return sent, source
    return replace(looked, why=sent.why or looked.why), source
