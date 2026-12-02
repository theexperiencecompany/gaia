"""Unit tests for the audio transcription service.

Covers payload validation + the OpenAI Whisper integration. The OpenAI client
is patched at module scope so we never make a real network call.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from openai.types.audio.transcription import Transcription, UsageDuration
import pytest

from app.constants.llm import AUDIO_TRANSCRIPTION_LABEL, WHISPER_MODEL_NAME
from app.db.repositories.llm_calls import llm_calls_repository
from app.services import audio_transcription_service
from app.services.audio_transcription_service import (
    MAX_AUDIO_BYTES,
    AudioTooLargeError,
    UnsupportedAudioFormatError,
    transcribe_audio,
    validate_audio_payload,
)
from app.services.llm_metering import LLMCallContext, record_audio_call
from app.services.providers.provider_credentials_service import ProviderConfig

USER = "507f1f77bcf86cd799439011"


class TestValidateAudioPayload:
    """Tests for validate_audio_payload MIME normalisation, size and format checks."""

    def test_normalises_mime_type(self):
        result = validate_audio_payload(content_type="audio/ogg", size=1024)
        assert result == "audio/ogg"

    def test_strips_parameters_from_mime_type(self):
        result = validate_audio_payload(
            content_type="audio/ogg; codecs=opus",
            size=1024,
        )
        assert result == "audio/ogg"

    def test_rejects_oversize_payload(self):
        with pytest.raises(AudioTooLargeError):
            validate_audio_payload(content_type="audio/ogg", size=MAX_AUDIO_BYTES + 1)

    def test_rejects_missing_content_type(self):
        with pytest.raises(UnsupportedAudioFormatError):
            validate_audio_payload(content_type=None, size=1024)

    def test_rejects_unknown_content_type(self):
        with pytest.raises(UnsupportedAudioFormatError):
            validate_audio_payload(content_type="text/plain", size=1024)

    @pytest.mark.parametrize(
        "mime",
        [
            "audio/ogg",
            "audio/opus",
            "audio/mpeg",
            "audio/mp3",
            "audio/mp4",
            "audio/m4a",
            "audio/x-m4a",
            "audio/wav",
            "audio/x-wav",
            "audio/webm",
            "audio/aac",
            "audio/flac",
        ],
    )
    def test_accepts_common_audio_formats(self, mime: str):
        assert validate_audio_payload(content_type=mime, size=1024) == mime


class TestTranscribeAudio:
    """Tests for transcribe_audio's Whisper call and transcript handling."""

    @patch("app.services.audio_transcription_service.AsyncOpenAI")
    @patch("app.services.audio_transcription_service.resolve_openai_config")
    async def test_uses_the_stored_credential_key(
        self,
        mock_resolve: MagicMock,
        mock_client_cls: MagicMock,
    ):
        """Pass a Settings-stored key explicitly; the SDK must not need the env var."""
        mock_resolve.return_value = ProviderConfig(
            api_key="sk-stored",
        )
        mock_instance = MagicMock()
        mock_instance.audio.transcriptions.create = AsyncMock(return_value=MagicMock(text="hi"))
        mock_client_cls.return_value = mock_instance

        result = await transcribe_audio(
            audio_bytes=b"bytes", filename="voice.ogg", content_type="audio/ogg", user_id=USER
        )

        assert result == "hi"
        assert mock_client_cls.call_args.kwargs["api_key"] == "sk-stored"
        mock_resolve.assert_awaited_once_with("openai")

    @patch("app.services.audio_transcription_service.AsyncOpenAI")
    @patch("app.services.audio_transcription_service.resolve_openai_config")
    async def test_falls_back_to_env_when_nothing_is_stored(
        self,
        mock_resolve: MagicMock,
        mock_client_cls: MagicMock,
    ):
        # resolve() already applies the service's env fallback internally, so
        # its None result means neither store nor env has a key.
        mock_resolve.return_value = None

        with pytest.raises(RuntimeError) as refused:
            await transcribe_audio(
                audio_bytes=b"bytes", filename="voice.ogg", content_type="audio/ogg", user_id=USER
            )
        mock_client_cls.assert_not_called()
        assert str(refused.value) == (
            "OpenAI is not configured: store an OpenAI credential in Settings "
            "or set OPENAI_API_KEY to transcribe audio."
        )

    @patch("app.services.audio_transcription_service.AsyncOpenAI")
    @patch("app.services.audio_transcription_service.resolve_openai_config")
    async def test_returns_trimmed_transcript(
        self,
        _mock_resolve: MagicMock,
        mock_client_cls: MagicMock,
    ):
        # AsyncOpenAI() returns a client whose .audio.transcriptions.create is async
        transcript = MagicMock(text="  buy milk on the way home  ")
        mock_create = AsyncMock(return_value=transcript)
        mock_instance = MagicMock()
        mock_instance.audio.transcriptions.create = mock_create
        mock_client_cls.return_value = mock_instance

        result = await transcribe_audio(
            audio_bytes=b"fake-opus-bytes",
            filename="voice.ogg",
            content_type="audio/ogg",
            user_id=USER,
        )

        assert result == "buy milk on the way home"
        mock_create.assert_awaited_once()
        await_args = mock_create.await_args
        assert await_args is not None
        kwargs = await_args.kwargs
        assert kwargs["model"] == "whisper-1"
        # OpenAI SDK accepts (filename, file_obj, content_type) tuples
        assert kwargs["file"][0] == "voice.ogg"
        assert kwargs["file"][2] == "audio/ogg"

    @patch("app.services.audio_transcription_service.AsyncOpenAI")
    @patch(
        "app.services.audio_transcription_service.resolve_openai_config",
        new=AsyncMock(return_value=ProviderConfig(api_key="sk-stored")),
    )
    async def test_returns_empty_string_for_empty_response(self, mock_client_cls: MagicMock):
        mock_instance = MagicMock()
        mock_instance.audio.transcriptions.create = AsyncMock(return_value=MagicMock(text=None))
        mock_client_cls.return_value = mock_instance

        result = await transcribe_audio(
            audio_bytes=b"bytes", filename="voice.ogg", content_type="audio/ogg", user_id=USER
        )
        assert result == ""


