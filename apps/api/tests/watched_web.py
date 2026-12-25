"""The web and the model as watches meet them in tests: pages a test writes, and answers it scripts."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import patch

import httpx
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel

from app.models.task_models import TaskWatch, WatchSource
from app.models.watch_models import WatchMemory, WatchPick
from app.models.web_search_models import ResearchSearchResult, SearchResultItem
from app.services.tasks.watching import beginning, fetching, moving, planning, questions
from app.services.tasks.watching.beginning import first_look
from app.services.tasks.watching.fetching import Fetched
from app.services.tasks.watching.looked import Look, Proven, Watched
from app.services.tasks.watching.looking import look
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.seen import Seen
from app.utils.exceptions import FetchError

#: What the model answers when a test says nothing: it does not find it, and nothing new is news.
UNSURE: dict[str, dict[str, object]] = {
    "task_watch_look": {
        "page_is_about": "something else",
        "same_thing": False,
        "lines": [],
        "value": None,
        "happened": "cannot_tell",
        "is_over": False,
        "why": "it shows something else",
    },
    "task_watch_list": {
        "page_is_about": "something else",
        "same_thing": False,
        "which_list": None,
        "empty_line": None,
        "why": "it shows something else",
    },
    "task_watch_plan": {
        "urls": [],
        "search": "",
        "is_everywhere": False,
        "needs_sign_in": False,
        "reply_from": None,
        "reply_by": None,
        "question": None,
    },
    "task_watch_setup": {
        "kind": "elsewhere",
        "label": "Desk",
        "lines": [],
        "which_list": None,
        "value": None,
        "direction": None,
        "limit": None,
        "counts": None,
        "every_change": False,
        "states": [],
        "final_states": [],
        "is_true_now": False,
        "shows_new": True,
        "by": None,
        "every_minutes": 60,
        "question": None,
    },
    "task_watch_count": {"counts": [], "maybe": []},
    "task_watch_news": {"line": None, "happened": False, "why": "nothing about it"},
}


async def _fetch(user_id: str, source: WatchSource) -> Fetched:
    """Read a source as the real one does, for somebody: an app is read as the user it belongs to."""
    if not user_id:
        raise AssertionError(f"{source.label} is read for nobody")
    return await fetching.fetch(user_id, source)


class Model:
    """The model a watch asks when it is in doubt: scripted, and keeping every question."""

    def __init__(self) -> None:
        #: By question, what it answers from now on: the fields that differ from UNSURE.
        self.says: dict[str, dict[str, object] | Exception] = {}
        self.asked: list[tuple[str, str]] = []

    async def __call__(
        self,
        schema: type[BaseModel],
        prompt: str,
        *,
        label: str,
        config: RunnableConfig,
        **_: object,
    ) -> BaseModel:
        if not config.get("configurable", {}).get("user_id"):
            raise AssertionError(f"{label} is counted for nobody")
        self.asked.append((label, prompt))
        said = self.says.get(label, {})
        if isinstance(said, Exception):
            raise said
        return schema.model_validate({**UNSURE.get(label, {}), **said})

    def count(self, label: str) -> int:
        """Return how often a question was asked."""
        return sum(asked == label for asked, _ in self.asked)


@dataclass
class Web:
    """The pages watches read: what each address says now, and every time one was asked."""

    says: dict[str, tuple[int, str] | Exception] = field(default_factory=dict)
    #: What a browser shows where the served page is an empty shell.
    draws: dict[str, str] = field(default_factory=dict)
    #: What each search finds: addresses with their titles.
    finds: dict[str, dict[str, str]] = field(default_factory=dict)
    #: The addresses that send a file of text and not a page.
    plain: set[str] = field(default_factory=set)
    asked: list[str] = field(default_factory=list)
    model: Model = field(default_factory=Model)
    _opened: int = 0
    _stand_ins: list[Any] = field(default_factory=list)

    def put(self, url: str, body: str, status: int = 200) -> None:
        self.says[url] = (status, body)

    def cut(self, url: str) -> None:
        """Make a site not answer at all."""
        self.says[url] = httpx.ConnectError("no route")

    @contextmanager
    def open(self) -> Generator[None]:
        """Answer watches from here; only the network is pretend, the reading is real.

        Two at once share one stand-in: patches undone in another order would leave one behind.
        """

        @asynccontextmanager
        async def _answer(url: str, _opener: object) -> AsyncGenerator[httpx.Response]:
            self.asked.append(url)
            said = self.says[url]
            if isinstance(said, Exception):
                raise said
            kind = "text/plain" if url in self.plain else "text/html"
            yield httpx.Response(
                said[0],
                content=said[1].encode(),
                headers={"content-type": f"{kind}; charset=utf-8"},
                request=httpx.Request("GET", url),
            )

        self._opened += 1
        if self._opened == 1:
            self._stand_ins = [
                *(patch.object(each, "fetch", _fetch) for each in (beginning, moving, planning)),
                patch.object(fetching, "open_public_http_url", _answer),
                patch.object(fetching, "drawn_markup", self._draw),
                patch.object(fetching, "search_for_watch", self._search),
                patch.object(planning, "search_for_research", self._search_once),
                patch.object(questions, "ainvoke_structured", self.model),
            ]
            for stand_in in self._stand_ins:
                stand_in.start()
        try:
            yield
        finally:
            self._opened -= 1
            if not self._opened:
                for stand_in in self._stand_ins:
                    stand_in.stop()

    async def _search(self, query: str, count: int) -> list[SearchResultItem]:
        found = self.finds.get(query, {})
        items = [SearchResultItem(url=url, title=title) for url, title in found.items()]
        return items[:count]

    async def _search_once(self, query: str, count: int) -> ResearchSearchResult:
        return ResearchSearchResult(results=await self._search(query, count))

    async def _draw(self, url: str) -> tuple[str, str]:
        """Draw a page as a browser would; one whose scripts add nothing stays as it is served."""
        if url in self.draws:
            return self.draws[url], url
        said = self.says[url]
        if isinstance(said, Exception) or said[0] >= 400:
            raise FetchError("it did not load", url=url)
        return said[1], url


def a_watch(template: str, url: str, pick: WatchPick, **condition: object) -> TaskWatch:
    """Return a watch on what pick names at an address."""
    return TaskWatch.model_validate(
        {
            "sentence": "tell me when it happens",
            "template": template,
            "source": {"rung": "page", "label": "Desk", "url": url, "pick": pick.model_dump()},
            "condition": condition,
            "every_minutes": 60,
        }
    )


class Watcher:
    """A watch living from one look to the next, as its stored memory would have it."""

    def __init__(self, watch: TaskWatch, web: Web, now: datetime) -> None:
        self.watch, self.web, self.now = watch, web, now
        self.memory = WatchMemory()
        self._seen: Seen | None = None

    async def begin(self, page: Page) -> None:
        looked = await first_look("u1", self.watch, page, self.now)
        assert isinstance(looked, Proven)
        self.memory, self._seen = looked.memory, looked.seen

    async def sees(self, page: Page, after: timedelta = timedelta(hours=1)) -> Look:
        assert self._seen is not None
        self.now += after
        looked = await look(Watched("u1", self.watch, self.memory, self._seen), page, self.now)
        self.memory = looked.memory
        if isinstance(looked, Proven):
            self._seen = looked.seen
        return looked


def told(looked: Look) -> str | None:
    """Return what a proven look has to tell, if anything."""
    assert isinstance(looked, Proven), looked
    return None if looked.finding is None else looked.finding.text


def line_at(page: Page, words: str) -> int:
    """Return the number of the first line with these words."""
    return next(at for at, line in enumerate(page.lines) if words in line.text)
