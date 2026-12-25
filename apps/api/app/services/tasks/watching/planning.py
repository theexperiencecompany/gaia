"""Making a watch of a sentence: find where it can be seen, say what to read there, and prove it would have noticed.

The model reads the sentence and points at lines; code does the rest and believes nothing it
cannot read itself. A watch that would not notice its own event is never offered.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
import re
from typing import Final

import httpx
from pydantic import JsonValue

from app.config.oauth_config import get_integration_by_tool_slug
from app.constants.tasks import (
    WATCH_FLOOR_MINUTES,
    WATCH_SEARCH_FLOOR_MINUTES,
    WATCH_SEARCH_RESULTS,
    WATCH_UNHURRIED_MINUTES,
    WatchRung,
    WatchTemplate,
)
from app.models.task_models import WatchCondition, WatchSource
from app.models.watch_models import WatchPick
from app.schemas.tasks import WatchReadRequest, WatchReadResponse, WatchTriggerInput
from app.services.tasks.watching import questions
from app.services.tasks.watching.beginning import first_look, slowest_allowed, watch_of
from app.services.tasks.watching.documents import FEED_PATH
from app.services.tasks.watching.fetching import Fetched, Unseen, fetch
from app.services.tasks.watching.lists import EntryList, lists_on, title_key
from app.services.tasks.watching.looked import Unproven
from app.services.tasks.watching.page import FILE_OF_TEXT, Page
from app.services.tasks.watching.rehearsing import would_notice
from app.services.tasks.watching.value_look import currency_at, has_number, number_at, spots_for
from app.utils.search import search_for_research
from app.utils.timezone import Timezone
from app.utils.url_safety import assert_safe_url_shape

#: The most places one sentence is looked for in.
_PLACES_MAX: Final = 4
#: A feed that has this share of a page's list is the same list, told more simply.
_SAME_LIST: Final = 0.4
_SAME_ENTRIES: Final = 3
_KINDS: Final = {
    "number": WatchTemplate.THRESHOLD,
    "state": WatchTemplate.STATE,
    "list": WatchTemplate.NEW_ITEMS,
    "uptime": WatchTemplate.UPTIME,
}
_HAS_HAPPENED: Final = "reports that it has really happened, not that it may, might or is rumoured"
_ONLY_THEIRS: Final = (
    "Only your own account shows that. Ask in chat, where GAIA can use the apps you connected"
)
#: A price a page does not have will not turn up there by waiting.
_ABOUT_MONEY = re.compile(
    r"[$£€₹¥]|\b(?:price|cost|cheap|expensive|usd|eur|gbp|inr)", re.IGNORECASE
)
_BY_SEARCHING: Final = ". It can be watched by searching the web, without an address"
_NOWHERE: Final = "GAIA found no public page that shows it. Give it the address of one"
_PART_OF_A_LIST: Final = (
    "That page shows only a part of its list, and not the newest first, so a new entry could be "
    "missed. Give GAIA the list sorted by newest"
)


class _NotThereYet(WatchReadResponse):
    """Nothing on a page says it or lists it, as far as the model can tell; some day something may."""

    #: What they asked about, in a few words.
    label: str


async def read_sentence(user_id: str, asked: WatchReadRequest, timezone: str) -> WatchReadResponse:
    """Return the watch a sentence describes with what it reads now, a question, or why it can't be watched."""
    now = datetime.now(Timezone.parse_strict(timezone).tzinfo)
    if asked.url is None:
        return await read_anywhere(user_id, asked.sentence, now)
    answer = await read_at(user_id, asked.sentence, asked.url, now)
    if answer.trouble is None:
        return answer
    elsewhere = (await read_anywhere(user_id, asked.sentence, now)).watch
    other = elsewhere.source.url if elsewhere is not None else None
    if other is not None:
        # They named the page, so another one is theirs to choose.
        return WatchReadResponse(trouble=f"{answer.trouble}. It can be watched at {other}")
    if isinstance(answer, _NotThereYet):
        whole = await _whole_page(user_id, asked.sentence, asked.url, answer.label, now)
        if whole is not None:
            return whole
    is_searchable = elsewhere is not None and elsewhere.source.query is not None
    return WatchReadResponse(trouble=f"{answer.trouble}{_BY_SEARCHING if is_searchable else ''}")


