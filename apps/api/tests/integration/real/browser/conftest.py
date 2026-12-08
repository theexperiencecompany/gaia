"""The browser stack tier: one whole stack per module, on that module's own event loop.

The stack's servers and clients in this process (the fake models, the fixture
site, the observer, the Redis and Motor clients its helpers use) live on the
module's loop, so every test here runs on it too
(pytest.mark.asyncio(loop_scope="module")). Real services only, like the
rest of tests/integration/real; Chrome is required (CHROMIUM_BIN or
google-chrome on PATH), and so are OBSCURA_BIN, the self-host proxy (CADDY_BIN
or caddy on PATH) and, on Linux, FORTRESS_BIN for Fortress's identity test: a
missing binary fails the tier.

With BROWSER_EVAL_OUT set (mise eval:browser) the stack calls the real models
the environment names, whose keys pass the hermetic fence, and each matrix
scenario's chat and outcome are written there (eval_index.py).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Generator, Iterator
import os
from pathlib import Path
import shutil
import time

import pytest
import pytest_asyncio

from tests.integration.real.browser._stack import eval_index
from tests.integration.real.browser._stack.progress import Progress
from tests.integration.real.browser._stack.sandbox import install_browser_use
from tests.integration.real.browser._stack.scenario import (
    SCENARIO_MARK,
    Play,
    real_models,
)
from tests.integration.real.browser._stack.stack import BROWSER_EVAL_OUT, BrowserStack

#: The model credentials a real-model run may keep past the hermetic fence: the dev
#: lane (OpenCode), the providers, Gemini's embeddings.
_REAL_MODEL_KEYS = (
    "DEV_LLM_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "GOOGLE_API_KEY",
)
if real_models():
    # Read by the root conftest's session fence, which runs after this module is imported.
    os.environ.setdefault("HERMETIC_ALLOW_KEYS", ",".join(_REAL_MODEL_KEYS))
#: The module attribute a driven module shortens the API's browser run cap with.
RUN_CAP_ATTRIBUTE = "RUN_CAP_SECONDS"
#: Where under BROWSER_EVAL_OUT each module's stack writes its process logs.
_EVAL_LOGS = "logs"
#: A scenario's call-phase report, for its index row.
_CALL_REPORT = pytest.StashKey[pytest.TestReport]()


@pytest.fixture(autouse=True)
def _autouse_hil_approvals_collection() -> None:
    """Replace the real tier's per-test approvals collection, which this tier must not use.

    That fixture repoints this process's repository layer at a per-worker database
    on the test's own loop; the stack's processes use the stack's own database, which
    the users this process seeds must share, and every scenario's user is new.
    """


@pytest.fixture(scope="session")
def progress(pytestconfig: pytest.Config) -> Progress:
    return Progress(pytestconfig)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def sandbox_venv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Install the pinned browser-use once per worker, for every stack's users' sandboxes."""
    venv = tmp_path_factory.getbasetemp() / "browser-use-venv"
    await install_browser_use(venv)
    return venv


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def stack(
    tmp_path_factory: pytest.TempPathFactory,
    progress: Progress,
    request: pytest.FixtureRequest,
    sandbox_venv: Path,
) -> AsyncIterator[BrowserStack]:
    """Boot the whole browser stack once for the module, and tear every process down after it.

    A driven module that sets RUN_CAP_SECONDS runs its API with that browser run cap.
    """
    cap: int | None = getattr(request.module, RUN_CAP_ATTRIBUTE, None)
    out = os.environ.get(BROWSER_EVAL_OUT)
    if out:
        # A real-model run keeps its logs beside its index: pytest prunes its own temp dirs.
        log_dir = Path(out) / _EVAL_LOGS / request.module.__name__.rsplit(".", 1)[-1]
        # An earlier run into the same out dir left a transcript the bot would read as this one's.
        shutil.rmtree(log_dir, ignore_errors=True)
        log_dir.mkdir(parents=True)
    else:
        log_dir = tmp_path_factory.mktemp("browser-stack")
    browser_stack = BrowserStack(
        log_dir,
        progress,
        sandbox_venv=sandbox_venv,
        real_models=real_models(),
        run_cap_seconds=None if real_models() else cap,
    )
    try:
        await browser_stack.start()
        yield browser_stack
    finally:
        await browser_stack.stop()


@pytest_asyncio.fixture(loop_scope="module")
async def play(stack: BrowserStack, request: pytest.FixtureRequest) -> AsyncIterator[Play]:
    """Give the scenario a new user and their chat; on a real-model run, record its chat and outcome.

    A scenario that failed is stopped: a run it gave up on would otherwise answer into the next one's wait.
    """
    user = await stack.new_user()
    played = Play(stack, user, stack.watch(user.telegram_id))
    started = time.monotonic()
    yield played
    report = request.node.stash.get(_CALL_REPORT, None)
    out = os.environ.get(BROWSER_EVAL_OUT)
    mark = request.node.get_closest_marker(SCENARIO_MARK)
    if out and mark is not None:
        await _record(Path(out), mark, report, played, time.monotonic() - started)
    if report is None or report.failed:
        await played.leave()


async def _record(
    out: Path, mark: pytest.Mark, report: pytest.TestReport | None, played: Play, seconds: float
) -> None:
    """Write a real-model scenario's chat and outcome to the eval index."""
    failure = None
    if report is None or report.failed:
        crash = getattr(report.longrepr, "reprcrash", None) if report else None
        failure = crash.message if crash is not None else "the scenario never ran its checks"
    row = eval_index.outcome(
        mark.kwargs["name"],
        mark.kwargs["expected"],
        failure,
        seconds,
        await eval_index.model_cost(played.stack, played.user.user_id),
    )
    eval_index.record(out, row, played.dm)


@pytest.fixture(autouse=True)
def _scenario_errors(request: pytest.FixtureRequest) -> None:
    """Give each scenario a fresh view of the fake models' errors and the site's posts: an earlier attempt's are not its own."""
    if "stack" in request.fixturenames:
        stack = request.getfixturevalue("stack")
        stack.models.begin_scenario()
        stack.site.begin_scenario()


#: How much of a failure's message a progress line carries; a settle's message ends in every log.
_FAILURE_SAID_CHARS = 1500


@pytest.fixture(autouse=True)
def _said(request: pytest.FixtureRequest, progress: Progress) -> Iterator[None]:
    """Say when each scenario starts and how long it took, past the output capture."""
    started = time.monotonic()
    progress.say(f"{request.node.name} started")
    yield
    progress.say(f"{request.node.name} ended after {time.monotonic() - started:.0f}s")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Say why a scenario failed as it fails, and attach every stack process's log tail and the fake models' refusals.

    Said live because a lane cut at its cap never prints the failure summary.
    """
    report = yield
    if report.when == "call":
        item.stash[_CALL_REPORT] = report
    funcargs = getattr(item, "funcargs", {})
    progress = funcargs.get("progress")
    if report.failed and isinstance(progress, Progress):
        crash = getattr(report.longrepr, "reprcrash", None)
        why = crash.message if crash is not None else str(report.longrepr)
        progress.say(f"{item.name} failed in {report.when}: {why[:_FAILURE_SAID_CHARS]}")
    stack = funcargs.get("stack")
    if report.when == "call" and report.failed and isinstance(stack, BrowserStack):
        report.sections.append(
            ("browser stack", f"{stack.logs()}\nfake model errors: {stack.models.errors}")
        )
    return report
