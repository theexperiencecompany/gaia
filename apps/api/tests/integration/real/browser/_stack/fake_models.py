"""Every model a browser run calls, served by one local server and scripted per run.

Comms and the executor (streamed, with tools) follow tools/llm-stub's inline
directives and re-voice a result handed to them word for word, unless the
executor's run is scripted (ExecutorCall); a structured one-shot (one tool,
unstreamed: the page-change check among them) gets the emptiest value its schema
accepts. The approval judge and the instant reaction (decisions) and Gemini's
embeddings (which seed the tools store) have their own routes. The executor is
scripted per run, found by a marker its task carries; a Refusal or a Ticket in its
arguments is resolved to the step the gate stopped or the approval granted, as the
results the request carries name them. A script that runs out or a placeholder
nothing names is recorded in errors and answered with a failure, never a made-up
success.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from app.browser_host.sandbox_wire import SUBMIT_CALL
from app.constants import browser as browser_constants
from app.constants.hil import (
    JEV_CONTAINED_QUESTION_KEY,
    JEV_DECISION_QUESTION_KEY,
    JEV_GO_AHEAD_QUESTION_KEY,
    JEV_OBJECTION_QUESTION_KEY,
    JEV_PERMITTED_CHOICE,
)
from app.constants.reactions import (
    REACTION_EMOJI_QUESTION_KEY,
    REACTION_KIND_QUESTION_KEY,
    REACTION_UPSET_QUESTION_KEY,
    ReactionKind,
)
from shared.py.approvals import JevChoice
from tests.helpers import load_llm_stub_module, pick_free_port
from tests.integration.real.browser._stack.local_server import LocalServer, serve_locally

# wire and background import directives by its bare name, so directives is registered first.
_directives = load_llm_stub_module("directives")
_wire = load_llm_stub_module("wire")
_background = load_llm_stub_module("background")

#: How the executor reads a stopped step's refusal id back out of a cell's answer.
_SUBMIT_CALL = re.compile(
    re.escape(SUBMIT_CALL.format(refusal_id="ID", browser=""))[: -len(r"\)")].replace(
        "ID", "([^']+)"
    )
)
#: The tool that marks a request as a browser executor's, and what its results carry.
_BROWSER_OPEN = "browser_open"
_TICKET = re.compile(r"APPROVAL_READY (\S+?):")
#: The tools and triggers stores are built for vectors this long.
_EMBEDDING_DIMS = 768


@dataclass(frozen=True)
class Ticket:
    """The approval id the newest APPROVAL_READY ticket in the executor's messages names; at picks one of several, oldest first."""

    at: int = -1


@dataclass(frozen=True)
class Refusal:
    """The refusal id the newest browser result in the executor's messages names, or the one a subagent reported for browser."""

    browser: str | None = None


@dataclass(frozen=True)
class Reported:
    """A subagent's result: its browser and the call its stopped step waits for, as it read them."""

    browser: str


@dataclass(frozen=True)
class ExecutorCall:
    """One tool call the executor makes on a browser run.

    A Refusal value is resolved to the step the gate stopped last and a Ticket to the
    newest approval ticket's id, so a script approves only what the real gate held.
    """

    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ExecutorScript:
    """The executor's turns for one browser run, in order: a tool call, or a reply that ends a run.

    One turn per assistant message, so a reply that parks the run (waiting on an
    approval) is followed, once a wake starts the next run, by the turn after it.
    """

    turns: list[ExecutorCall | str]


@dataclass(frozen=True)
class ModelError:
    """A request the fake refused, and the run it belongs to when it could tell."""

    marker: str | None
    message: str


@dataclass(frozen=True)
class ModelCall:
    """One request the server answered: which caller it was, and for which run."""

    kind: str
    marker: str | None


def _answered(answers: dict[str, Any]) -> JSONResponse:
    return JSONResponse(
        content={"answers": answers, "usage": {"inputTokens": 0, "outputTokens": 0}}
    )


