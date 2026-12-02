"""Every model a browser run calls, served by one local server and scripted per run.

Comms and the executor (streamed, with tools) follow tools/llm-stub's inline
directives and re-voice a result handed to them word for word; a structured
one-shot (one tool, unstreamed) gets the emptiest value its schema accepts. The
Browser-Use agent (memory and action, plus its evaluation, next goal and thinking
outside flash mode) and Jev's text model ({text}) are told apart by their json_schema; Jev's decisions and Gemini's embeddings (which seed the
tools store) have their own routes. The agent and Jev are scripted per run, found
by a marker the task carries; targets are named by visible text and resolved to
the index the request itself offers, so a script acts only on what the real page
shows. A script that runs out, a target the page lacks, or a required string never
seen is recorded in errors and answered with a failure, never a made-up success.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from app.constants.hil import (
    JEV_CONTAINED_QUESTION_KEY,
    JEV_DECISION_QUESTION_KEY,
    JEV_GO_AHEAD_QUESTION_KEY,
    JEV_OBJECTION_QUESTION_KEY,
    JevChoice,
)
from app.constants.reactions import (
    REACTION_EMOJI_QUESTION_KEY,
    REACTION_KIND_QUESTION_KEY,
    REACTION_UPSET_QUESTION_KEY,
    ReactionKind,
)
from tests.helpers import load_llm_stub_module, pick_free_port
from tests.integration.real.browser._stack.local_server import LocalServer, serve_locally

# wire and background import directives by its bare name, so directives is registered first.
_directives = load_llm_stub_module("directives")
_wire = load_llm_stub_module("wire")
_background = load_llm_stub_module("background")

#: The Browser-Use structured-output name both of its callers use.
_AGENT_OUTPUT = "agent_output"
_EXTRACT_SYSTEM = "You are an expert at extracting data from the markdown of a webpage."
_COMPACTION_SYSTEM = "You are summarizing an agent run for prompt compaction."
_KEY_TERMS_PROMPT = "Extract 3-5 key search terms from this goal"
_INTERACTIVE_LINE = re.compile(
    r"^(?P<indent>\t*)\*?(?:\|[^\[\n]*)?\[(?P<index>\d+)\]<(?P<tag>[\w-]+)(?P<attrs>[^>]*)/?>"
)
_ATTRIBUTE = re.compile(r"(?P<key>[\w-]+)=(?P<value>'[^']*'|\S+)")
_TEXT_ATTRIBUTES = ("value", "aria-label", "placeholder", "title", "alt", "name")
_FIELD_TAGS = frozenset({"input", "select", "textarea"})
_TOGGLE = re.compile(r"\btype=(?:checkbox|radio)\b")
_BROWSER_STATE = re.compile(r"<browser_state>(.*?)</browser_state>", re.DOTALL)
_WEBPAGE_CONTENT = re.compile(r"<webpage_content>(.*?)</webpage_content>", re.DOTALL)
_CURRENT_TAB = re.compile(r"^Current tab: (\w+)", re.MULTILINE)
_TAB = re.compile(r"^Tab (\w+): (\S+)", re.MULTILINE)
#: The tool that marks a request as a native-browser executor's, and what its results carry.
_NATIVE_OPEN = "browser_open"
_SNAPSHOT = "<page>"
_TICKET = re.compile(r"APPROVAL_READY (\S+?):")
#: Written in a done text, replaced by the address of the page the agent is on.
PAGE_URL = "{page_url}"
#: The tools and triggers stores are built for vectors this long.
_EMBEDDING_DIMS = 768
#: The agent's answer while what a step waits on is not there yet; Browser-Use sleeps seconds - 1.
WAIT_A_SECOND: dict[str, dict[str, int]] = {"wait": {"seconds": 2}}


@dataclass(frozen=True)
class Text:
    """An element named by its visible text, resolved to the index the request offers."""

    text: str


@dataclass(frozen=True)
class AgentStep:
    """One agent step: its actions, taken once what it waits on is there.

    An action is {name: params}; any param that is a Text is resolved to an element
    index, and PAGE_URL in a string param becomes the current tab's address. Until
    wait_for is on the page, heard is anywhere in what the agent is shown (a
    follow-up the user sent mid-run), and gate (if any) is set, the agent waits a
    second instead, at most patience times. A done action is sent only when every
    require string was seen in the page state or the run's history.
    """

    actions: list[dict[str, Any]]
    wait_for: str | None = None
    heard: str | None = None
    gate: asyncio.Event | None = None
    patience: int = 20
    require: tuple[str, ...] = ()


@dataclass(frozen=True)
class JevMove:
    """One Jev decision: an operation, its target's visible text, and what to type or pick.

    value is a literal the goal spells out or a <secret>name</secret> placeholder;
    generated is the text the text model writes when the value is GENERATE.
    """

    operation: str
    target: str | None = None
    value: str | None = None
    generated: str | None = None
    option: str | None = None


@dataclass(frozen=True)
class Ticket:
    """The approval id the newest APPROVAL_READY ticket in the executor's messages names."""


