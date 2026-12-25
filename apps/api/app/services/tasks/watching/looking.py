"""One look at a watched page: is it still the right thing, and did what was asked for happen?"""

from datetime import datetime
from typing import Final

from app.constants.tasks import WatchTemplate
from app.models.task_models import TaskWatch
from app.services.tasks.watching.list_look import ListLook
from app.services.tasks.watching.looked import Look, Proven, Watched
from app.services.tasks.watching.numbers import numbers_in
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.value_look import ValueLook, is_same_text

#: A rate that moved this little between two reads is one rate, still moving.
_STILL_MOVING: Final = 0.02


async def look(watched: Watched, page: Page, now: datetime) -> Look:
    """Look at a page once for a watch."""
    if watched.watch.template is WatchTemplate.NEW_ITEMS:
        return await ListLook(watched, page, now).take()
    return await ValueLook(watched, page, now).take()


def says_the_same(watch: TaskWatch, one: Proven, other: Proven) -> bool:
    """Whether two looks at one source at one time saw the same, the second one nothing to tell."""
    if other.finding is not None:
        return False
    if watch.template is not WatchTemplate.THRESHOLD:
        return watch.template is WatchTemplate.NEW_ITEMS or is_same_text(
            one.value or "", other.value or ""
        )
    was, now = numbers_in(one.value or ""), numbers_in(other.value or "")
    return bool(was) and bool(now) and abs(now[0] - was[0]) <= abs(was[0]) * _STILL_MOVING