async def _whole_page(
    user_id: str, sentence: str, url: str, label: str, now: datetime
) -> WatchReadResponse | None:
    """Watch a page they named for the day it says it: by its headline it is known, and all new on it is judged.

    None when nothing on the page would tell that it is still that page.
    """
    for rung in (WatchRung.PAGE, WatchRung.BROWSER):
        source = WatchSource(rung=rung, label=label, site=_host(url), url=url)
        page = await fetch(user_id, source)
        if isinstance(page, Unseen):
            # A site that turns GAIA away is not tried another way.
            return None
        at = next((at for at, line in enumerate(page.lines) if line.is_headline), None)
        if at is None:
            continue
        pick = WatchPick(title=page.title, spots=spots_for(page, [at], None))
        asked = WatchTriggerInput(
            sentence=sentence,
            template=WatchTemplate.STATE,
            source=source.model_copy(update={"pick": pick}),
            condition=WatchCondition(target=sentence),
            every_minutes=max(WATCH_UNHURRIED_MINUTES, WATCH_FLOOR_MINUTES[rung]),
        )
        tried = await _tried(user_id, asked, page, now)
        if tried.trouble is None:
            return tried
    return None


async def read_anywhere(user_id: str, sentence: str, now: datetime) -> WatchReadResponse:
    """Make the watch wherever it can be seen: a page the model knows or a search finds, else the search itself."""
    plan = await questions.plan_for(user_id, sentence, now)
    if plan.question is not None:
        return WatchReadResponse(question=plan.question)
    if plan.reply_by is not None:
        return _reply_watch(sentence, plan)
    if plan.needs_sign_in:
        return WatchReadResponse(trouble=_ONLY_THEIRS)
    async for url in _places(plan):
        answer = await read_at(user_id, sentence, url, now, is_found=True)
        if answer.trouble is None:
            return answer
    return await _by_searching(user_id, sentence, plan, now)


async def read_app_sentence(
    user_id: str, sentence: str, tool: str, arguments: dict[str, JsonValue], timezone: str
) -> WatchReadResponse:
    """Make the watch on what a connected app's tool answers, read again and again by code."""
    now = datetime.now(Timezone.parse_strict(timezone).tzinfo)
    app = get_integration_by_tool_slug(tool)
    source = WatchSource(
        rung=WatchRung.CONNECTOR,
        label=tool,
        integration_id=app.id if app is not None else None,
        site=app.name if app is not None else None,
        tool=tool,
        arguments=arguments,
    )
    answer = await fetch(user_id, source)
    if isinstance(answer, Unseen):
        return WatchReadResponse(trouble=f"GAIA can't read that with {tool}: {answer.why}")
    return await _on_page(user_id, sentence, source, answer, now)


async def _places(plan: questions.Plan) -> AsyncIterator[str]:
    """Yield the addresses worth trying: those the model is sure of, then what a search finds."""
    given: set[str] = set()
    for url in plan.urls:
        if url not in given and _is_public(url):
            given.add(url)
            yield url
    if plan.is_everywhere:
        return
    # Looked for once, so with the best search there is; what is searched again and again is not.
    for found in (await search_for_research(plan.search, WATCH_SEARCH_RESULTS)).results:
        if len(given) >= _PLACES_MAX:
            return
        if found.url not in given and _is_public(found.url):
            given.add(found.url)
            yield found.url


def _is_public(url: str) -> bool:
    try:
        assert_safe_url_shape(url)
    except ValueError:
        return False
    return True


async def read_at(
    user_id: str, sentence: str, url: str, now: datetime, *, is_found: bool = False
) -> WatchReadResponse:
    """Make the watch at one address, or say why it can't be made there."""
    site = _host(url)
    source = WatchSource(rung=WatchRung.PAGE, label=site, site=site, url=url, is_found=is_found)
    page = await fetch(user_id, source)
    if isinstance(page, Unseen):
        return WatchReadResponse(trouble=f"GAIA couldn't open {site or 'that page'}: {page.why}")
    answer = await _on_page(user_id, sentence, source, page, now)
    if answer.trouble is None or not page.is_web_page:
        return answer
    # What a page's own scripts write is only there once a browser has drawn it.
    source = source.model_copy(update={"rung": WatchRung.BROWSER})
    drawn = await fetch(user_id, source)
    if isinstance(drawn, Unseen):
        return answer
    return await _on_page(user_id, sentence, source, drawn, now)