@dataclass(frozen=True)
class ExecutorCall:
    """One tool call the executor makes on a native-browser run.

    Any value that is a Text is resolved to the element number the newest page
    snapshot in the request gives it, and a Ticket to the newest approval ticket's id,
    so a script acts only on what the real page and the real approval offer.
    """

    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ExecutorScript:
    """The executor's turns for one native-browser run, in order: a tool call, or a reply that ends a run.

    One turn per assistant message, so a reply that parks the run (waiting on an
    approval) is followed, once a wake starts the next run, by the turn after it.
    """

    turns: list[ExecutorCall | str]


@dataclass(frozen=True)
class ModelError:
    """A request the fake refused, and the run it belongs to when it could tell."""

    marker: str | None
    message: str


@dataclass
class RunScript:
    """The agent's and Jev's scripts for one run, and how far each has got."""

    marker: str
    agent: list[AgentStep]
    jev: list[JevMove]
    agent_cursor: int = 0
    jev_cursor: int = 0
    waited: int = 0
    last_move: JevMove | None = None
    #: Agent answers by the request that asked: a retried or hedged duplicate gets the same answer.
    answered: dict[str, dict[str, Any]] = field(default_factory=dict)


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
            **_choice([JevChoice.FORBIDDEN, JevChoice.PERMITTED], JevChoice.PERMITTED),
            "confidence": 1.0,
        },
    }
    if JEV_GO_AHEAD_QUESTION_KEY in questions:
        answers[JEV_GO_AHEAD_QUESTION_KEY] = {
            **_choice([JevChoice.AUTHORIZED, JevChoice.UNCLEAR], JevChoice.AUTHORIZED),
            "confidence": 1.0,
        }
    return answers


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


def _attr_text(attrs: str) -> list[str]:
    found: list[str] = []
    for match in _ATTRIBUTE.finditer(attrs):
        if match.group("key") in _TEXT_ATTRIBUTES:
            found.append(match.group("value").strip("'"))
    return found