def _approval_judge_answer(questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Authorize every gated call, with nothing objecting: the user's scripted message names the run it starts."""
    choices = [c.value for c in (JevChoice.AUTHORIZED, JevChoice.FORBIDDEN, JevChoice.UNCLEAR)]
    answers: dict[str, Any] = {
        JEV_DECISION_QUESTION_KEY: {
            **_choice(choices, JevChoice.AUTHORIZED),
            "confidence": 1.0,
        },
        # Asked in the same call; an authorized call runs on its words, not on containment.
        JEV_CONTAINED_QUESTION_KEY: {"type": "noul", "noul": 0.0},
        JEV_OBJECTION_QUESTION_KEY: {
            **_choice([JevChoice.FORBIDDEN, JEV_PERMITTED_CHOICE], JEV_PERMITTED_CHOICE),
            "confidence": 1.0,
        },
    }
    if JEV_GO_AHEAD_QUESTION_KEY in questions:
        answers[JEV_GO_AHEAD_QUESTION_KEY] = {
            **_choice([JevChoice.AUTHORIZED, JevChoice.UNCLEAR], JevChoice.AUTHORIZED),
            "confidence": 1.0,
        }
    return answers


def _harmless_page_step_answer(questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Find every held step harmless: a scripted cell takes its final steps by the words the gate knows."""
    return {
        key: _choice(list(question["criteria"]), browser_constants.PAGE_STEP_HARMLESS)
        if question["type"] == "choice"
        else {"type": "noul", "noul": 0.0}
        for key, question in questions.items()
    }


def _no_reaction_answer(questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Decline the instant reaction: a scripted message needs words."""
    kinds = [kind.value for kind in ReactionKind]
    emoji = list(questions[REACTION_EMOJI_QUESTION_KEY]["criteria"])
    return {
        REACTION_UPSET_QUESTION_KEY: {"type": "noul", "noul": 0.0},
        REACTION_KIND_QUESTION_KEY: _choice(kinds, ReactionKind.NEEDS_WORDS),
        REACTION_EMOJI_QUESTION_KEY: _choice(emoji, emoji[0]),
    }


def _one_hot(ids: list[str], chosen: str) -> dict[str, float]:
    return {option: 1.0 if option == chosen else 0.0 for option in ids}


class FakeModels:
    """The model server one browser stack talks to, scripted run by run from the test."""

    def __init__(self) -> None:
        self.port = pick_free_port()
        self.calls: list[ModelCall] = []
        self._errors: list[ModelError] = []
        #: Where the current scenario's errors start, and the runs it scripted.
        self._scenario_start = 0
        self._scenario_markers: set[str] = set()
        #: Every tool comms or the executor was answered with, in order.
        self.tool_calls: list[str] = []
        self._executor_runs: dict[str, ExecutorScript] = {}
        #: What a button says as the user, and the directives its message is read with.
        self._button_words: dict[str, str] = {}
        #: Each browser tool result the executor was shown, by run marker, in order.
        self.executor_results: dict[str, list[str]] = {}
        self._server: LocalServer | None = None

    @property
    def base_url(self) -> str:
        """The OpenAI-wire base both the dev lane and OPENROUTER_BASE_URL point at."""
        return f"http://127.0.0.1:{self.port}/api/v1"

    @property
    def gemini_base_url(self) -> str:
        """Where GOOGLE_GEMINI_BASE_URL points the Gemini SDK."""
        return f"http://127.0.0.1:{self.port}/"

    def script_executor(self, marker: str, turns: list[ExecutorCall | str]) -> None:
        """Script the executor of the browser run whose task carries marker."""
        self._executor_runs[marker] = ExecutorScript(turns=turns)
        self._scenario_markers.add(marker)

    def script_button(self, words: str, directives: str) -> None:
        """Read the fixed words a button sends as the user as if directives followed them."""
        self._button_words[words] = directives

    def begin_scenario(self) -> None:
        """Start a scenario: errors shows only what goes wrong from here, in its own runs."""
        self._scenario_start = len(self._errors)
        self._scenario_markers = set()
        self._button_words = {}

    @property
    def errors(self) -> list[str]:
        """What went wrong in this scenario; a run an earlier scenario scripted never counts."""
        return [
            error.message
            for error in self._errors[self._scenario_start :]
            if error.marker is None or error.marker in self._scenario_markers
        ]

    def calls_for(self, marker: str, kind: str) -> int:
        return sum(1 for call in self.calls if call.marker == marker and call.kind == kind)

    async def start(self) -> None:
        app = Starlette(
            routes=[
                Route("/api/v1/chat/completions", self._chat, methods=["POST"]),
                Route("/api/alpha/decisions", self._decisions, methods=["POST"]),
                Route("/v1beta/models/{call}", self._gemini_embeddings, methods=["POST"]),
            ]
        )
        self._server = await serve_locally("fake model server", app, self.port)

    async def stop(self) -> None:
        if self._server is not None:
            await self._server.stop()

    # --- routing ------------------------------------------------------------

    async def _chat(self, request: Request) -> Response:
        body = await request.json()
        try:
            return await self._answer_chat(body)
        except (
            Exception
        ) as exc:  # a fault in the fake itself is recorded and answered loud, never hidden
            self._errors.append(
                ModelError(None, f"the fake failed on {json.dumps(body)[:600]}: {exc!r}")
            )
            return JSONResponse(status_code=500, content={"error": {"message": repr(exc)}})

    async def _answer_chat(self, body: dict[str, Any]) -> Response:
        tools = body.get("tools") or []
        if not body.get("stream") and len(tools) == 1:
            return self._structured_one_shot(body, tools[0])
        if body.get("stream") or tools:
            return self._agent_tier(body)
        self._errors.append(
            ModelError(None, f"a model request nothing here answers: {json.dumps(body)[:400]}")
        )
        return JSONResponse(status_code=500, content={"error": {"message": "unscripted request"}})

    # --- structured one-shots ------------------------------------------------

    def _structured_one_shot(self, body: dict[str, Any], tool: dict[str, Any]) -> Response:
        function = tool.get("function") or {}
        parameters = function.get("parameters") or {}
        self.calls.append(ModelCall(f"structured:{function.get('name')}", None))
        response = _directives.ToolCallResponse(
            name=str(function.get("name")),
            args=_background.emptiest(parameters, parameters.get("$defs") or {}),
        )
        return JSONResponse(
            content=_wire.build_chat_completion(
                body.get("model") or "fake",
                response,
                _wire.prompt_tokens(body.get("messages") or []),
            )
        )

    # --- comms and executor ------------------------------------------------

    def _agent_tier(self, body: dict[str, Any]) -> Response:
        for words, directives in self._button_words.items():
            said = json.dumps(words)[1:-1]
            body = json.loads(
                json.dumps(body).replace(said, f"{said} {json.dumps(directives)[1:-1]}")
            )
        parsed = _directives.parse_request(body)
        response = self._executor_step(parsed) or _directives.resolve_response(
            parsed.messages, parsed.available_tools
        )
        self.calls.append(ModelCall("agent_tier", None))
        if isinstance(response, _directives.ToolCallResponse):
            self.tool_calls.append(response.name)
        if parsed.stream:
            return StreamingResponse(
                _wire.sse_lines(parsed.model, response, _wire.prompt_tokens(parsed.messages)),
                media_type="text/event-stream",
            )
        return JSONResponse(
            content=_wire.build_chat_completion(
                parsed.model, response, _wire.prompt_tokens(parsed.messages)
            )
        )

    def _executor_step(self, parsed: Any) -> Any:
        """Answer a browser executor from its script: the turn after the ones it already took."""
        if _BROWSER_OPEN not in parsed.available_tools:
            return None
        messages: list[dict[str, Any]] = parsed.messages
        texts = [_directives.message_text(m) for m in messages]
        script, start = None, 0
        for position, text in enumerate(texts):
            for marker, candidate in self._executor_runs.items():
                if marker in text and messages[position].get("role") == "user":
                    script, start, found = candidate, position, marker
        if script is None:
            return None
        made = sum(1 for m in messages[start:] if m.get("role") == "assistant")
        self.calls.append(ModelCall("executor", found))
        if messages and messages[-1].get("role") == "tool":
            self.executor_results.setdefault(found, []).append(texts[-1])
        if made >= len(script.turns):
            self._errors.append(ModelError(found, f"{found}: the executor ran past its script"))
            return _directives.SayResponse(text="The scripted executor ran out of turns.")
        planned = script.turns[made]
        if isinstance(planned, str):
            return _directives.SayResponse(text=planned)
        args = self._resolve_executor_args(found, planned.args, texts)
        return _directives.ToolCallResponse(name=planned.name, args=args)

    def _resolve_executor_args(self, marker: str, value: Any, texts: list[str]) -> Any:
        if isinstance(value, dict):
            return {k: self._resolve_executor_args(marker, v, texts) for k, v in value.items()}
        match value:
            case Refusal(browser=None) | Reported():
                found = _newest(_SUBMIT_CALL, texts)
            case Refusal(browser=browser):
                found = _newest(re.compile(rf"{re.escape(str(browser))} stopped at (\S+)"), texts)
            case Ticket(at=at):
                tickets = list(dict.fromkeys(_TICKET.findall("\n".join(texts))))
                found = tickets[at] if tickets else None
            case _:
                return value
        if found is None:
            self._errors.append(
                ModelError(marker, f"{marker}: nothing in its messages for {value}")
            )
            return ""
        return f"{value.browser} stopped at {found}" if isinstance(value, Reported) else found

    # --- decisions ------------------------------------------------------------

    async def _decisions(self, request: Request) -> Response:
        body = await request.json()
        questions: dict[str, dict[str, Any]] = body.get("questions") or {}
        if JEV_DECISION_QUESTION_KEY in questions:
            return _answered(_approval_judge_answer(questions))
        if REACTION_KIND_QUESTION_KEY in questions:
            return _answered(_no_reaction_answer(questions))
        # Read off the module: regression-proof runs this file on a base without the name.
        if browser_constants.PAGE_STEP_QUESTION_KEY in questions:
            return _answered(_harmless_page_step_answer(questions))
        self._errors.append(
            ModelError(None, f"a decision nothing here answers: {list(questions)[:10]}")
        )
        return JSONResponse(status_code=500, content={"error": {"message": "unscripted"}})

    # --- Gemini embeddings ------------------------------------------------------

    async def _gemini_embeddings(self, request: Request) -> Response:
        call = request.path_params["call"]
        body = await request.json()
        if call.endswith(":batchEmbedContents"):
            texts = [
                _content_text(item.get("content") or {}) for item in body.get("requests") or []
            ]
            return JSONResponse(content={"embeddings": [{"values": _vector(t)} for t in texts]})
        if call.endswith(":embedContent"):
            return JSONResponse(
                content={"embedding": {"values": _vector(_content_text(body.get("content") or {}))}}
            )
        self._errors.append(ModelError(None, f"a Gemini call nothing here answers: {call}"))
        return JSONResponse(status_code=500, content={"error": {"message": "unscripted"}})


def _content_text(content: dict[str, Any]) -> str:
    return " ".join(str(part.get("text", "")) for part in content.get("parts") or [])


def _vector(text: str) -> list[float]:
    """Return a stable vector for text: the same text always lands in the same place."""
    seed = hashlib.sha256(text.encode()).digest()
    return [((seed[i % len(seed)] + i) % 256) / 255 - 0.5 for i in range(_EMBEDDING_DIMS)]


def _choice(ids: list[str], chosen: str) -> dict[str, Any]:
    return {"type": "choice", "choice": chosen, "probabilities": _one_hot(ids, chosen)}


def _newest(pattern: re.Pattern[str], texts: list[str]) -> str | None:
    """Return the first group of pattern's last match in the newest text that has one."""
    for text in reversed(texts):
        found = pattern.findall(text)
        if found:
            return str(found[-1])
    return None
