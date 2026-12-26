"""Finding a lost thing again, as if it were asked for now; what is found is believed only when it says what was last read."""

from dataclasses import replace
from datetime import datetime, timedelta
import re
from typing import Final

from app.constants.tasks import WatchTemplate
from app.models.task_models import TaskWatch, WatchOffer, WatchSource
from app.models.watch_models import WatchMemory
from app.schemas.tasks import WatchTriggerInput
from app.services.tasks.watching.fetching import fetch
from app.services.tasks.watching.list_look import has_known_entries
from app.services.tasks.watching.lists import title_key
from app.services.tasks.watching.looked import Proven, Watched
from app.services.tasks.watching.looking import look
from app.services.tasks.watching.numbers import numbers_in
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.planning import read_anywhere, read_at

#: Lost for this long, a thing is looked for; then a day later, and after that less and less often.
_LOST_FOR: Final = timedelta(hours=1)
_AGAIN_AFTER: Final = timedelta(days=1)
#: A price this far from the last one may be another thing's.
_MOVED_AT_MOST: Final = 0.2
_WORDS = re.compile(r"[^\W_]{2,}")
#: What a label says of anything watched, and so names nothing.
_SAID_OF_ANY: Final = frozenset({"price", "cost", "rate", "status", "current", "the", "of", "for"})
_SOMEWHERE_ELSE: Final = "I found it at {where}, since it is gone from where I read it"


def is_time_to_seek(watch: TaskWatch, memory: WatchMemory, now: datetime) -> bool:
    """Whether a watch that lost its source should look for it elsewhere, which asks the model a few questions."""
    lost_at, sought_at = watch.blind_since, memory.sought_at
    if watch.source.url is None or lost_at is None or now - lost_at < _LOST_FOR:
        return False
    if sought_at is None or sought_at < lost_at:
        return True
    return now - sought_at >= max(_AGAIN_AFTER, sought_at - lost_at)


async def found_again(watched: Watched, now: datetime) -> tuple[Proven, WatchSource] | None:
    """Look for a lost thing from scratch: at the address the user gave, or anywhere when GAIA had found it itself."""
    watch, old = watched.watch, watched.watch.source
    if old.url is None:
        return None
    if old.is_found:
        return await _anywhere(watched, now)
    made = (await read_at(watched.user_id, watch.sentence, old.url, now)).watch
    return await _proven_there(watched, made, now)


async def found_elsewhere(watched: Watched, now: datetime) -> WatchOffer | None:
    """Look on other pages for what the user pointed GAIA at. They named the page, so it is only offered."""
    old = watched.watch.source
    if old.url is None or old.is_found:
        return None
    found = await _anywhere(watched, now)
    if found is None:
        return None
    looked, source = found
    # What only a search turns up is no page to agree to.
    is_a_page = source.url is not None and source.url != old.url
    return WatchOffer(source=source, reads=looked.value) if is_a_page else None


async def _anywhere(watched: Watched, now: datetime) -> tuple[Proven, WatchSource] | None:
    made = (await read_anywhere(watched.user_id, watched.watch.sentence, now)).watch
    return await _proven_there(watched, made, now)


async def _proven_there(
    watched: Watched, made: WatchTriggerInput | None, now: datetime
) -> tuple[Proven, WatchSource] | None:
    """Return the look at another place when it surely shows what this watch last read."""
    watch, old = watched.watch, watched.watch.source
    if made is None or made.template is not watch.template or made.source.pick is None:
        return None
    page = await fetch(watched.user_id, made.source)
    if not isinstance(page, Page):
        return None
    is_list = watch.template is WatchTemplate.NEW_ITEMS
    if is_list and not has_known_entries(watched.seen, page):
        return None
    memory = watched.memory.model_copy(update={"pick": made.source.pick})
    looked = await look(replace(watched, memory=memory), page, now)
    if not isinstance(looked, Proven) or watch.condition.unit not in (None, made.condition.unit):
        return None
    source = made.source.model_copy(update={"label": old.label})
    if is_list:
        return looked, source
    if not _is_named_there(old.label, page, looked) or not _says_as_before(watch, looked):
        return None
    if looked.finding is not None:
        # It moved and passed the limit at once: likely enough to tell, not to be sure of.
        sure_of = replace(looked.finding, doubt=_SOMEWHERE_ELSE.format(where=source.url))
        looked = replace(looked, finding=sure_of)
    return looked, source


def _is_named_there(label: str, page: Page, looked: Proven) -> bool:
    """Whether a page names what was watched: its model numbers, and most of its other words.

    A price near the old one is no proof by itself: another product may stand at the address now,
    while the old one's name still lies about on the page. Only an answer without a title is
    judged by what stands around the value.
    """
    wanted = {word for word in _WORDS.findall(label.casefold()) if word not in _SAID_OF_ANY}
    said = [page.title, *(line.text for line in page.lines if line.is_headline)]
    if not any(said):
        said = [f"{spot.heading} {spot.text}" for spot in looked.memory.pick.spots]
    named = wanted & {*_WORDS.findall(" ".join(said).casefold())}
    words = {word for word in wanted if word.isalpha()}
    has_its_numbers = wanted - words <= named
    return bool(wanted) and has_its_numbers and len(words & named) * 2 >= len(words)


def _says_as_before(watch: TaskWatch, looked: Proven) -> bool:
    """Whether a value is the one last read, or a price near it."""
    if watch.last_value is None:
        return False
    if watch.template is not WatchTemplate.THRESHOLD:
        return title_key(watch.last_value) == title_key(looked.value)
    was, reads = numbers_in(watch.last_value), numbers_in(looked.value)
    return bool(was) and bool(reads) and abs(reads[0] - was[0]) <= abs(was[0]) * _MOVED_AT_MOST
