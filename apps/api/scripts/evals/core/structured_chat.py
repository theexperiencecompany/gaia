"""One turn of GAIA's default model on OpenRouter, held to a JSON schema, for eval data writers."""

from __future__ import annotations

import os
from typing import Final

import httpx

from app.constants.llm import DEFAULT_MODEL_NAME
from scripts.evals.authored_gates import OPENROUTER_CHAT_URL

REASONING_EFFORT: Final = "medium"


def strict_schema(node: object) -> object:
    """A copy of a JSON schema in the strict form structured output asks for."""
    if isinstance(node, list):
        return [strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    made = {str(key): strict_schema(value) for key, value in node.items()}
    if isinstance(properties := made.get("properties"), dict):
        made |= {"additionalProperties": False, "required": [str(key) for key in properties]}
    return made


async def ask_structured(
    client: httpx.AsyncClient, messages: list[dict[str, str]], name: str, schema: object
) -> str:
    """Return the model's reply, which the schema holds; raises on a reply with no choices."""
    reply = await client.post(
        OPENROUTER_CHAT_URL,
        headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"},
        json={
            "model": DEFAULT_MODEL_NAME,
            "reasoning": {"effort": REASONING_EFFORT},
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": strict_schema(schema)},
            },
        },
    )
    reply.raise_for_status()
    body = reply.json()
    # OpenRouter can answer 200 with an error and no choices; callers retry it like any failure.
    if not body.get("choices"):
        raise ValueError(f"the model returned no choices: {body.get('error')}")
    return str(body["choices"][0]["message"]["content"])
