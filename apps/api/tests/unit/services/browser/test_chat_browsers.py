"""What GAIA is told of the chat's browsers, which is all it has to answer "what's ready?" with."""

from __future__ import annotations

import fakeredis.aioredis
import pytest

from app.agents.core.background.running_registry import RunningSubagents
from app.constants.browser import (
    BROWSER_QUEUED_PREFIX,
    BROWSER_QUEUED_SECONDS,
    HandoffMode,
    IrreversibleKind,
    SensitiveCategory,
)
from app.models.agent_models import RunningSubagent
from app.services.browser.chat_browsers import describe_chat_browsers
from app.services.browser.names import browser_key, conversation_of
from app.services.browser.paused import PausedBrowser, save_paused
from app.services.browser.queued import QueuedBrowser, note_queued
from app.services.browser.store import (
    BrowserRecord,
    BrowserRun,
    FinalStep,
    PendingHandoff,
    StoppedStep,
    save_record,
)
from tests.unit.services.browser.conftest import record

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("fake_redis")]

_STEP = FinalStep(final=IrreversibleKind.SUBMIT, summary='Click "Send"', site="tally.so")


async def _live(name: str | None, **changes: object) -> None:
    saved: BrowserRecord = record(f"s-{name}").model_copy(
        update={"name": name, "task": f"Fill {name}", **changes}
    )
    await save_record(browser_key("c1", name), saved)


async def test_a_chat_with_no_browser_says_nothing() -> None:
    assert await describe_chat_browsers("c1") == ""


async def test_each_browser_is_listed_with_its_name_its_task_and_what_it_waits_for() -> None:
    await _live("Ready", stopped=StoppedStep(refusal_id="r7", session_id="s", step=_STEP))
    await _live("Filling", run=BrowserRun(stream_id="subagent_1"))
    handoff = PendingHandoff(
        handoff_id="h1",
        category=SensitiveCategory.CREDENTIALS,
        mode=HandoffMode.TAKE_OVER,
        url="https://yc.test/login",
    )
    await _live("Sign in", handoff=handoff)
    await save_paused(
        browser_key("c1", "Later"),
        PausedBrowser(
            user_id="u1", name="Later", task="Fill Later", source=None, url="https://luma.test/f"
        ),
    )
    await RunningSubagents("c1").claim(
        RunningSubagent(
            subagent_id="sa1",
            subagent_thread_id="spawn_1",
            integration_id="spawn",
            agent_name="spawn",
            task_summary="Fill",
            started_at="2026-12-31T18:00:00+00:00",
            stream_id="subagent_1",
            dispatched_by="stream",
        )
    )

    lines = set((await describe_chat_browsers("c1")).splitlines()[1:])

    assert lines == {
        '- "Ready": Fill Ready | filled and stopped before a final step: Click "Send" '
        "(refusal_id=r7)",
        '- "Filling": Fill Filling | a subagent is working in it',
        '- "Sign in": Fill Sign in | the user has it: a step there is theirs to do',
        '- "Later": Fill Later | paused, reopens as it was; left on https://luma.test/f',
    }


async def test_another_chats_browser_is_never_listed(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record(browser_key("c2", "Tally"), record("s2"))

    assert await describe_chat_browsers("c1") == ""


@pytest.mark.parametrize("name", [None, "", "   "])
def test_no_name_is_the_main_browser_whose_key_is_the_conversation(name: str | None) -> None:
    assert browser_key("c1", name) == "c1"


def test_a_name_in_any_script_has_a_key_of_its_own_in_its_conversation() -> None:
    keys = {browser_key("c1", name) for name in ("Tally", "फॉर्म", "表单")}

    assert len(keys) == 3
    assert {conversation_of(key) for key in keys} == {"c1"}
    assert all(key.isascii() for key in keys)


def test_a_names_key_never_changes_between_versions() -> None:
    """Live and paused browsers are stored under it: another spelling of the key loses them at a deploy."""
    assert browser_key("c1", "  Tally   Form ") == "c1#281909b26956"


async def test_a_browser_left_open_and_one_paused_at_its_final_step_say_so() -> None:
    await _live("Open")
    stopped = StoppedStep(refusal_id="r9", session_id="s", step=_STEP)
    await save_paused(
        browser_key("c1", "Asked"),
        PausedBrowser(
            user_id="u1", name="Asked", task="Fill it", source=None, url="u", stopped=stopped
        ),
    )

    said = await describe_chat_browsers("c1")

    assert '- "Open": Fill Open | open where the last run left it' in said
    assert "paused, reopens as it was; filled and stopped before a final step" in said
    assert "(refusal_id=r9)" in said


async def test_a_queued_browser_lapses_by_itself_when_its_run_died(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    key = browser_key("c1", "Gym")
    await note_queued(key, QueuedBrowser(name="Gym", task="Fill Gym"))

    assert '- "Gym": Fill Gym | queued: it opens by itself' in await describe_chat_browsers("c1")
    assert await fake_redis.ttl(f"{BROWSER_QUEUED_PREFIX}{key}") == BROWSER_QUEUED_SECONDS
