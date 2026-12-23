"""One loopback server answering every model API GAIA calls, so a test drives the real clients, and the ledger they write to.

It speaks chat completions and OpenAI's Responses (streamed and not), Gemini, embeddings, JEV's
Decisions, image generation and transcription. Every answer reports the same usage, USAGE, in that API's own shape.
"""

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from typing import Any, NamedTuple, Self, override

from app.models.llm_call_models import LLMCallDocument


class WireUsage(NamedTuple):
    """The counts and the price every answer reports."""

    input_tokens: int = 5000
    cached_tokens: int = 1500
    cache_write_tokens: int = 3000
    #: Those of them kept for 12 hours; only OpenAI's own APIs say.
    cache_write_12h_tokens: int = 0
    output_tokens: int = 70
    reasoning_tokens: int = 20
    #: What OpenRouter says it charged; no other API here states a price.
    cost: float = 0.0021
    audio_seconds: int = 12


USAGE = WireUsage()
REPLY_TEXT = "Done."
#: The upstream OpenRouter names on every chat reply.
UPSTREAM = "Fireworks"


def served(model: str) -> str:
    """Return the dated name a provider answers under when asked for model."""
    return f"{model}-2026-12-01"


class LedgerRecorder:
    """Stands in for the llm_calls insert, which every recorded call spawns and nobody awaits."""

    def __init__(self) -> None:
        self._stored: list[LLMCallDocument] = []
        self._written = asyncio.Event()

    async def create(self, doc: LLMCallDocument) -> LLMCallDocument:
        stored = doc.model_copy(update={"id": f"{len(self._stored) + 1:024x}"})
        self._stored.append(stored)
        self._written.set()
        return stored

    async def rows(self) -> list[LLMCallDocument]:
        """Let the spawned inserts finish and return every row written."""
        inserts = [t for t in asyncio.all_tasks() if t.get_name().startswith("llm_calls_ledger")]
        if inserts:
            await asyncio.wait(inserts, timeout=5)
        return self._stored

    async def written(self) -> None:
        """Wait for the first row, for a call whose recorder only the loop still holds."""
        await asyncio.wait_for(self._written.wait(), timeout=5)

    async def row(self) -> LLMCallDocument:
        """Return the only row written."""
        [row] = await self.rows()
        return row


def _chat_usage(usage: WireUsage) -> dict[str, Any]:
    return {
        "prompt_tokens": usage.input_tokens,
        "completion_tokens": usage.output_tokens,
        "total_tokens": usage.input_tokens + usage.output_tokens,
        "prompt_tokens_details": {
            "cached_tokens": usage.cached_tokens,
            "cache_write_tokens": usage.cache_write_tokens,
        },
        "completion_tokens_details": {"reasoning_tokens": usage.reasoning_tokens},
    }


def _responses_usage(usage: WireUsage, *, states_writes: bool) -> dict[str, Any]:
    details: dict[str, Any] = {"cached_tokens": usage.cached_tokens}
    if states_writes:
        details |= {
            "cache_write_tokens": usage.cache_write_tokens,
            "cache_write_tokens_details": {
                "ttl_30m_tokens": usage.cache_write_tokens - usage.cache_write_12h_tokens,
                "ttl_12h_tokens": usage.cache_write_12h_tokens,
            },
        }
    return {
        "input_tokens": usage.input_tokens,
        "input_tokens_details": details,
        "output_tokens": usage.output_tokens,
        "output_tokens_details": {"reasoning_tokens": usage.reasoning_tokens},
        "total_tokens": usage.input_tokens + usage.output_tokens,
    }


def _sse(frames: list[dict[str, Any]], *, named: bool = False) -> bytes:
    lines = [
        (f"event: {frame['type']}\n" if named else "") + f"data: {json.dumps(frame)}\n\n"
        for frame in frames
    ]
    return "".join([*lines, "data: [DONE]\n\n"]).encode()


