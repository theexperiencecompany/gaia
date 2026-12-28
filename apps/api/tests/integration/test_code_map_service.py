"""The code-map service as a process: what reaches CodeGraph, and what a caller gets when it is slow, busy or fed nonsense."""

import asyncio
from collections.abc import AsyncGenerator
import os
from pathlib import Path
import socket

import httpx
import pytest

SERVER = Path(__file__).resolve().parents[3] / "code-map" / "server.mjs"
#: Stands in for the codegraph command: it prints its own arguments, one per line.
FAKE_CODEGRAPH = """#!/bin/sh
case "$*" in *slowly*) sleep 0.4;; *breaks*) echo "no index at /code" >&2; exit 1;; esac
printf '%s\\n' "$@"
"""


@pytest.fixture
async def service(tmp_path: Path) -> AsyncGenerator[httpx.AsyncClient]:
    command = tmp_path / "codegraph"
    command.write_text(FAKE_CODEGRAPH)
    command.chmod(0o755)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    process = await asyncio.create_subprocess_exec(
        "node",
        str(SERVER),
        cwd=tmp_path,
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "PORT": str(port),
            "RELEASE": "abc123",
        },
        stdout=asyncio.subprocess.PIPE,
    )
    assert process.stdout is not None
    await asyncio.wait_for(process.stdout.readline(), timeout=20)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=20) as client:
        yield client
    process.terminate()
    await process.wait()


async def test_it_says_which_release_it_reads(service: httpx.AsyncClient) -> None:
    assert (await service.get("/health")).json() == {"release": "abc123"}


@pytest.mark.parametrize("query", ["reminder scheduler", "--help", "$(id); `id` && ls /"])
async def test_a_question_reaches_codegraph_as_one_word_and_never_as_a_flag_or_a_command(
    service: httpx.AsyncClient, query: str
) -> None:
    answered = await service.post("/explore", json={"query": f"  {query} "})
    assert answered.json() == {
        "release": "abc123",
        "text": f"explore\n--max-files\n6\n--\n{query}\n",
    }


@pytest.mark.parametrize(
    ("body", "status"),
    [("{", 400), ('{"query": 3}', 400), ('{"query": " "}', 400), ("x" * 5000, 413)],
)
async def test_a_body_that_asks_nothing_is_refused(
    service: httpx.AsyncClient, body: str, status: int
) -> None:
    assert (await service.post("/explore", content=body)).status_code == status


async def test_a_failure_says_nothing_of_the_inside_and_the_next_question_works(
    service: httpx.AsyncClient,
) -> None:
    broken = await service.post("/explore", json={"query": "breaks"})
    assert (broken.status_code, broken.json()) == (500, {"error": "the code could not be read"})
    assert (await service.post("/explore", json={"query": "works"})).status_code == 200


async def test_more_questions_than_it_can_hold_are_turned_away_and_the_rest_are_answered(
    service: httpx.AsyncClient,
) -> None:
    asked = [service.post("/explore", json={"query": f"slowly {n}"}) for n in range(24)]
    statuses = [answer.status_code for answer in await asyncio.gather(*asked)]
    assert sorted(set(statuses)) == [200, 503]
    assert statuses.count(200) == 20