async def _on_page(
    user_id: str, sentence: str, source: WatchSource, page: Page, now: datetime
) -> WatchReadResponse:
    """Make the watch on a page that was read, and try it out before offering it."""
    named = source.url is not None and not source.is_found
    setup = await questions.what_to_watch(user_id, sentence, page, now, is_named=named)
    if setup.question is not None:
        return WatchReadResponse(question=setup.question)
    pick, not_there = _pick(setup, page), f"GAIA couldn't find it on {source.site or 'that page'}"
    if setup.kind == "elsewhere" or (pick is None and setup.kind != "uptime"):
        is_price = setup.kind == "number" or _ABOUT_MONEY.search(sentence) is not None
        if is_price:
            return WatchReadResponse(trouble=not_there)
        return _NotThereYet(trouble=not_there, label=setup.label)
    awaited = _awaited(sentence, setup)
    if awaited is not None and setup.is_true_now:
        return _so_already(setup.label, setup.value or awaited)
    source = source.model_copy(
        update={"label": setup.label, "pick": pick, "rung": _rung(source, page)}
    )
    if setup.kind == "list":
        source, page = await _simpler_feed(user_id, source, page)
        if not setup.shows_new and not page.is_feed:
            return WatchReadResponse(trouble=_PART_OF_A_LIST)
    return await _tried(user_id, _drafted(sentence, setup, source), page, now)


async def _tried(
    user_id: str, asked: WatchTriggerInput, page: Page, now: datetime
) -> WatchReadResponse:
    """Read the watch once, the way every later check will, and see that it would notice its event."""
    watch = watch_of(asked)
    if watch.template is WatchTemplate.UPTIME:
        return WatchReadResponse(watch=asked, reading="It answers")
    looked = await first_look(user_id, watch, page, now)
    if isinstance(looked, Unproven):
        why = looked.why or "it isn't there"
        return WatchReadResponse(trouble=f"GAIA can't read {asked.source.label} there: {why}")
    if not would_notice(watch, looked.memory.pick, page):
        return WatchReadResponse(trouble=f"GAIA can't follow {asked.source.label} there reliably")
    # A price past its limit already is shown as it is, and told at the first check once they agree.
    return WatchReadResponse(watch=asked, reading=looked.value)


def _so_already(label: str, reads: str) -> WatchReadResponse:
    """Say at once that it has happened: only its next time could be told, or another one was meant."""
    return WatchReadResponse(
        question=f"It is so already: {label} says {reads}. Say which other one you mean, or that you "
        "want to hear the next time it happens."
    )


async def _simpler_feed(user_id: str, source: WatchSource, page: Page) -> tuple[WatchSource, Page]:
    """Watch a page's own feed instead of the page when it has the same list: it keeps its form for years."""
    pick = source.pick
    listed = next((x for x in lists_on(page) if pick and x.path == pick.list_path), None)
    if listed is None:
        return source, page
    for url in page.feeds:
        feed_source = source.model_copy(update={"url": url, "rung": WatchRung.FEED})
        feed: Fetched = await fetch(user_id, feed_source)
        if isinstance(feed, Page) and feed.is_feed and _is_same_list(listed, lists_on(feed)[0]):
            kept = WatchPick(title=feed.title, list_path=FEED_PATH)
            return feed_source.model_copy(update={"pick": kept}), feed
    return source, page


def _is_same_list(one: EntryList, other: EntryList) -> bool:
    """Whether two lists are one, each with the other's newest entry: a feed left behind lacks it."""
    first, second = ([title_key(entry.title) for entry in x.entries] for x in (one, other))
    if not second or first[0] not in second or second[0] not in first:
        return False
    fewest, shared = min(len(first), len(second)), len({*first} & {*second})
    return shared >= max(min(_SAME_ENTRIES, fewest), _SAME_LIST * fewest)


