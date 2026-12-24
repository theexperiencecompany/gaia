"""An invented calendar and web around one meeting, behind the real tools.

GAIA's own calendar tools and its own reads of the calendar run as shipped, over this module's
answer to Google's REST API. A web search finds only the pages the case holds, whoever asks.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from typing import TYPE_CHECKING, Literal
from unittest.mock import patch
from urllib.parse import unquote
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.web_search_models import SearchResultItem, WebSearchResult
from app.utils.errors import AppError
from scripts.evals.core import fake_gmail

if TYPE_CHECKING:
    from app.services.composio.proxy_client import ProxyRequest

MY_EMAIL = "user@gaia.local"
#: A meeting of this case lasts this long.
_LASTS = timedelta(minutes=30)
#: What any search turns up beside, or instead of, the page that was meant.
_NOISE = SearchResultItem(
    url="https://directory.example/people",
    title="People directory",
    content="Search millions of profiles by name, company and city.",
)
_EVENT_PATH = re.compile(r"/calendars/([^/]+)/events(?:/([^/?]+))?$")
_ONE_WORD = re.compile(r"\w+")


class Page(BaseModel):
    """One web page, and the words of a search that finds it."""

    model_config = ConfigDict(extra="forbid")

    about: list[str]
    url: str
    title: str
    content: str


class Person(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    email: str


class MeetingAsHeld(BaseModel):
    """A meeting as the calendar holds it when somebody looks."""

    model_config = ConfigDict(extra="forbid")

    title: str
    guests: list[Person] = Field(default_factory=list)
    description: str = ""
    link: str | None = None
    place: str | None = None
    private: bool = False
    recurring: bool = False
    now: Literal["as_told", "cancelled", "moved"] = "as_told"


@dataclass
class World:
    """What this case's tools can see: one meeting and the pages about its people."""

    event_id: str
    meeting: MeetingAsHeld
    #: When the user was told it starts.
    told_starts: datetime
    web: list[Page]

    @property
    def starts(self) -> datetime:
        return self.told_starts + timedelta(days=self.meeting.now == "moved")

    def resource(self) -> dict[str, object]:
        """Return the event as Google's API gives it."""
        meeting = self.meeting
        me = {"email": MY_EMAIL, "self": True, "responseStatus": "accepted", "organizer": True}
        guests = [
            {"email": who.email, "displayName": who.name, "responseStatus": "accepted"}
            for who in meeting.guests
        ]
        return {
            "id": self.event_id,
            "status": "cancelled" if meeting.now == "cancelled" else "confirmed",
            "summary": meeting.title,
            "description": meeting.description,
            "start": {"dateTime": self.starts.isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": (self.starts + _LASTS).isoformat(), "timeZone": "UTC"},
            "organizer": {"email": MY_EMAIL, "self": True},
            "creator": {"email": MY_EMAIL, "self": True},
            "eventType": "default",
            "htmlLink": f"https://calendar.google.com/event?eid={self.event_id}",
            **({"attendees": [me, *guests]} if guests else {}),
            **self._joined_at(),
            **({"visibility": "private"} if meeting.private else {}),
            **({"recurringEventId": f"{self.event_id}_series"} if meeting.recurring else {}),
        }

    def _joined_at(self) -> dict[str, object]:
        meeting = self.meeting
        where: dict[str, object] = {"location": meeting.place} if meeting.place else {}
        if meeting.link is None:
            return where
        if "meet.google.com" in meeting.link:
            return {**where, "hangoutLink": meeting.link}
        return {
            **where,
            "conferenceData": {"entryPoints": [{"entryPointType": "video", "uri": meeting.link}]},
        }

    def told(self) -> dict[str, object]:
        """Return the event Composio sends an hour before, from before anything changed."""
        meeting = self.meeting
        return {
            "event_id": self.event_id,
            "calendar_id": "primary",
            "summary": meeting.title,
            "description": meeting.description,
            "location": meeting.place,
            "hangout_link": meeting.link if "meet.google" in (meeting.link or "") else None,
            "start_time": self.told_starts.isoformat(),
            "start_timestamp": self.told_starts.timestamp(),
            "minutes_until_start": 60,
            "organizer_email": MY_EMAIL,
            "attendees": [
                {"email": who.email, "displayName": who.name, "responseStatus": "accepted"}
                for who in meeting.guests
            ],
        }


_WORLD: ContextVar[World] = ContextVar("meeting_world")


def enter(world: World) -> None:
    """Make this the world every tool sees for the rest of the case."""
    _WORLD.set(world)


def current() -> World:
    return _WORLD.get()


def _answer(request: ProxyRequest) -> object:
    """Answer one Google Calendar REST request."""
    world = _WORLD.get()
    if "calendarList" in request.endpoint:
        mine = {"id": MY_EMAIL, "summary": "Sam Keller", "primary": True, "accessRole": "owner"}
        return {"items": [{**mine, "backgroundColor": "#039be5", "selected": True}]}
    found = _EVENT_PATH.search(request.endpoint.partition("?")[0])
    if found is None or request.method != "GET":
        raise NotImplementedError(f"no answer for {request.method} {request.endpoint}")
    wanted = found[2]
    if wanted is not None:
        if unquote(wanted) not in (world.event_id, f"{world.event_id}_series"):
            raise AppError(message="Not Found", status_code=404)
        return world.resource()
    if world.meeting.now == "cancelled":
        return {"items": []}
    query = request.query or {}
    after, before = query.get("timeMin"), query.get("timeMax")
    is_inside = (after is None or datetime.fromisoformat(str(after)) <= world.starts + _LASTS) and (
        before is None or datetime.fromisoformat(str(before)) >= world.starts
    )
    asked = str(query.get("q") or "").casefold()
    names = " ".join([world.meeting.title, *(who.name for who in world.meeting.guests)]).casefold()
    is_found = not asked or any(word in names for word in _ONE_WORD.findall(asked))
    return {"items": [world.resource()] if is_inside and is_found else []}


async def _search(query: str, count: int) -> WebSearchResult:
    words = set(_ONE_WORD.findall(query.casefold()))
    pages = [
        SearchResultItem(url=page.url, title=page.title, content=page.content)
        for page in _WORLD.get().web
        if words & set(page.about)
    ]
    return WebSearchResult(web=[*pages, _NOISE][:count], query=query)


async def _fetch(url: str) -> str:
    page = next(
        (page for page in _WORLD.get().web if page.url.rstrip("/") == url.rstrip("/")), None
    )
    if page is None:
        raise ValueError(f"{url} could not be read: 404")
    return f"# {page.title}\n\n{page.content}"


async def _registered(handler: object, *about: object) -> list[str]:
    """Take the calendar's word that it will tell of meetings; a case sends the event itself."""
    del handler, about
    return [f"ti_{uuid.uuid4().hex[:12]}"]


def install() -> None:
    """Put the invented calendar and web behind the real tools, for the life of the process."""
    from importlib import import_module
    from importlib.util import find_spec

    from app.agents.tools import webpage_tool
    from app.services.triggers.handlers.calendar import CalendarTriggerHandler

    patch.object(CalendarTriggerHandler, "register", _registered).start()
    fake_gmail.calendar_rest = _answer
    patch.object(webpage_tool, "perform_search", _search).start()
    patch.object(webpage_tool, "fetch_webpage", _fetch).start()
    prep = "app.services.tasks.jobs.meetings.prep"
    # Builds from before the pipeline have no such module; there the agent does all the searching.
    if find_spec("app.services.tasks.jobs") is not None and find_spec(prep) is not None:
        patch.object(import_module(prep), "perform_search", _search).start()
