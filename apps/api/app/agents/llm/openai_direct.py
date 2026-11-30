"""The client for OpenAI's own API, which speaks two wires."""

from langchain_core.language_models import LanguageModelInput
from langchain_openai import ChatOpenAI
from pydantic import JsonValue

from app.constants.llm import OPENAI_AGENT_MAX_OUTPUT_TOKENS


class ChatOpenAIDirect(ChatOpenAI):
    """Chat completions by default; the Responses API once a lane sets reasoning.

    Chat completions reject function tools at any effort but "none", so a lane
    that thinks has to run on Responses.
    """

    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> dict[str, JsonValue]:
        payload: dict[str, JsonValue] = super()._get_request_payload(input_, stop=stop, **kwargs)
        if self.reasoning is not None:
            # The client's chat completions settings: Responses rejects both of these.
            payload.pop("reasoning_effort", None)
            payload.pop("temperature", None)
            payload["max_output_tokens"] = OPENAI_AGENT_MAX_OUTPUT_TOKENS
        return payload
