"""Image generation: GAIA's hosted generator in production, the operator's OpenAI key elsewhere."""

import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from openai.types import Image, ImagesResponse
from openai.types.images_response import Usage, UsageInputTokensDetails
import pytest

from app.agents.llm import hosted_image
from app.config.settings import settings
from app.db.repositories.llm_calls import llm_calls_repository
from app.services.image_utils import (
    IMAGE_GENERATION_NOT_CONFIGURED_MESSAGE,
    ImageGenerationNotConfiguredError,
    generate_image,
)
from app.services.providers.provider_credentials_service import ProviderConfig
from tests.helpers import last_await

_MOD = "app.services.image_utils"
_SDK = "app.agents.llm.openai_sdk"
USER = "507f1f77bcf86cd799439011"


def _openai(api_key: str | None) -> ProviderConfig:
    return ProviderConfig(api_key=api_key, base_url=None, model=None, preset=None)


class TestProduction:
    async def test_posts_to_the_hosted_generator(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "ENV", "production")
        request = httpx.Request("POST", "https://generateimage.aryanranderiya1478.workers.dev/")
        post = AsyncMock(return_value=httpx.Response(200, content=b"png", request=request))

        with (
            patch.object(hosted_image.http_async_client, "post", post),
            patch(f"{_SDK}.AsyncOpenAI") as openai_client,
            patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
        ):
            assert await generate_image("a cat", user_id=USER) == b"png"
            for _ in range(3):
                await asyncio.sleep(0)

        post.assert_awaited_once_with(
            "https://generateimage.aryanranderiya1478.workers.dev/",
            json={"imageprompt": "a cat"},
        )
        openai_client.assert_not_called()
        # The Worker says neither what it used nor what it costs, and the row says so.
        doc = last_await(create).args[0]
        assert (doc.model_requested, doc.status, doc.cost_source) == (
            "hosted-image-worker",
            "ok",
            "unpriced",
        )
        assert (doc.user_id, doc.step) == (USER, "image")

    async def test_a_generator_failure_raises_instead_of_returning_an_error_dict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "production")
        request = httpx.Request("POST", "https://generateimage.aryanranderiya1478.workers.dev/")
        post = AsyncMock(return_value=httpx.Response(502, request=request))

        with (
            patch.object(hosted_image.http_async_client, "post", post),
            pytest.raises(httpx.HTTPStatusError),
        ):
            await generate_image("a cat", user_id=USER)


class TestSelfHost:
    @pytest.fixture(autouse=True)
    def _selfhost(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")

    async def test_never_calls_the_hosted_generator(self) -> None:
        post = AsyncMock()
        with (
            patch.object(hosted_image.http_async_client, "post", post),
            patch(f"{_MOD}.resolve", AsyncMock(return_value=None)),
            pytest.raises(ImageGenerationNotConfiguredError) as raised,
        ):
            await generate_image("a cat", user_id=USER)

        assert str(raised.value) == IMAGE_GENERATION_NOT_CONFIGURED_MESSAGE
        post.assert_not_called()

    @pytest.mark.regression
    async def test_an_openai_key_generates_with_gpt_image_2_metered_to_the_user(self) -> None:
        """Regression: it called gpt-image-1, shut down 2026-10-23, and no image was ever metered."""
        reply = ImagesResponse(
            created=0,
            data=[Image(b64_json=base64.b64encode(b"png").decode())],
            usage=Usage(
                input_tokens=12,
                input_tokens_details=UsageInputTokensDetails(image_tokens=0, text_tokens=12),
                output_tokens=196,
                total_tokens=208,
            ),
        )
        images = SimpleNamespace(generate=AsyncMock(return_value=reply))
        client = MagicMock(return_value=SimpleNamespace(images=images))

        resolver = AsyncMock(return_value=_openai("sk-store"))
        with (
            patch(f"{_MOD}.resolve", resolver),
            patch(f"{_SDK}.AsyncOpenAI", client),
            patch(
                "app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock
            ) as booked,
            patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
        ):
            assert await generate_image("a cat", user_id=USER) == b"png"
            for _ in range(3):
                await asyncio.sleep(0)

        resolver.assert_awaited_once_with("openai")
        client.assert_called_once_with(api_key="sk-store")
        images.generate.assert_awaited_once_with(
            model="gpt-image-2", prompt="a cat", size="1024x1024"
        )
        booked.assert_not_awaited()
        doc = last_await(create).args[0]
        assert doc.user_id == USER
        # 12 text tokens at $5/1M plus 196 image tokens at $30/1M
        assert doc.cost_usd == pytest.approx(0.00594)
        assert (doc.model_requested, doc.input_tokens, doc.output_tokens) == (
            "gpt-image-2",
            12,
            196,
        )
        assert (doc.agent_name, doc.background) == ("image_generation", True)
        assert (doc.cached_tokens, doc.reasoning_tokens) == (0, 0)

    async def test_an_image_reply_with_no_usage_is_a_no_usage_error_row(self) -> None:
        reply = ImagesResponse(created=0, data=[Image(b64_json=base64.b64encode(b"png").decode())])
        images = SimpleNamespace(generate=AsyncMock(return_value=reply))

        with (
            patch(f"{_MOD}.resolve", AsyncMock(return_value=_openai("sk-store"))),
            patch(f"{_SDK}.AsyncOpenAI", MagicMock(return_value=SimpleNamespace(images=images))),
            patch(
                "app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock
            ) as booked,
            patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
        ):
            assert await generate_image("a cat", user_id=USER) == b"png"
            for _ in range(3):
                await asyncio.sleep(0)

        booked.assert_not_awaited()
        doc = last_await(create).args[0]
        assert (doc.status, doc.error_family, doc.user_id) == ("error", "no_usage", USER)

    async def test_an_empty_openai_reply_raises(self) -> None:
        images = SimpleNamespace(
            generate=AsyncMock(return_value=ImagesResponse(created=0, data=[]))
        )

        with (
            patch(f"{_MOD}.resolve", AsyncMock(return_value=_openai("sk-store"))),
            patch(f"{_SDK}.AsyncOpenAI", MagicMock(return_value=SimpleNamespace(images=images))),
            pytest.raises(ValueError, match="^OpenAI image generation returned no image data$"),
        ):
            await generate_image("a cat", user_id=USER)
