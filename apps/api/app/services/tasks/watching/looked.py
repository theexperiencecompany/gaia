"""What a look at a watched page ends in, and what looks at values and at lists share.

A look ends proven, with or without something to tell, or unproven, with the reason. It never
ends in a guess, and a disagreement never ends in silence.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import blake2b
import re
from typing import Final

from app.constants.tasks import BlindReason
from app.models.task_models import TaskWatch, WatchOffer
from app.models.watch_models import WatchMemory
from app.services.tasks.watching import questions
from app.services.tasks.watching.lists import (
    Entry,
    lists_on,
)
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.seen import Seen
from app.services.tasks.watching.spots import Company

_CROSSED_OUT = re.compile(r"~[^~]*~")
#: Lines new elsewhere are asked about at once; when they keep meaning nothing, less and less often.
_FIRST_GAP: Final = 60
_LONGEST_GAP: Final = 24 * 60
#: A page with nothing new for longer than this starts from no wait again.
_STILL_BUSY: Final = timedelta(hours=25)
_FINGERPRINT_LINES: Final = 400
_FINGERPRINT_BYTES: Final = 12
#: A page as served and as drawn, today's and yesterday's.
_PUZZLES_KEPT: Final = 4
#: What each kind of thing seen is kept under.
LINE, LINK, TITLE = "line:", "link:", "title:"


@dataclass(frozen=True, slots=True)
class Finding:
    """What a look has to tell."""

    #: What the page says, in its own words.
    text: str
    entries: tuple[Entry, ...] = ()
    #: The page contradicts itself, or an entry only may be it: told with the doubt, never dropped.
    doubt: str | None = None
    is_over: bool = False


@dataclass(frozen=True, slots=True)
class Proven:
    """A look that was surely at the right thing."""

    memory: WatchMemory
    seen: Seen
    #: What it reads now, as the user sees it on the task.
    value: str
    finding: Finding | None = None
    #: Every entry had changed since the last look, so some may have come and gone in between.
    is_outrun: bool = False


@dataclass(frozen=True, slots=True)
class Unproven:
    """A look that could not tell, and why, in plain words."""

    reason: BlindReason
    why: str
    memory: WatchMemory
    #: The same, seen on a page the user did not name.
    offer: WatchOffer | None = None


Look = Proven | Unproven


@dataclass(frozen=True)
class Watched:
    """A watch as a look needs it."""

    user_id: str
    watch: TaskWatch
    memory: WatchMemory
    seen: Seen


def everything_on(page: Page) -> Iterable[str]:
    """Return what a page has now, as a watch remembers having seen it."""
    yield from (LINE + line.text.casefold() for line in page.lines)
    yield from (LINK + line.link for line in page.lines if line.link)
    yield from (LINK + entry.key for each in lists_on(page) for entry in each.entries)


def shown_value(text: str) -> str:
    """Return a line as it is told: without what the page crosses out."""
    return " ".join(_CROSSED_OUT.sub(" ", text).split()) or text


def _fingerprint(page: Page, now: datetime) -> str:
    """Name a page by what it says, its numbers left out; a page that puzzles is asked about again a day later."""
    shapes = Company(page).shapes[:_FINGERPRINT_LINES]
    said = repr((page.title, now.date(), shapes))
    return blake2b(said.encode(), digest_size=_FINGERPRINT_BYTES).hexdigest()


class Looking:
    """What a look at a value and a look at a list share."""

    def __init__(self, watched: Watched, page: Page, now: datetime) -> None:
        self.user_id, self.watch = watched.user_id, watched.watch
        self.memory, self.seen = watched.memory, watched.seen
        self.page, self.now = page, now
        self.condition = watched.watch.condition

    def _proven(
        self,
        value: str,
        finding: Finding | None = None,
        *,
        is_true: bool = False,
        waiting: Iterable[int] = (),
    ) -> Proven:
        """End a look that was at the right thing, remembering all the page has but what still waits to be asked about."""
        later = {LINE + self.page.lines[at].text.casefold() for at in waiting}
        things = [thing for thing in everything_on(self.page) if thing not in later]
        memory = self.memory.model_copy(update={"is_true": is_true, "puzzled_by": []})
        return Proven(memory, self.seen.with_these(things, self.now), value, finding)

    def _unproven(self, reason: BlindReason, why: str) -> Unproven:
        """End a look that could not tell, remembering the page so it is not asked about again today."""
        puzzled = [_fingerprint(self.page, self.now), *self.memory.puzzled_by][:_PUZZLES_KEPT]
        return Unproven(reason, why, self.memory.model_copy(update={"puzzled_by": puzzled}))

    def _is_puzzling_still(self) -> bool:
        return _fingerprint(self.page, self.now) in self.memory.puzzled_by

    async def _news(self, reads: str, taken: Iterable[int]) -> tuple[Finding | None, list[int]]:
        """Ask about lines never seen before that are not where the watch reads.

        Return what they say happened, and the lines left for later: asking waits longer each time
        it was for nothing, so a page that changes all day costs a question a day.
        """
        known = set(taken)
        new = [
            at
            for at, line in enumerate(self.page.lines)
            if at not in known
            and LINE + line.text.casefold() not in self.seen
            and self._could_matter(line.text)
        ]
        if not new:
            return None, []
        if self.memory.ask_after is not None and self.now < self.memory.ask_after:
            return None, new
        said = await questions.is_it_news(self.user_id, self.watch, self.page, reads, new)
        if said.happened:
            is_named = said.line in new
            text = self.page.lines[said.line if said.line in new else new[0]].text
            return Finding(shown_value(text), doubt=None if is_named else said.why), []
        self._ask_less_often()
        return None, new[questions.NEWS_ASKED :]

    def _could_matter(self, text: str) -> bool:
        del text
        return True

    def _ask_less_often(self) -> None:
        asked, gap = self.memory.asked_at, 0
        if asked is not None and self.now - asked <= _STILL_BUSY:
            gap = min(max(self.memory.ask_gap_minutes * 2, _FIRST_GAP), _LONGEST_GAP)
        self.memory = self.memory.model_copy(
            update={
                "ask_gap_minutes": gap,
                "asked_at": self.now,
                "ask_after": self.now + timedelta(minutes=gap),
            }
        )
