"""The web and the model as watches meet them in tests: pages a test writes, and answers it scripts."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import httpx
from pydantic import BaseModel

from app.models.web_search_models import ResearchSearchResult, SearchResultItem
from app.services.tasks.watching import fetching, planning, questions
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


class Model:
    """The model a watch asks when it is in doubt: scripted, and keeping every question."""

    def __init__(self) -> None:
        #: By question, what it answers from now on: the fields that differ from UNSURE.
        self.says: dict[str, dict[str, object] | Exception] = {}
        self.asked: list[tuple[str, str]] = []

    async def __call__(
        self, schema: type[BaseModel], prompt: str, *, label: str, **_: object
    ) -> BaseModel:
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
            yield httpx.Response(said[0], text=said[1], request=httpx.Request("GET", url))

        self._opened += 1
        if self._opened == 1:
            self._stand_ins = [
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