def element_index(browser_state: str, text: str) -> int | None:
    """Return the index of the interactive element whose visible text or label is text.

    An exact match wins over a containing one; the first of each in page order.
    """
    lines = browser_state.splitlines()
    exact: int | None = None
    contains: int | None = None
    wanted = text.casefold().strip()
    caption = ""
    for i, line in enumerate(lines):
        match = _INTERACTIVE_LINE.match(line)
        if match is None:
            # Browser-Use prints a field's <label for> as the text line before it.
            caption = line.strip()
            continue
        depth = len(match.group("indent"))
        names = _attr_text(match.group("attrs"))
        if match.group("tag") in _FIELD_TAGS and caption:
            names.append(caption)
        following = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if (
            _TOGGLE.search(match.group("attrs"))
            and following
            and not _INTERACTIVE_LINE.match(lines[i + 1])
        ):
            # A wrapping <label> prints its text after the box it wraps.
            names.append(following)
        for child in lines[i + 1 :]:
            child_depth = len(child) - len(child.lstrip("\t"))
            if child_depth <= depth or _INTERACTIVE_LINE.match(child):
                break
            names.append(child.strip())
        index = int(match.group("index"))
        folded = [name.casefold().strip() for name in names]
        if exact is None and wanted in folded:
            exact = index
        if contains is None and any(wanted in name for name in folded):
            contains = index
    return exact if exact is not None else contains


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
        self._runs: dict[str, RunScript] = {}
        self._executor_runs: dict[str, ExecutorScript] = {}
        #: Each native-browser tool result the executor was shown, by run marker, in order.
        self.executor_results: dict[str, list[str]] = {}
        #: While cleared, comms and executor model calls wait: a test holds what comes after a run.
        self.agent_tier_open = asyncio.Event()
        self.agent_tier_open.set()
        self._server: LocalServer | None = None

    @property
    def base_url(self) -> str:
        """The OpenAI-wire base both the dev lane and OPENROUTER_BASE_URL point at."""
        return f"http://127.0.0.1:{self.port}/api/v1"

    @property
    def gemini_base_url(self) -> str:
        """Where GOOGLE_GEMINI_BASE_URL points the Gemini SDK."""
        return f"http://127.0.0.1:{self.port}/"

    def script(
        self, marker: str, *, agent: list[AgentStep], jev: list[JevMove] | None = None
    ) -> None:
        """Script the run whose task carries marker."""
        self._runs[marker] = RunScript(marker=marker, agent=agent, jev=jev or [])
        self._scenario_markers.add(marker)

    def script_executor(self, marker: str, turns: list[ExecutorCall | str]) -> None:
        """Script the executor of the native-browser run whose task carries marker."""
        self._executor_runs[marker] = ExecutorScript(turns=turns)
        self._scenario_markers.add(marker)

    def begin_scenario(self) -> None:
        """Start a scenario: errors shows only what goes wrong from here, in its own runs."""
        self._scenario_start = len(self._errors)
        self._scenario_markers = set()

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

    def _marker_in(self, text: str) -> RunScript | None:
        for marker, run in self._runs.items():
            if marker in text:
                return run
        return None

    def _fail(self, run: RunScript | None, message: str) -> None:
        marker = run.marker if run else None
        self._errors.append(ModelError(marker, f"{marker}: {message}" if marker else message))

    async def _chat(self, request: Request) -> Response:
        body = await request.json()
        try:
            return await self._answer_chat(body)
        except (
            Exception
        ) as exc:  # a fault in the fake itself is recorded and answered loud, never hidden
            self._fail(None, f"the fake failed on {json.dumps(body)[:600]}: {exc!r}")
            return JSONResponse(status_code=500, content={"error": {"message": repr(exc)}})

    async def _answer_chat(self, body: dict[str, Any]) -> Response:
        response_format = body.get("response_format") or {}
        schema = (response_format.get("json_schema") or {}).get("schema") or {}
        properties = set((schema.get("properties") or {}).keys())
        messages: list[dict[str, Any]] = body.get("messages") or []
        system = _directives.message_text(messages[0]) if messages else ""
        tools = body.get("tools") or []
        if not body.get("stream") and len(tools) == 1:
            return self._structured_one_shot(body, tools[0])
        if body.get("stream") or tools:
            await self.agent_tier_open.wait()
            return self._agent_tier(body)
        if (response_format.get("json_schema") or {}).get("name") == _AGENT_OUTPUT:
            if {"memory", "action"} <= properties:
                answer = _agent_output(self._agent_step(messages, schema), properties)
                return self._json_content(answer, messages)
            if properties == {"text"}:
                return self._json_content(self._text_value(messages), messages)
        if system.startswith(_EXTRACT_SYSTEM):
            return self._plain(self._extract(messages), messages)
        if system.startswith(_COMPACTION_SYSTEM):
            self.calls.append(ModelCall("compaction", None))
            return self._plain("The run so far, compacted.", messages)
        if system.startswith(_KEY_TERMS_PROMPT):
            self.calls.append(ModelCall("key_terms", None))
            return self._plain("page text", messages)
        self._fail(None, f"a model request nothing here answers: {json.dumps(body)[:400]}")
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
        """Answer a native-browser executor from its script: the turn after the ones it already took."""
        if _NATIVE_OPEN not in parsed.available_tools:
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
        page = next((t for t in reversed(texts) if _SNAPSHOT in t), "")
        ticket = next((m.group(1) for t in reversed(texts) for m in [_TICKET.search(t)] if m), None)
        args = self._resolve_executor_args(found, planned.args, page, ticket)
        return _directives.ToolCallResponse(name=planned.name, args=args)

    def _resolve_executor_args(self, marker: str, value: Any, page: str, ticket: str | None) -> Any:
        if isinstance(value, Text):
            index = element_index(page, value.text)
            if index is None:
                self._errors.append(
                    ModelError(
                        marker,
                        f"{marker}: no element reads {value.text!r} on the page:\n{page[:1500]}",
                    )
                )
            return index if index is not None else 0
        if isinstance(value, Ticket):
            if ticket is None:
                self._errors.append(ModelError(marker, f"{marker}: no approval ticket to redeem"))
            return ticket or ""
        if isinstance(value, dict):
            return {
                k: self._resolve_executor_args(marker, v, page, ticket) for k, v in value.items()
            }
        if isinstance(value, list):
            return [self._resolve_executor_args(marker, v, page, ticket) for v in value]
        return value

    # --- the Browser-Use agent ---------------------------------------------

    def _agent_step(self, messages: list[dict[str, Any]], schema: dict[str, Any]) -> dict[str, Any]:
        state = "\n".join(_directives.message_text(m) for m in messages if m.get("role") == "user")
        run = self._marker_in(state)
        self.calls.append(ModelCall("agent", run.marker if run else None))
        if run is None:
            self._fail(None, f"an agent step for no scripted run: {state[:300]}")
            return _done("No run was scripted for this task.", success=False)
        asked = hashlib.sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest()
        if asked in run.answered:
            return run.answered[asked]
        answer = self._next_agent_answer(run, state, schema)
        run.answered[asked] = answer
        return answer

    def _next_agent_answer(
        self, run: RunScript, state: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        if run.agent_cursor >= len(run.agent):
            self._fail(run, "the agent was asked for a step past its script")
            return _done("The scripted agent ran out of steps.", success=False)
        planned = run.agent[run.agent_cursor]
        page = _browser_state(state)
        waiting = (
            (planned.wait_for is not None and planned.wait_for not in page)
            or (planned.heard is not None and planned.heard not in state)
            or (planned.gate is not None and not planned.gate.is_set())
        )
        if waiting:
            run.waited += 1
            if run.waited > planned.patience:
                self._fail(run, f"step {run.agent_cursor + 1} waited past its patience")
                return _done("What the step waited on never came.", success=False)
            return {"memory": "Waiting.", "action": [WAIT_A_SECOND]}
        missing = [needed for needed in planned.require if needed not in state]
        if missing:
            self._fail(run, f"the agent was to report {missing} but never saw them")
            return _done(f"Not seen on the page: {missing}", success=False)
        actions = [self._resolve(run, action, page, schema) for action in planned.actions]
        run.agent_cursor += 1
        run.waited = 0
        return {"memory": f"Step {run.agent_cursor} of the script.", "action": actions}

    def _resolve(
        self, run: RunScript, action: dict[str, Any], page: str, schema: dict[str, Any]
    ) -> dict[str, Any]:
        ((name, params),) = action.items()
        offered = _action_params(schema, name)
        if offered is None:
            self._fail(run, f"the agent offers no {name!r} action")
            return action
        resolved: dict[str, Any] = {}
        for key, value in params.items():
            if key not in offered:
                # A param this build's schema does not declare (done_when before Jev's contract had it).
                continue
            if isinstance(value, Text):
                index = element_index(page, value.text)
                if index is None:
                    self._fail(run, f"no element reads {value.text!r} on the page")
                    index = 0
                resolved[key] = index
            elif isinstance(value, str):
                resolved[key] = value.replace(PAGE_URL, _current_url(page))
            else:
                resolved[key] = value
        return {name: resolved}

    def _text_value(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        user = _directives.message_text(messages[-1]) if messages else ""
        run = self._marker_in(user)
        self.calls.append(ModelCall("text_value", run.marker if run else None))
        move = run.last_move if run else None
        if move is None or move.generated is None:
            self._fail(run, f"a value to write with nothing scripted: {user[:300]}")
            return {"text": None}
        return {"text": move.generated}

    def _extract(self, messages: list[dict[str, Any]]) -> str:
        user = "\n".join(_directives.message_text(m) for m in messages if m.get("role") == "user")
        self.calls.append(ModelCall("extract", None))
        content = _WEBPAGE_CONTENT.search(user)
        return content.group(1).strip() if content else user

    # --- Jev ---------------------------------------------------------------

    async def _decisions(self, request: Request) -> Response:
        body = await request.json()
        questions: dict[str, dict[str, Any]] = body.get("questions") or {}
        if JEV_DECISION_QUESTION_KEY in questions:
            return _answered(_approval_judge_answer(questions))
        if REACTION_KIND_QUESTION_KEY in questions:
            return _answered(_no_reaction_answer(questions))
        goals = " ".join(
            json.dumps(question.get("instructions")) for question in questions.values()
        )
        run = self._marker_in(goals)
        self.calls.append(ModelCall("jev", run.marker if run else None))
        if run is None:
            self._fail(None, f"a Jev decision for no scripted run: {goals[:300]}")
            return JSONResponse(status_code=500, content={"error": {"message": "unscripted"}})
        answers: dict[str, Any] = {}
        if "operation" in questions:
            answers = self._operation(run, questions)
        elif "value" in questions:
            answers = {"value": self._value(run, questions["value"])}
        elif "option" in questions:
            answers = {"option": self._option(run, questions["option"])}
        else:
            self._fail(run, f"a Jev question nothing here answers: {list(questions)}")
        return _answered(answers)

    def _operation(self, run: RunScript, questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
        operations = list(questions["operation"]["criteria"])
        if run.jev_cursor >= len(run.jev):
            self._fail(run, "Jev was asked past its script")
            move = JevMove("BLOCKED")
        else:
            move = run.jev[run.jev_cursor]
            run.jev_cursor += 1
        run.last_move = move
        if move.operation not in operations:
            self._fail(run, f"Jev was not offered {move.operation} (offered {operations})")
            move = JevMove("BLOCKED")
        answers: dict[str, Any] = {"operation": _choice(operations, move.operation)}
        head = f"{move.operation.lower()}_target"
        if head in questions and move.target is not None:
            criteria = questions[head]["criteria"]
            chosen = _target_id(criteria, move.target)
            if chosen is None:
                self._fail(run, f"Jev was offered no {move.target!r} to {move.operation}")
                chosen = next(iter(criteria))
            answers[head] = _choice(list(criteria), chosen)
        return answers

    def _value(self, run: RunScript, question: dict[str, Any]) -> dict[str, Any]:
        criteria: dict[str, Any] = question["criteria"]
        move = run.last_move
        wanted = "GENERATE" if move is not None and move.generated is not None else None
        if move is not None and move.value is not None:
            wanted = next((key for key, value in criteria.items() if value == move.value), None)
        if wanted is None:
            self._fail(run, f"no offered value matches {move}: {criteria}")
            wanted = "NONE"
        return _choice(list(criteria), wanted)

    def _option(self, run: RunScript, question: dict[str, Any]) -> dict[str, Any]:
        criteria: dict[str, Any] = question["criteria"]
        move = run.last_move
        wanted = next(
            (key for key, label in criteria.items() if move is not None and label == move.option),
            None,
        )
        if wanted is None:
            self._fail(run, f"no offered option is {move}: {criteria}")
            wanted = next(iter(criteria))
        return _choice(list(criteria), wanted)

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
        self._fail(None, f"a Gemini call nothing here answers: {call}")
        return JSONResponse(status_code=500, content={"error": {"message": "unscripted"}})

    # --- wire ---------------------------------------------------------------

    @staticmethod
    def _json_content(content: dict[str, Any], messages: list[dict[str, Any]]) -> JSONResponse:
        return FakeModels._plain(json.dumps(content), messages)

    @staticmethod
    def _plain(text: str, messages: list[dict[str, Any]]) -> JSONResponse:
        return JSONResponse(
            content=_wire.build_chat_completion(
                "fake", _directives.SayResponse(text), _wire.prompt_tokens(messages)
            )
        )


def _content_text(content: dict[str, Any]) -> str:
    return " ".join(str(part.get("text", "")) for part in content.get("parts") or [])


def _vector(text: str) -> list[float]:
    """Return a stable vector for text: the same text always lands in the same place."""
    seed = hashlib.sha256(text.encode()).digest()
    return [((seed[i % len(seed)] + i) % 256) / 255 - 0.5 for i in range(_EMBEDDING_DIMS)]


#: What the scripted agent writes into the fields Browser-Use asks for outside flash mode.
_AGENT_NARRATION = {
    "thinking": "Following the run's script.",
    "evaluation_previous_goal": "The scripted step ran.",
    "next_goal": "Take the script's next step.",
}


def _agent_output(answer: dict[str, Any], properties: set[str]) -> dict[str, Any]:
    """Return the script's step in the agent output the request's schema asks for, flash mode or not."""
    return {**{k: v for k, v in _AGENT_NARRATION.items() if k in properties}, **answer}


def _done(text: str, *, success: bool) -> dict[str, Any]:
    return {"memory": "Ending the run.", "action": [{"done": {"text": text, "success": success}}]}


def _choice(ids: list[str], chosen: str) -> dict[str, Any]:
    return {"type": "choice", "choice": chosen, "probabilities": _one_hot(ids, chosen)}


def _target_id(criteria: dict[str, Any], text: str) -> str | None:
    """Return the offered target whose label is text, exactly or else containing it."""
    wanted = text.casefold()
    labels = {
        key: re.sub(r"^\[\w+\]\s*", "", str(value.get("element", ""))).casefold()
        for key, value in criteria.items()
    }
    exact = next((key for key, label in labels.items() if label == wanted), None)
    return exact or next((key for key, label in labels.items() if wanted in label), None)


def _current_url(page: str) -> str:
    """Return the address of the tab the agent is on, as its browser state lists it."""
    tabs = dict(_TAB.findall(page))
    current = _CURRENT_TAB.search(page)
    if current is not None and current.group(1) in tabs:
        return tabs[current.group(1)]
    return next(iter(tabs.values()), "")


def _browser_state(state: str) -> str:
    found = _BROWSER_STATE.findall(state)
    return found[-1] if found else ""


def _action_params(schema: dict[str, Any], name: str) -> set[str] | None:
    """Return the params the request's schema declares for an action, or None when it offers no such action."""
    items = ((schema.get("properties") or {}).get("action") or {}).get("items") or {}
    for variant in items.get("anyOf") or [items]:
        declared = (variant.get("properties") or {}).get(name)
        if declared is not None:
            return set((declared.get("properties") or {}).keys())
    return None
