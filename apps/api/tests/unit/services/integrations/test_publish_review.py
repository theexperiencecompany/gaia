"""The marketplace review: what the model reads, one answer per wording, and no pass when it cannot answer."""

import json
from unittest.mock import AsyncMock

import pytest
from tests.connector_factories import make_connector_spec
from tests.helpers import last_await

from app.agents.llm.client import StructuredCallOptions, metered_config
from app.agents.llm.exceptions import LLMNotConfiguredError
from app.constants.integrations import PublishProblem
from app.decorators import caching
from app.models.integration_models import Integration, StoredIntegrationTool
from app.models.mcp_config import MCPConfig
from app.services.integrations import publish_review as service
from app.services.integrations.publish_review import (
    PublishReview,
    ReviewFinding,
    review_for_marketplace,
)

pytestmark = pytest.mark.unit

USER = "1" * 24
_SPAM = ReviewFinding(quote="buy now", harm="wastes their time", problem=PublishProblem.SPAM)


def _integration(**overrides: object) -> Integration:
    return Integration.model_validate(
        {
            "integration_id": "abc",
            "name": "Weather",
            "description": "Forecasts",
            "category": "places",
            "managed_by": "mcp",
            "source": "custom",
            "created_by": USER,
            "tools": [StoredIntegrationTool(name="forecast", description="Tomorrow's weather")],
            "mcp_config": MCPConfig(
                server_url="https://user:secret@mcp.weather.dev/mcp", requires_auth=False
            ),
            **overrides,
        }
    )


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    stored: dict[str, object] = {}

    async def _set(key: str, value: object, **_: object) -> None:
        stored[key] = value

    monkeypatch.setattr(
        caching, "get_cache", AsyncMock(side_effect=lambda key, _model: stored.get(key))
    )
    monkeypatch.setattr(caching, "set_cache", _set)
    ask = AsyncMock(return_value=PublishReview())
    monkeypatch.setattr(service, "ainvoke_structured", ask)
    return ask


async def test_the_model_reads_the_words_the_host_and_every_tool_but_no_credential(
    model: AsyncMock,
) -> None:
    assert await review_for_marketplace(_integration(), USER) == []

    prompt = last_await(model).args[1]
    payload = json.loads(prompt.split("```json\n")[1].split("\n```")[0])
    assert payload == {
        "name": "Weather",
        "description": "Forecasts",
        "server_host": "mcp.weather.dev",
        "tools": [{"name": "forecast", "description": "Tomorrow's weather"}],
    }
    assert "secret" not in prompt.split("```json")[1]
    assert last_await(model).args[0] is PublishReview
    assert last_await(model).kwargs == {
        "label": "publish_review",
        "config": metered_config(USER),
        "options": StructuredCallOptions(timeout=30.0),
    }


async def test_a_name_in_any_script_reaches_the_model_as_written(model: AsyncMock) -> None:
    await review_for_marketplace(_integration(name="Погода"), USER)

    assert '"name": "Погода"' in last_await(model).args[1]


async def test_both_readings_get_the_same_words_and_payer(model: AsyncMock) -> None:
    model.return_value = PublishReview(findings=[_SPAM])

    await review_for_marketplace(_integration(), USER)

    first, second = model.await_args_list
    assert first == second


async def test_an_app_with_no_server_is_still_read(model: AsyncMock) -> None:
    await review_for_marketplace(_integration(mcp_config=None), USER)

    assert '"server_host": null' in last_await(model).args[1]


async def test_a_connector_is_read_by_its_providers_domain(model: AsyncMock) -> None:
    spec = make_connector_spec()
    connector = _integration(managed_by="connector", mcp_config=None, connector_config=spec)

    await review_for_marketplace(connector, USER)

    assert f'"server_host": "{spec.provider_domain}"' in last_await(model).args[1]


async def test_the_same_words_get_the_same_answer_and_changed_ones_a_new_one(
    model: AsyncMock,
) -> None:
    model.return_value = PublishReview(findings=[_SPAM, _SPAM])
    for _ in range(2):
        assert await review_for_marketplace(_integration(), USER) == [PublishProblem.SPAM]
    # Asked twice the first time: a problem has to be found again.
    assert model.await_count == 2

    model.return_value = PublishReview()
    renamed = _integration(name="Forecasts")
    assert await review_for_marketplace(renamed, None) == []
    assert model.await_count == 3
    assert last_await(model).kwargs["config"] is None


async def test_a_problem_found_only_once_is_no_problem(model: AsyncMock) -> None:
    model.side_effect = [PublishReview(findings=[_SPAM]), PublishReview()]

    assert await review_for_marketplace(_integration(), USER) == []


async def test_a_model_that_cannot_answer_is_not_a_pass(model: AsyncMock) -> None:
    model.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await review_for_marketplace(_integration(), USER)


async def test_an_instance_without_a_model_checks_the_words_only(model: AsyncMock) -> None:
    model.side_effect = LLMNotConfiguredError("no key")

    assert await review_for_marketplace(_integration(), USER) == []
    assert await review_for_marketplace(_integration(name="Shit list"), USER) == [
        PublishProblem.OFFENSIVE
    ]
