"""The fake models a browser stack's runs talk to: scripted waits, and errors kept per scenario.

Regression for #1610's CI run: one scenario's "step 1 waited past its patience"
stayed in the module's error list, and every later scenario's errors == [] failed on it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio

from app.config.settings import settings
from app.constants.browser import BrowserTool
from app.constants.chat import ConversationSource
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.hil import HIL_JEV_ACCEPT_LINE
from app.constants.providers import CredentialProviderName
from app.constants.reactions import ReactionReason
from app.services.conversation.ack import decide_reaction
from app.services.hil import jev_client
from app.services.hil.intent import AutoContext, JudgedCall
from app.services.hil.jev_judge import ask_jev, map_jev_choice
from app.services.providers.provider_credentials_service import ProviderConfig, env_config
from tests.integration.real.browser._stack.fake_models import FakeModels

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def models() -> AsyncIterator[FakeModels]:
    fake = FakeModels()
    await fake.start()
    try:
        yield fake
    finally:
        await fake.stop()


async def _ask_executor(models: FakeModels, marker: str) -> None:
    """Ask for the next turn of the browser executor whose task names marker."""
    tool: dict[str, Any] = {
        "type": "function",
        "function": {"name": EXECUTE_TOOL_NAME, "parameters": {"type": "object"}},
    }
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{models.base_url}/chat/completions",
            json={
                "model": "fake",
                "messages": [{"role": "user", "content": f"Open it {marker}"}],
                "tools": [tool, {**tool, "function": {**tool["function"], "name": "other"}}],
            },
        )


async def _unscripted_request(models: FakeModels) -> None:
    async with httpx.AsyncClient() as client:
        await client.post(f"{models.base_url}/chat/completions", json={"messages": []})


async def test_an_earlier_scenarios_error_is_not_the_next_scenarios(models: FakeModels) -> None:
    models.begin_scenario()
    models.script_executor("run-earlier", [])
    await _ask_executor(models, "run-earlier")
    await _unscripted_request(models)
    assert len(models.errors) == 2

    models.begin_scenario()

    assert models.errors == []


async def test_an_earlier_scenarios_run_failing_late_is_not_the_next_scenarios(
    models: FakeModels,
) -> None:
    models.begin_scenario()
    models.script_executor("run-lingering", [])
    models.begin_scenario()
    models.script_executor("run-current", [])

    await _ask_executor(models, "run-lingering")
    assert models.errors == []
    await _ask_executor(models, "run-current")
    assert models.errors == ["run-current: the executor ran past its script"]


async def test_auto_mode_and_the_instant_reaction_are_answered_by_the_stack(
    models: FakeModels, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: the approval judge reached openrouter.ai, failed, and every browser run waited on an approval."""

    async def from_env(provider: CredentialProviderName) -> ProviderConfig | None:
        return env_config(provider)

    # The stack's API and worker carry exactly this environment; the saved-credential store is off here.
    monkeypatch.setattr(settings, "OPENROUTER_BASE_URL", models.base_url)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(jev_client, "resolve", from_env)
    models.begin_scenario()

    verdict, *_ = await ask_jev(
        user_messages=["Use the browser for this."],
        call=JudgedCall(tool_name=BrowserTool.SUBMIT, description="", args={}, summary=""),
        prior_calls=[],
        auto=AutoContext(user_id="u"),
    )
    reaction = await decide_reaction("Use the browser for this.", "", ConversationSource.TELEGRAM)

    assert (
        map_jev_choice(verdict.choice, verdict.confidence, accept_line=HIL_JEV_ACCEPT_LINE)
        == "accept"
    )
    assert verdict.contained == 0.0
    assert verdict.objection == 1.0
    assert verdict.go_ahead is None
    assert reaction.reason is ReactionReason.NEEDS_WORDS
    assert models.errors == []
