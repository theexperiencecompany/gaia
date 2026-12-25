"""smoke-web.sh edge-cache: a page Cloudflare stops caching fails, and so does a visitor's own page it starts caching."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

from http_stub import Response, Routes, serve
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "smoke-web.sh"
CACHED = ("/", "/pricing", "/compare", "/blog", "/fr/compare", "/c", "/todos", "/login")
PER_VISITOR = ("/login?return_url=%2Ftodos", "/login?error=1", "/desktop-login")


def _page(cache: str | None, status: int = 200) -> Response:
    return (status, {} if cache is None else {"cf-cache-status": cache}, "<html></html>")


def _site(**changed: Response | list[Response]) -> Routes:
    routes: Routes = {page: [_page("MISS"), _page("HIT")] for page in CACHED}
    routes |= {page: _page("BYPASS") for page in PER_VISITOR}
    return routes | {f"/{name}": answer for name, answer in changed.items()}


def _run(routes: Routes) -> subprocess.CompletedProcess[str]:
    with serve(routes) as base:
        return subprocess.run(
            ["bash", str(SCRIPT), "edge-cache", "--wait", "0"],
            capture_output=True,
            text=True,
            env={**os.environ, "SMOKE_BASE_URL": base},
            check=False,
        )


def test_pages_that_fill_the_cache_on_the_first_read_pass() -> None:
    proc = _run(_site())
    assert proc.returncode == 0, proc.stderr
    assert "/pricing: 200 MISS, 200 HIT" in proc.stdout


@pytest.mark.parametrize(
    "answer",
    [_page(None), _page("DYNAMIC"), _page("MISS"), _page("HIT", 404)],
    ids=["no-cache-header", "dynamic", "always-a-miss", "a-cached-404"],
)
def test_a_page_the_edge_never_answers_fails_by_name(answer: Response) -> None:
    proc = _run(_site(c=answer))
    assert proc.returncode == 1
    assert "/c never came from the edge cache in 6 reads" in proc.stderr
    assert "/pricing never" not in proc.stderr


@pytest.mark.parametrize("status", [200, 302])
@pytest.mark.parametrize("page", PER_VISITOR)
def test_a_shared_copy_of_a_page_made_for_one_visitor_fails(page: str, status: int) -> None:
    proc = _run(_site() | {page: [_page("MISS", status), _page("HIT", status)]})
    assert proc.returncode == 1
    assert f"{page} came from the shared cache" in proc.stderr


def test_the_plain_sign_in_page_may_be_shared_and_must_be() -> None:
    proc = _run(_site(login=_page("DYNAMIC")))
    assert proc.returncode == 1
    assert "/login never came from the edge cache in 6 reads" in proc.stderr
