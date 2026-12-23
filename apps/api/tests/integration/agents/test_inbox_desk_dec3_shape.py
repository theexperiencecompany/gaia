"""The Dec 3 Inbox desk mail pass completes and saves every draft.

On Dec 3 a desk spawn paged a 300-message fetch through about twenty query_json calls, was
told it was out of steps at its thirteenth call and reported without drafting anything. This
replays that shape: the real mail-pass brief with standing rules, Gmail stand-ins under their
real names returning 300 messages per fetch (so real compaction saves them to the workspace),
twenty-four query_json pages, then twelve threads read and drafted one per call.

Real: the executor's spawner, the spawn graph and its middleware, the subagent runner.
Replaced: the model, the Gmail and query_json tools, the workspace write. Not exercised:
real Gmail, a real model, the desk executor that spawns one pass per account.
"""

import json
from typing import Any

from langchain_core.tools import tool
import pytest

from app.agents.core.subagents import spawn_agent
from app.agents.prompts.inbox_desk_prompts import INBOX_DESK_MAIL_TASK
from tests.integration.agents.spawn_run import ScriptedWorker, Turn, finish, run_spawn

ACCOUNT_ID = "acct-1"
FETCHED_MESSAGES = 300
QUERY_PAGES = 24
THREADS = [f"thread-{index}" for index in range(12)]
MAX_REQUEST_TOKENS = 94_000
STANDING_RULES = (
    "Standing rules (canvas.md):\n"
    "- Draft a reply to every thread a person is waiting on.\n"
    "- Leave newsletters out of findings."
)
FETCH_QUERIES = ("after:1790000000 in:inbox", "after:1790000000 is:important", "after:1790000000")


@pytest.fixture(autouse=True)
def _fresh_spawn_graphs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spawn_agent, "_graph_cache", {})


def _brief() -> str:
    task = INBOX_DESK_MAIL_TASK.replace("<account id>", ACCOUNT_ID).replace(
        "<window>", "after:1790000000"
    )
    return f"{STANDING_RULES}\n\n{task}"


def _finding_lines() -> str:
    return "\n".join(f"thread: {t} | TO_REPLY | draft: draft-{t}" for t in THREADS)


#: Dec 3's pass: three fetches, the query_json paging, then each thread read and drafted.
DESK_PASS_SCRIPT: list[Turn] = [
    *(
        [{"name": "GMAIL_FETCH_MESSAGES", "args": {"query": q, "max_messages": 1000}}]
        for q in FETCH_QUERIES
    ),
    *(
        [{"name": "query_json", "args": {"path": "/workspace/sweep.jsonl", "offset": 50 * p}}]
        for p in range(QUERY_PAGES)
    ),
    *([{"name": "GMAIL_FETCH_THREAD", "args": {"thread_id": t}}] for t in THREADS),
    *([{"name": "GMAIL_CREATE_EMAIL_DRAFT", "args": {"thread_id": t}}] for t in THREADS),
    finish(_finding_lines()),
]


class DeskPassWorker(ScriptedWorker):
    """Replays DESK_PASS_SCRIPT, one turn per call."""

    def next_turn(self) -> Turn:
        return DESK_PASS_SCRIPT[self.log.turns]

    def report(self) -> str:
        return "Ran out of steps before drafting; partial triage only."


def _desk_tools(drafts: list[str]) -> list[Any]:
    @tool
    async def GMAIL_FETCH_MESSAGES(query: str, max_messages: int) -> str:
        """Fetch the window's messages."""
        messages = [
            {
                "id": f"{query[-8:]}-{index}",
                "threadId": f"thread-{index % 40}",
                "from_address": f"sender{index % 25}@example.com",
                "subject": f"Subject line number {index} about the quarterly plan",
                "snippet": "Following up on the plan we discussed last week. " * 3,
            }
            for index in range(min(max_messages, FETCHED_MESSAGES))
        ]
        return json.dumps({"data": {"messages": messages}})

    @tool
    async def query_json(path: str, offset: int) -> str:
        """Read one page of a saved fetch."""
        page = [
            {"threadId": f"thread-{(offset + i) % 40}", "from_address": f"s{i}@example.com"}
            for i in range(50)
        ]
        return json.dumps({"path": path, "offset": offset, "records": page})

    @tool
    async def GMAIL_FETCH_THREAD(thread_id: str) -> str:
        """Read one thread."""
        return json.dumps(
            {"thread_id": thread_id, "messages": [{"body": f"{thread_id} asks for a reply. " * 80}]}
        )

    @tool
    async def GMAIL_CREATE_EMAIL_DRAFT(thread_id: str) -> str:
        """Save one reply draft."""
        drafts.append(thread_id)
        return json.dumps({"draft_id": f"draft-{thread_id}"})

    return [GMAIL_FETCH_MESSAGES, query_json, GMAIL_FETCH_THREAD, GMAIL_CREATE_EMAIL_DRAFT]


async def test_the_dec3_desk_pass_completes_and_saves_every_draft() -> None:
    drafts: list[str] = []
    llm = DeskPassWorker()

    run = await run_spawn(llm, _desk_tools(drafts), _brief())

    assert drafts == THREADS
    assert run.result == _finding_lines()
    assert not llm.log.saw_wrap_up
    assert len(run.spilled_paths) >= len(FETCH_QUERIES), "the fetches never reached the workspace"
    assert max(llm.log.request_tokens) <= MAX_REQUEST_TOKENS
