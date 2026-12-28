"""A connector as a user meets it in chat: the connect card, connect, a read, an approved write.

Every turn is a real chat message to a running sim stack (mise dev --sim, scripted model in
tools/llm-stub), so the comms agent hands the executor a run_connector call and the real
tool runs it in the real docker runner against the provider simulator. Per journey: the
connect card appears, the user connects (a key, or a CLI sign-in the simulator approves), the
read comes back with the terminal view, the write asks first, and runs once approved.

Attach to a stack the API of which was started with CONNECTOR_SIM_CA_PATH pointing at the
simulator's CA and CONNECTOR_SIM_ADDRESS at its port: GAIA_SIM_API_URL (e.g. http://localhost:9370) and GAIA_SIM_CONTROL_DIR (the
simulator's control directory), and for the drafted connector GAIA_SIM_POSTGRES_URL
(the stack's database). Without the first two the journeys are skipped.
"""

from collections.abc import Callable, Iterator
import json
import os
from pathlib import Path
from typing import Any
import uuid

import httpx
import pytest
from sqlalchemy import create_engine, delete, insert, select
from tests._harness.waits import until_blocking
from tests.e2e.connectors.cases import CASES, DRAFTS, Case
from tests.e2e.connectors.provider_sim import ProviderSim

from app.db.tables.identity import UserRow
from app.db.tables.integrations import IntegrationRow

API_URL = os.environ.get("GAIA_SIM_API_URL")
CONTROL_DIR = os.environ.get("GAIA_SIM_CONTROL_DIR")
POSTGRES_URL = os.environ.get("GAIA_SIM_POSTGRES_URL")
DEV_USER = {"email": "delivered+dev@resend.dev", "name": "Dev"}
_TURN_SECONDS = 120
_POLL_SECONDS = 1.0
_ENDED = ("done", "failed", "cancelled", "lost")

pytestmark = [
    pytest.mark.skipif(
        not (API_URL and CONTROL_DIR), reason="needs GAIA_SIM_API_URL and GAIA_SIM_CONTROL_DIR"
    ),
    pytest.mark.timeout(1200),
]

# One of each way in: a key on a CLI, a CLI sign-in, REST, a drafted connector.
JOURNEYS = ("aws-cli", "github-cli", "resend-api", "dodo")
SIGN_IN = {"github-cli": "github"}


def _case(name: str) -> Case:
    return CASES[DRAFTS[name]["integration_id"]] if name in DRAFTS else CASES[name]


class Chat:
    """One conversation with the running stack, turn by turn."""

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.conversation = str(uuid.uuid4())

    def say(self, text: str) -> dict[str, Any]:
        """Send one message and return the work item the executor opened for it, once it settles."""
        sent = self.client.post(
            f"/conversations/{self.conversation}/messages",
            json={"message_id": str(uuid.uuid4()), "text": text},
        )
        assert sent.status_code == 202, sent.text
        return self._work_after(sent.json()["seq"])

    def _items(self, kind: str) -> list[dict[str, Any]]:
        screen = self.client.get(f"/conversations/{self.conversation}")
        if screen.status_code == 404:
            return []
        assert screen.status_code == 200, screen.text
        return [item for item in screen.json()["items"] if item["kind"] == kind]

    def _work_after(self, seq: int) -> dict[str, Any]:
        """Return the work the message at seq opened, once it is no longer running."""
        return self._wait(lambda work: work[-1]["seq"] > seq and work[-1]["status"] != "running")

    def finished(self) -> dict[str, Any]:
        """Return the newest work, once it has ended (an approval it waited on is answered)."""
        return self._wait(lambda work: bool(work) and work[-1]["status"] in _ENDED)

    def _wait(self, ready: Callable[[list[dict[str, Any]]], bool]) -> dict[str, Any]:
        def settled() -> dict[str, Any] | None:
            work = self._items("work")
            return work[-1] if work and ready(work) else None

        work = until_blocking(
            settled,
            "the work settled",
            within=_TURN_SECONDS,
            every=_POLL_SECONDS,
            seen=lambda: self._items("work"),
        )
        assert work is not None
        return work


CHATS: dict[httpx.Client, Chat] = {}


def _seed_draft(case: Case) -> None:
    """Put the drafted connector in the stack's database as the dev user's own."""
    assert case.draft and POSTGRES_URL
    draft = DRAFTS[case.draft]
    stored = ("integration_id", "name", "description", "category", "managed_by", "connector_config")
    with create_engine(POSTGRES_URL).begin() as postgres:
        owner = postgres.scalars(select(UserRow.id).where(UserRow.email == DEV_USER["email"])).one()
        postgres.execute(
            delete(IntegrationRow).where(IntegrationRow.integration_id == case.connector_id)
        )
        postgres.execute(
            insert(IntegrationRow).values(
                {**{name: draft[name] for name in stored}, "created_by": owner}
            )
        )


