"""What the direct OpenAI client puts on the wire for comms and for a reasoning lane."""

from langchain_core.messages import HumanMessage
from pydantic import SecretStr

from app.agents.llm.openai_direct import ChatOpenAIDirect


def _client(reasoning: dict[str, str] | None) -> ChatOpenAIDirect:
    return ChatOpenAIDirect(
        model="gpt-6-luna",
        reasoning_effort="none",
        reasoning=reasoning,
        temperature=0.1,
        max_completion_tokens=16_000,
        api_key=SecretStr("sk-test"),
    )


def _payload(client: ChatOpenAIDirect) -> dict[str, object]:
    return dict(client._get_request_payload([HumanMessage("hi")]))


def test_without_reasoning_the_request_stays_on_chat_completions() -> None:
    payload = _payload(_client(None))

    assert "messages" in payload
    assert (payload["reasoning_effort"], payload["temperature"]) == ("none", 0.1)
    assert payload["max_completion_tokens"] == 16_000


def test_a_reasoning_request_goes_to_responses_without_the_chat_settings() -> None:
    payload = _payload(_client({"effort": "medium"}))

    assert "input" in payload
    assert payload["reasoning"] == {"effort": "medium"}
    assert payload["max_output_tokens"] == 64_000
    assert "temperature" not in payload
    assert "reasoning_effort" not in payload


def test_stop_words_and_call_arguments_reach_the_request() -> None:
    payload = _client(None)._get_request_payload(
        [HumanMessage("hi")], stop=["END"], prompt_cache_key="thread-1"
    )

    assert payload["stop"] == ["END"]
    assert payload["prompt_cache_key"] == "thread-1"


def test_a_reasoning_client_with_no_chat_settings_still_builds_its_request() -> None:
    client = ChatOpenAIDirect(
        model="gpt-6-luna", reasoning={"effort": "medium"}, api_key=SecretStr("sk-test")
    )

    payload = _payload(client)

    assert payload["reasoning"] == {"effort": "medium"}
    assert payload["max_output_tokens"] == 64_000
