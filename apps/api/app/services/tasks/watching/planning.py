"""Making a watch of a sentence: the model plans it once and finds the value; after that code does the reading."""

from datetime import UTC, datetime

from bs4 import BeautifulSoup
import httpx
from pydantic import AwareDatetime, BaseModel, Field

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, metered_config
from app.agents.prompts.task_prompts import WATCH_PICK_PROMPT, WATCH_PLAN_PROMPT
from app.constants.tasks import (
    CODE_RUNGS,
    WATCH_FLOOR_MINUTES,
    WATCH_READ_SECONDS,
    WATCH_SLOWEST_MINUTES,
    WATCH_WORDS_MAX,
    PickKind,
    WatchRung,
    WatchTemplate,
)
from app.models.task_models import WatchCondition, WatchPick, WatchSource
from app.schemas.tasks import WatchReadRequest, WatchReadResponse, WatchTriggerInput
from app.services.hil.utils import untrusted_fence
from app.services.tasks.watching.beginning import begin_watching
from app.utils.errors import AppError
from app.utils.favicon_utils import BROWSER_UA
from app.utils.timezone import Timezone
from app.utils.url_safety import open_public_http_url

_SAMPLE_MAX_CHARS = 24_000
_PICK_TRIES = 2
_HELD = StructuredCallOptions(schema_held=True)


class _Plan(BaseModel):
    template: WatchTemplate
    label: str
    rung: WatchRung
    url: str | None
    direction: str | None = Field(description='"below" or "above", for a threshold')
    value: float | None
    unit: str | None
    target: str | None
    states: list[str]
    final_states: list[str]
    reply_from: str | None
    reply_by: AwareDatetime | None
    every_minutes: int
    about: list[str]
    question: str | None


class _Found(BaseModel):
    found: bool
    kind: PickKind
    at: str
    id_key: str | None
    title_key: str | None


async def read_sentence(user_id: str, asked: WatchReadRequest, timezone: str) -> WatchReadResponse:
    """Return the watch a sentence describes with what it reads now, a question, or why it can't be watched."""
    now = datetime.now(Timezone.parse_strict(timezone).tzinfo)
    plan = await ainvoke_structured(
        _Plan,
        WATCH_PLAN_PROMPT.format(
            now=now.isoformat(timespec="minutes"),
            sentence=asked.sentence,
            url=asked.url or "(none)",
        ),
        label="task_watch_plan",
        config=metered_config(user_id),
        options=_HELD,
    )
    if plan.question:
        return WatchReadResponse(question=plan.question)
    answer = await _read_at(user_id, _drafted(asked, plan, plan.rung, plan.url or asked.url))
    if answer.trouble is None or asked.url is None or plan.url in (None, asked.url):
        return answer
    # The address the model named does not work; the page they gave is still there.
    return await _read_at(user_id, _drafted(asked, plan, WatchRung.PAGE, asked.url))


async def _read_at(user_id: str, watch: WatchTriggerInput) -> WatchReadResponse:
    """Read a drafted watch once, first finding where its value is when its source does not say."""
    if watch.source.rung not in CODE_RUNGS or watch.source.url is None:
        return WatchReadResponse(watch=watch)
    if watch.template is WatchTemplate.UPTIME or watch.source.rung is WatchRung.FEED:
        return await _tried(watch)
    return await _with_its_value_found(user_id, watch)


async def _with_its_value_found(user_id: str, watch: WatchTriggerInput) -> WatchReadResponse:
    """Have the model point at the value, and believe it only once code has read it there."""
    try:
        sample = await _sample(watch.source.url or "")
    except (httpx.HTTPError, ValueError):
        return WatchReadResponse(trouble=f"GAIA couldn't open {watch.source.site or 'that page'}")
    trouble = ""
    answer = WatchReadResponse(trouble=f"GAIA couldn't find {watch.source.label} there")
    for _ in range(_PICK_TRIES):
        found = await ainvoke_structured(
            _Found,
            WATCH_PICK_PROMPT.format(
                wanted=_wanted(watch),
                url=watch.source.url,
                trouble=trouble,
                fence=untrusted_fence(),
                sample=sample,
            ),
            label="task_watch_pick",
            config=metered_config(user_id),
            options=_HELD,
        )
        if not found.found:
            return answer
        pick = WatchPick(
            kind=found.kind, at=found.at, id_key=found.id_key, title_key=found.title_key
        )
        rung = WatchRung.API if pick.kind is PickKind.JSON else WatchRung.PAGE
        source = watch.source.model_copy(update={"pick": pick, "rung": rung})
        answer = await _tried(watch.model_copy(update={"source": source}))
        if answer.trouble is None:
            return answer
        trouble = f"You last said {found.kind.value} at {found.at!r}, and reading there failed."
    return answer


async def _tried(watch: WatchTriggerInput) -> WatchReadResponse:
    """Read the watch once, the way every later check will."""
    try:
        begun = await begin_watching(watch)
    except AppError as refused:
        return WatchReadResponse(trouble=refused.message)
    reading = begun.watch.last_value or (f"{len(begun.keys)} there now" if begun.keys else None)
    return WatchReadResponse(watch=watch, reading=reading)


async def _sample(url: str) -> str:
    """Return what an address sends, a page cut down to where a value could be."""
    async with (
        httpx.AsyncClient(timeout=WATCH_READ_SECONDS, headers={"User-Agent": BROWSER_UA}) as client,
        open_public_http_url(url, lambda hop: client.stream("GET", hop)) as response,
    ):
        response.raise_for_status()
        await response.aread()
        text = response.text
        is_page = "html" in response.headers.get("content-type", "")
    if not is_page:
        return text[:_SAMPLE_MAX_CHARS]
    page = BeautifulSoup(text, "html.parser")
    described = [
        str(script) for script in page.find_all("script", attrs={"type": "application/ld+json"})
    ]
    for tag in page.find_all(["script", "style", "svg", "noscript", "iframe", "nav", "footer"]):
        tag.decompose()
    return ("\n".join(described) + "\n" + str(page.body or page))[:_SAMPLE_MAX_CHARS]


def _wanted(watch: WatchTriggerInput) -> str:
    if watch.template is WatchTemplate.THRESHOLD:
        return f"{watch.source.label}, its number"
    if watch.template is WatchTemplate.NEW_ITEMS:
        return f"the whole list {watch.source.label} would show up on, with every entry it has now"
    return f"{watch.source.label}, its status"


def _drafted(
    asked: WatchReadRequest, plan: _Plan, planned: WatchRung, url: str | None
) -> WatchTriggerInput:
    rung = planned if url is not None else WatchRung.AGENT
    return WatchTriggerInput(
        sentence=asked.sentence,
        template=plan.template,
        source=WatchSource(
            rung=rung,
            label=plan.label,
            site=httpx.URL(url).host if url is not None else None,
            url=url,
        ),
        condition=WatchCondition(
            direction="above"
            if plan.direction == "above"
            else "below"
            if plan.direction == "below"
            else None,
            value=plan.value,
            unit=plan.unit,
            target=plan.target,
            states=plan.states,
            final_states=plan.final_states,
            about=[word for word in plan.about if word.strip()][:WATCH_WORDS_MAX],
            reply_from=plan.reply_from,
            reply_by=plan.reply_by.astimezone(UTC) if plan.reply_by is not None else None,
        ),
        every_minutes=min(
            max(plan.every_minutes, WATCH_FLOOR_MINUTES[rung]), WATCH_SLOWEST_MINUTES
        ),
    )