def _tool_data(work: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [
        entry
        for entry in work["tool_data"]
        if name in (entry["tool_name"], entry["data"].get("tool_name"))
    ]


def _directive(connector_id: str, argv: list[str]) -> str:
    call = json.dumps({"connector_id": connector_id, "argv": argv})
    return f"[[tool:run_connector {call}]] [[say:done]]"


@pytest.fixture(scope="module")
def client() -> Iterator[httpx.Client]:
    assert API_URL
    with httpx.Client(base_url=f"{API_URL}/api/v1", timeout=60) as http:
        minted = http.post("/dev/users", json=DEV_USER)
        assert minted.status_code == 200, minted.text
        yield http


@pytest.fixture(scope="module")
def reads() -> dict[str, dict[str, Any]]:
    """Collect the card of the call that ran each journey's read, for the terminal-view check."""
    return {}


@pytest.fixture
def sim() -> ProviderSim:
    assert CONTROL_DIR
    provider = ProviderSim(Path(CONTROL_DIR), "", [])
    provider.forget()
    return provider


def _connect_with_key(client: httpx.Client, case: Case, sim_requests: Callable[[], object]) -> None:
    connected = client.post(
        f"/integrations/connect/{case.connector_id}", json={"connector_fields": case.fields}
    )
    assert connected.status_code == 200, connected.text
    assert connected.json()["status"] == "connected", (connected.json(), sim_requests())


def _connect_with_sign_in(client: httpx.Client, sim: ProviderSim, case: Case) -> None:
    started = client.post(f"/integrations/{case.connector_id}/cli-login")
    assert started.status_code == 200, started.text
    approved = False

    def connected() -> bool:
        nonlocal approved
        state = client.get(f"/integrations/{case.connector_id}/cli-login").json()
        assert state is not None and state["phase"] not in ("failed", "timed_out"), state
        if state["phase"] == "waiting" and not approved:
            sim.approve(SIGN_IN[case.label])
            approved = True
        return bool(state["phase"] == "connected")

    until_blocking(connected, "the sign-in connected", within=_TURN_SECONDS, every=_POLL_SECONDS)


def _approve_pending(client: httpx.Client, work: dict[str, Any]) -> dict[str, Any]:
    """Approve the card the work waits on, as the user taps it, and return the work once it ends."""
    approval_id = work["approvals"][0]["data"]["approval_id"]
    decided = client.post(f"/approvals/{approval_id}/decision", json={"decision": "approve"})
    assert decided.status_code == 200 and decided.json()["success"], decided.text
    return CHATS[client].finished()


@pytest.mark.parametrize("name", JOURNEYS)
def test_connector_in_chat(
    client: httpx.Client, sim: ProviderSim, name: str, reads: dict[str, dict[str, Any]]
) -> None:
    case = _case(name)
    if case.draft:
        _seed_draft(case)
    chat = Chat(client)
    CHATS[client] = chat
    client.delete(f"/integrations/{case.connector_id}")

    asked = chat.say(_directive(case.connector_id, case.read))
    if asked["approvals"]:
        # An SDK script no listed read can vouch for asks before it runs, connected or not.
        asked = _approve_pending(client, asked)
    cards = _tool_data(asked, "integration_connection_required")
    assert [card["data"]["integration_id"] for card in cards] == [case.connector_id], (
        asked["status"],
        [entry["tool_name"] for entry in asked["tool_data"]],
    )

    if name in SIGN_IN:
        _connect_with_sign_in(client, sim, case)
    else:
        _connect_with_key(client, case, sim.unmatched)
    chat.finished()

    read = chat.say(_directive(case.connector_id, case.read))
    if read["approvals"]:
        read = _approve_pending(client, read)
    # A read that asked first runs from its approval, whose card holds the output.
    ran = _tool_data(read, "approve") or _tool_data(read, "run_connector")
    assert ran, read
    assert not _tool_data(read, "integration_connection_required")
    assert case.read_expect in json.dumps(read["tool_data"]), read["tool_data"]
    reads[name] = ran[-1]

    write = chat.say(_directive(case.connector_id, case.write))
    assert write["approvals"], (write["status"], [e["tool_name"] for e in write["tool_data"]])
    settled = _approve_pending(client, write)
    assert case.write_expect in json.dumps(settled["tool_data"]), settled["tool_data"]
    assert any(
        (r["method"], r["path"]) == case.write_request and r["authed"]
        for r in sim.requests(case.service)
    )


def test_the_terminal_view_reaches_the_chat(reads: dict[str, dict[str, Any]]) -> None:
    """A connector read's card carries its command and output for the terminal view."""
    assert reads, "run the journeys first"
    missing = [name for name, card in reads.items() if "terminal" not in card["data"]]
    assert not missing, f"no terminal view data on the card of: {missing}"
