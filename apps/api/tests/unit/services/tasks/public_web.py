"""The public web for tests of what GAIA reads there: every address answered from a dict, the client real."""

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import respx

from app.utils import url_safety

_PUBLIC = "93.184.216.34"
#: A name anyone can point at a machine inside the network GAIA runs in.
INSIDE = "inside.example"


@contextmanager
def public_web(pages: Mapping[str, httpx.Response | Exception]) -> Generator[respx.Router]:
    """Answer each address with what pages holds for it when it is asked."""

    def _answer(request: httpx.Request) -> httpx.Response:
        said = pages[str(request.url)]
        if isinstance(said, Exception):
            raise said
        return said

    def _resolve(host: str, _port: int) -> list[str]:
        return ["10.0.0.5" if host == INSIDE else _PUBLIC]

    with patch.object(url_safety, "_resolve", _resolve), respx.mock(assert_all_called=False) as web:
        web.get().mock(side_effect=_answer)
        yield web