async def _drain() -> None:
    """Let the spawned fire-and-forget ledger insert run to completion."""
    for _ in range(3):
        await asyncio.sleep(0)


class TestTranscriptionIsMetered:
    """A voice note is billed by its seconds; the clip's cost lands on the user who sent it."""

    async def _transcribe(self, usage: UsageDuration | None) -> tuple[AsyncMock, AsyncMock]:
        instance = MagicMock()
        instance.audio.transcriptions.create = AsyncMock(
            return_value=Transcription(text="hi", usage=usage)
        )
        with (
            patch.object(audio_transcription_service, "AsyncOpenAI", return_value=instance),
            patch.object(
                audio_transcription_service,
                "resolve_openai_config",
                AsyncMock(return_value=ProviderConfig(api_key="sk-stored")),
            ),
            patch(
                "app.services.llm_metering.record_model_call_usage", new_callable=AsyncMock
            ) as booked,
            patch.object(llm_calls_repository, "create", new_callable=AsyncMock) as create,
        ):
            await transcribe_audio(
                audio_bytes=b"bytes", filename="voice.ogg", content_type="audio/ogg", user_id=USER
            )
            await _drain()
        return booked, create

    @pytest.mark.regression
    async def test_the_clip_is_metered_to_the_user_by_its_billed_seconds(self) -> None:
        """Regression: whisper-1 calls were never metered, so voice-note spend reached no ledger."""
        booked, create = await self._transcribe(UsageDuration(seconds=4.0, type="duration"))

        user_id, increment, _root = booked.await_args.args
        assert user_id == USER
        assert increment.cost == pytest.approx(0.0004)  # 4 s at $0.006 a minute
        assert booked.await_args.kwargs["charge_to_budget"] is False
        doc = create.await_args.args[0]
        assert (doc.model_requested, doc.audio_seconds, doc.cost_source) == (
            "whisper-1",
            4.0,
            "table",
        )
        assert doc.background is True
        assert (doc.input_tokens, doc.output_tokens, doc.cached_tokens, doc.reasoning_tokens) == (
            0,
            0,
            0,
            0,
        )

    async def test_a_one_second_clip_is_billed(self) -> None:
        booked, _create = await self._transcribe(UsageDuration(seconds=1.0, type="duration"))

        assert booked.await_args.args[1].cost == pytest.approx(0.0001)

    async def test_a_reply_with_no_billed_seconds_is_a_no_usage_error_row(self) -> None:
        booked, create = await self._transcribe(None)

        booked.assert_not_awaited()
        doc = create.await_args.args[0]
        assert (doc.status, doc.error_family, doc.cost_usd) == ("error", "no_usage", 0.0)
        assert doc.user_id == USER

    async def test_an_unbilled_clip_books_no_cost(self) -> None:
        with patch.object(llm_calls_repository, "create", new_callable=AsyncMock):
            cost = await record_audio_call(
                user_id=USER,
                model_name=WHISPER_MODEL_NAME,
                seconds=0.0,
                context=LLMCallContext(
                    agent_name=AUDIO_TRANSCRIPTION_LABEL, background=True, charge_to_budget=False
                ),
            )
            await _drain()

        assert cost == 0.0