class ModelWire:
    """The server; requests lists what each call asked, as (path, body)."""

    def __init__(self, usage: WireUsage = USAGE) -> None:
        self.usage = usage
        self.requests: list[tuple[str, dict[str, Any]]] = []
        #: Whether a chat reply states what it cost, as only OpenRouter's do.
        self.states_price = True
        #: Whether OpenAI's Responses usage counts its cache writes; models before GPT-5.6 do not.
        self.states_writes = True
        #: The status every call is refused with; None answers normally.
        self.refuse_with: int | None = None
        #: Holds every answer back until set, so a test can give up on a call in flight.
        self.answering = threading.Event()
        self.answering.set()
        #: The function every chat reply calls in place of text, and its arguments as the model wrote them.
        self.calls_tool: tuple[str, str] | None = None
        wire = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                is_json = "json" in (self.headers.get("content-type") or "")
                body = json.loads(raw) if is_json and raw else {}
                wire.requests.append((self.path, body))
                wire.answering.wait(timeout=30)
                status, content_type, payload = wire._answer(self.path, body)
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    # The caller gave up on the call, which is what some tests are about.
                    self.close_connection = True

            @override
            def log_message(self, format: str, *args: Any) -> None:
                """Keep the test output clean."""

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}/api/v1"

    def __enter__(self) -> Self:
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.answering.set()
        self._server.shutdown()
        self._server.server_close()

    def _answer(self, path: str, body: dict[str, Any]) -> tuple[int, str, bytes]:
        if self.refuse_with is not None:
            refusal = {"error": {"message": "refused", "code": self.refuse_with}}
            return self.refuse_with, "application/json", json.dumps(refusal).encode()
        streams = bool(body.get("stream"))
        if path.endswith("/chat/completions"):
            return self._chat(body, streams=streams)
        if path.endswith("/responses"):
            return self._responses(body, streams=streams)
        if "GenerateContent" in path or "generateContent" in path:
            return self._gemini(streams="stream" in path)
        return 200, "application/json", json.dumps(self._plain(path, body)).encode()

    def _plain(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """Answer the APIs that never stream."""
        if path.endswith("/embeddings"):
            texts = body["input"]
            return {
                "object": "list",
                "model": body["model"],
                "data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(len(texts))],
                "usage": {
                    "prompt_tokens": self.usage.input_tokens,
                    "total_tokens": self.usage.input_tokens,
                },
            }
        if path.endswith("/decisions"):
            return {
                "id": "gen-dec-1",
                "model": served(body["model"]),
                "provider": UPSTREAM,
                "answers": {
                    name: {"type": "noul", "noul": 0.03} for name in body.get("questions", {})
                },
                "usage": {
                    "input_tokens": self.usage.input_tokens,
                    "output_tokens": self.usage.output_tokens,
                    "cost": self.usage.cost,
                    "is_byok": False,
                },
            }
        if path.endswith("/images/generations"):
            return {
                "created": 1,
                "data": [{"b64_json": "aW1n"}],
                "usage": {
                    "input_tokens": self.usage.input_tokens,
                    "output_tokens": self.usage.output_tokens,
                    "total_tokens": self.usage.input_tokens + self.usage.output_tokens,
                    "input_tokens_details": {"image_tokens": 0, "text_tokens": 5000},
                },
            }
        if path.endswith("/audio/transcriptions"):
            return {
                "text": REPLY_TEXT,
                "usage": {"type": "duration", "seconds": self.usage.audio_seconds},
            }
        raise AssertionError(f"no model API answers {path}")

    def _chat(self, body: dict[str, Any], *, streams: bool) -> tuple[int, str, bytes]:
        message: dict[str, Any] = {"role": "assistant", "content": REPLY_TEXT}
        finish = "stop"
        if self.calls_tool is not None:
            name, args = self.calls_tool
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "index": 0,
                        "type": "function",
                        "function": {"name": name, "arguments": args},
                    }
                ],
            }
            finish = "tool_calls"
        usage = _chat_usage(self.usage)
        if self.states_price:
            usage |= {"cost": self.usage.cost, "is_byok": False}
        head = {
            "id": "gen-1",
            "created": 1,
            "model": served(body["model"]),
            "provider": UPSTREAM,
            "system_fingerprint": None,
        }
        if not streams:
            choice = {"index": 0, "message": message, "finish_reason": finish, "logprobs": None}
            answer = {**head, "object": "chat.completion", "choices": [choice], "usage": usage}
            return 200, "application/json", json.dumps(answer).encode()
        chunk = {**head, "object": "chat.completion.chunk"}
        frames = [
            {**chunk, "choices": [{"index": 0, "delta": message, "finish_reason": None}]},
            # OpenRouter reports usage and its price on the frame that ends the reply.
            {
                **chunk,
                "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                "usage": usage,
            },
        ]
        return 200, "text/event-stream", _sse(frames)

    def _gemini(self, *, streams: bool) -> tuple[int, str, bytes]:
        usage = self.usage
        answer = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": REPLY_TEXT}]},
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "modelVersion": "gemini-served",
            "responseId": "gem-1",
            "usageMetadata": {
                "promptTokenCount": usage.input_tokens,
                "cachedContentTokenCount": usage.cached_tokens,
                "candidatesTokenCount": usage.output_tokens - usage.reasoning_tokens,
                "thoughtsTokenCount": usage.reasoning_tokens,
                "totalTokenCount": usage.input_tokens + usage.output_tokens,
            },
        }
        if not streams:
            return 200, "application/json", json.dumps(answer).encode()
        return 200, "text/event-stream", f"data: {json.dumps(answer)}\r\n\r\n".encode()

    def _responses(self, body: dict[str, Any], *, streams: bool) -> tuple[int, str, bytes]:
        text = {"type": "output_text", "text": REPLY_TEXT, "annotations": []}
        item = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [text],
        }
        response = {
            "id": "resp_1",
            "object": "response",
            "created_at": 1,
            "model": served(body["model"]),
            "status": "completed",
            "output": [item],
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
            "usage": _responses_usage(self.usage, states_writes=self.states_writes),
        }
        if not streams:
            return 200, "application/json", json.dumps(response).encode()
        opened = {**response, "status": "in_progress", "output": [], "usage": None}
        place = {"item_id": "msg_1", "output_index": 0, "content_index": 0}
        frames: list[dict[str, Any]] = [
            {"type": "response.created", "response": opened},
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {**item, "status": "in_progress", "content": []},
            },
            {"type": "response.content_part.added", **place, "part": {**text, "text": ""}},
            {"type": "response.output_text.delta", **place, "delta": REPLY_TEXT, "logprobs": []},
            {
                "type": "response.output_text.done",
                **place,
                "text": REPLY_TEXT,
                "logprobs": [],
            },
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": response},
        ]
        numbered = [{**frame, "sequence_number": n} for n, frame in enumerate(frames)]
        return 200, "text/event-stream", _sse(numbered, named=True)