async def _by_searching(
    user_id: str, sentence: str, plan: questions.Plan, now: datetime
) -> WatchReadResponse:
    """Watch a search for what no one page shows; each new result is asked whether it says so."""
    source = WatchSource(
        rung=WatchRung.FEED,
        label=plan.search,
        site="the web",
        query=plan.search,
        pick=WatchPick(title=plan.search, list_path=FEED_PATH),
    )
    page = await fetch(user_id, source)
    if isinstance(page, Unseen):
        return WatchReadResponse(trouble=_NOWHERE)
    asked = WatchTriggerInput(
        sentence=sentence,
        template=WatchTemplate.NEW_ITEMS,
        source=source,
        condition=WatchCondition(counts=_HAS_HAPPENED),
        every_minutes=WATCH_SEARCH_FLOOR_MINUTES,
    )
    return await _tried(user_id, asked, page, now)


def _reply_watch(sentence: str, plan: questions.Plan) -> WatchReadResponse:
    """Return the watch on a reply nobody may send: GAIA looks for it itself when it is due."""
    who, by = plan.reply_from or "them", plan.reply_by
    return WatchReadResponse(
        watch=WatchTriggerInput(
            sentence=sentence,
            template=WatchTemplate.REPLY_BY,
            source=WatchSource(rung=WatchRung.AGENT, label=f"A reply from {who}"),
            condition=WatchCondition(
                reply_from=who, reply_by=by.astimezone(UTC) if by is not None else None
            ),
            every_minutes=WATCH_FLOOR_MINUTES[WatchRung.AGENT],
        )
    )


def _pick(setup: questions.SetUp, page: Page) -> WatchPick | None:
    """Return what the model pointed at, as the page has it; None when it pointed at nothing there."""
    if setup.kind == "list":
        named = questions.list_named(setup.which_list, lists_on(page))
        if named is not None:
            return WatchPick(title=page.title, list_path=named.path)
    lines = [at for at in dict.fromkeys(setup.lines) if 0 <= at < len(page.lines)]
    if not lines:
        return None
    if setup.kind != "number":
        return WatchPick(title=page.title, spots=spots_for(page, lines, None))
    # The lines named may start with the thing's name; the price is where the value quoted stands.
    says = [at for at in lines if has_number(page.lines[at].text, setup.value)]
    if not says:
        return None
    spots = spots_for(page, says, number_at(page.lines[says[0]].text, setup.value))
    return WatchPick(title=page.title, spots=spots)


def _rung(source: WatchSource, page: Page) -> WatchRung:
    if source.tool is not None:
        return WatchRung.CONNECTOR
    if page.is_json:
        return WatchRung.API
    return WatchRung.FEED if page.is_feed else source.rung


def _drafted(sentence: str, setup: questions.SetUp, source: WatchSource) -> WatchTriggerInput:
    """Write the watch down as the user confirms it."""
    template = _KINDS[setup.kind]
    is_number = template is WatchTemplate.THRESHOLD
    slowest = slowest_allowed(template, source)
    # A site is asked as often as it may be: an outage can be over in minutes.
    is_up = template is WatchTemplate.UPTIME
    wanted = slowest if is_up else min(setup.every_minutes, WATCH_UNHURRIED_MINUTES)
    return WatchTriggerInput(
        sentence=sentence,
        template=template,
        source=source,
        condition=WatchCondition(
            direction=setup.direction if is_number else None,
            value=setup.limit if is_number else None,
            unit=currency_at(source.pick.spots[0]) if is_number and source.pick else None,
            target=_awaited(sentence, setup),
            states=setup.states if template is WatchTemplate.STATE else [],
            final_states=setup.final_states if template is WatchTemplate.STATE else [],
            counts=_counting(sentence, setup, source),
            reply_by=setup.by.astimezone(UTC) if setup.by is not None else None,
        ),
        every_minutes=max(wanted, slowest),
    )


def _counting(sentence: str, setup: questions.SetUp, source: WatchSource) -> str | None:
    """Return which entries of a list count; None when every one does, which no file of text means by its lines."""
    if setup.kind != "list":
        return None
    is_text = source.pick is not None and source.pick.list_path == FILE_OF_TEXT
    return setup.counts or (sentence if is_text else None)


def _awaited(sentence: str, setup: questions.SetUp) -> str | None:
    """Return what a state has to become to be told; None when every change is."""
    if setup.kind != "state" or setup.every_change:
        return None
    return setup.counts or sentence


def _host(url: str) -> str:
    return httpx.URL(url).host.removeprefix("www.")
