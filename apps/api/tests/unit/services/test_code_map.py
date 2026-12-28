"""Reading GAIA's own code: what the model gets when the service answers, is slow, is down or is not there."""

from collections.abc import Iterator

import httpx
import pytest
import respx

from app.agents.tools.code_tool import read_own_code
from app.agents.tools.core.registry import ToolRegistry
from app.config.settings import settings
from app.constants.code_map import CODE_MAP_MAX_CHARS

URL = "http://code-map:8940"


@pytest.fixture
def code_map(monkeypatch: pytest.MonkeyPatch) -> Iterator[respx.Router]:
    monkeypatch.setattr(settings, "CODE_MAP_URL", URL)
    with respx.mock as router:
        yield router


async def _read(query: str = "record_undelivered") -> str:
    return str(await read_own_code.ainvoke({"query": query}))


async def test_the_answer_names_the_release_it_is_from(code_map: respx.Router) -> None:
    route = code_map.post(f"{URL}/explore").respond(
        json={"release": "abc123", "text": "def f(): ..."}
    )
    assert await _read() == "GAIA's code at release abc123:\ndef f(): ..."
    assert route.calls.last.request.content == b'{"query":"record_undelivered"}'


async def test_a_long_answer_is_cut_and_says_how_to_see_the_rest(code_map: respx.Router) -> None:
    code_map.post(f"{URL}/explore").respond(json={"release": "r", "text": "x" * 50_000})
    said = await _read()
    assert len(said) < CODE_MAP_MAX_CHARS + 200
    assert said.endswith("(cut: name fewer functions to see the rest)")


@pytest.mark.parametrize("trouble", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
async def test_a_service_that_is_down_costs_the_answer_not_the_turn(
    code_map: respx.Router, trouble: Exception
) -> None:
    code_map.post(f"{URL}/explore").mock(side_effect=trouble)
    assert (await _read()).startswith("Error: GAIA's code could not be read just now.")


async def test_busy_is_an_error_too(code_map: respx.Router) -> None:
    code_map.post(f"{URL}/explore").respond(503, json={"error": "busy"})
    assert (await _read()).startswith("Error: ")


@pytest.mark.parametrize(("url", "offered"), [(None, False), (URL, True)])
def test_the_tool_exists_only_where_the_service_does(
    monkeypatch: pytest.MonkeyPatch, url: str | None, offered: bool
) -> None:
    monkeypatch.setattr(settings, "CODE_MAP_URL", url)
    registry = ToolRegistry()
    registry._initialize_categories()
    assert ("read_own_code" in registry.get_tool_names()) is offered
