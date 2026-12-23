"""The e2e agent's live model (tests/support/model.ts): what it sends, and when it stops."""

from __future__ import annotations

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import threading
from typing import TypedDict

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
CALL_COST_USD = 0.04

# One tool result carrying a screenshot, as the e2e agent sends it, twice in a row.
SCRIPT = """
import { generateText } from "ai";
import { agentModel } from "./tests/support/model";
const call = () => generateText({
  model: agentModel(),
  maxRetries: 0,
  messages: [
    { role: "user", content: "look" },
    { role: "assistant", content: [{ type: "tool-call", toolCallId: "c", toolName: "screenshot", input: {} }] },
    { role: "tool", content: [{ type: "tool-result", toolCallId: "c", toolName: "screenshot", output: {
      type: "content", value: [{ type: "file", data: { type: "data", data: "iVBORw0KGgo=" }, mediaType: "image/png" }] } }] },
  ],
});
call().then(call).then(() => console.log("both sent"), (error) => console.log(String(error)));
"""


class _Message(TypedDict):
    content: list[dict[str, object]]


class _Request(TypedDict):
    messages: list[_Message]


class _Provider(HTTPServer):
    requests: list[_Request]


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["content-length"]))
        provider = self.server
        assert isinstance(provider, _Provider)
        provider.requests.append(json.loads(body))
        answer = json.dumps(
            {
                "id": "1",
                "object": "chat.completion",
                "created": 0,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "ok"},
                    }
                ],
                "usage": {
                    "prompt_tokens": 1,
                    "completion_tokens": 1,
                    "total_tokens": 2,
                    "opencode": {"list_cost": CALL_COST_USD},
                },
            }
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002  # stdlib signature
        """Keep the request log out of the test output."""


@pytest.fixture
def provider() -> Iterator[_Provider]:
    server = _Provider(("127.0.0.1", 0), _Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def _run(provider: _Provider, ledger: Path, **env: str) -> str:
    done = subprocess.run(
        [str(REPO_ROOT / "node_modules/.bin/tsx"), "--eval", SCRIPT],
        cwd=REPO_ROOT,
        env={
            **os.environ,
            "OPENCODE_GO_BASE_URL": f"http://127.0.0.1:{provider.server_port}",
            "OPENCODE_API_KEY": "test",
            "E2E_SPEND_LEDGER": str(ledger),
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return done.stdout


def test_a_screenshot_is_sent_as_an_image_not_as_base64_text(
    provider: _Provider, tmp_path: Path
) -> None:
    """As text one screenshot was 205k tokens instead of 296, resent on every turn."""
    out = _run(provider, tmp_path / "spend.jsonl", E2E_LIVE_MODEL="1", E2E_DAILY_BUDGET_USD="1")

    assert "both sent" in out
    messages = provider.requests[0]["messages"]
    assert [part["type"] for part in messages[-1]["content"]] == ["image_url"]


def test_the_daily_budget_stops_the_next_call_before_it_is_sent(
    provider: _Provider, tmp_path: Path
) -> None:
    ledger = tmp_path / "spend.jsonl"

    out = _run(provider, ledger, E2E_LIVE_MODEL="1", E2E_DAILY_BUDGET_USD="0.03")

    assert "e2e model budget spent: $0.0400 of $0.03" in out
    assert len(provider.requests) == 1
    assert [json.loads(line)["usd"] for line in ledger.read_text().splitlines()] == [CALL_COST_USD]


def test_no_model_is_called_unless_asked(provider: _Provider, tmp_path: Path) -> None:
    out = _run(provider, tmp_path / "spend.jsonl", E2E_LIVE_MODEL="")

    assert "mise e2e:record" in out
    assert provider.requests == []
