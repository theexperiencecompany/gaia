"""Every catalog connector, connected with a key and used: only the provider is a stand-in.

Per connector: a bad key is refused and stores nothing; the good key connects ("Connected as"),
sealed v2 in Postgres; a read runs and asks nothing; a write is gated, approved on the real
ledger, then runs and reaches the provider authenticated; no secret appears in any output, the
terminal view, the log, or the stored row; disconnect forgets the credential.
"""

import json
from typing import Any

from langchain_core.messages import ToolMessage
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.e2e.connectors.cases import CASES
from tests.e2e.connectors.provider_sim import ProviderSim
from tests.helpers import emitted_log_records
from tests.integration.real.ledger_fixtures import Edges
from tests.unit.services.hil.conftest import make_request

from app.agents.tools.connector_tools import run_connector
from app.constants.connectors import RUN_CONNECTOR_TOOL
from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.models.connector_models import SdkConnectorSpec
from app.models.hil_models import ApprovalProposal
from app.services.connectors.connect import connect_connector, disconnect_connector
from app.services.connectors.service import load_connector
from app.services.hil import ledger_decide
from app.services.hil.connector_risk import read_connector_call
from app.services.hil.policy import CallPolicy, PolicyAllow, resolve_policy
from app.services.hil.utils import WhyAsked
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import CredentialPurpose
from shared.py.approvals import ApprovalOutcome, HilAskReason, HilGuardSource

pytestmark = [
    pytest.mark.usefixtures(
        "real_redis", "pg_engine", "credential_key", "docker_runner", "delivery_edges"
    ),
    pytest.mark.timeout(1800),
]

_SEALED_PREFIX = "v2."


async def _credential_row(engine: AsyncEngine, user_id: str, connector_id: str) -> dict[str, Any]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT auth_type, status, access_token, refresh_token, credential "
                    "FROM mcp_credentials WHERE user_id = :u AND integration_id = :i"
                ),
                {"u": user_id, "i": connector_id},
            )
        ).all()
    return dict(rows[0]._mapping) if rows else {}


async def _run(user_id: str, connector_id: str, argv: list[str]) -> ToolMessage:
    result = await run_connector.ainvoke(
        {
            "name": RUN_CONNECTOR_TOOL,
            "args": {"connector_id": connector_id, "argv": argv},
            "id": "call-1",
            "type": "tool_call",
        },
        config={"configurable": {"user_id": user_id}},
    )
    assert isinstance(result, ToolMessage)
    return result


def _answer(message: ToolMessage) -> dict[str, object]:
    """Read the JSON a connector call answered the model with."""
    assert isinstance(message.content, str)
    answer: dict[str, object] = json.loads(message.content)
    return answer


def _visible(message: ToolMessage) -> str:
    """Everything a user or a model could read of one call: the model's text and the terminal view."""
    return f"{message.content}\n{json.dumps(message.artifact, default=str)}"


_CONNECTOR_ASK = WhyAsked(HilAskReason.CONNECTOR, HilGuardSource.CONNECTOR)


async def _policy(user_id: str, connector_id: str, argv: list[str]) -> CallPolicy:
    args = {"connector_id": connector_id, "argv": argv}
    connector = await read_connector_call(user_id, RUN_CONNECTOR_TOOL, args)
    assert connector is not None, f"the gate cannot read {connector_id} {argv}"
    return await resolve_policy(
        make_request(name=RUN_CONNECTOR_TOOL, args=args), user_id, RUN_CONNECTOR_TOOL, connector
    )


async def _approve_on_the_ledger(
    user_id: str, conversation_id: str, connector_id: str, argv: list[str], edges: Edges
) -> str:
    approval_id = await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=conversation_id,
            user_id=user_id,
            fingerprint=f"{connector_id}:{' '.join(argv)}",
            tool_name=RUN_CONNECTOR_TOOL,
            args={"connector_id": connector_id, "argv": argv},
            summary=f"Run {connector_id}",
            owner_agent="executor",
            task_id="t1",
        ),
        new_approval_id(),
    )
    await ledger_decide.decide_ledger(approval_id, user_id=user_id, kind="approve", via="card")
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None and row.outcome is ApprovalOutcome.APPROVED, row
    edges.logged.assert_awaited()
    return approval_id


@pytest.mark.parametrize(
    "connector_id", sorted(CASES), ids=lambda connector_id: CASES[connector_id].label
)
async def test_key_journey(
    connector_id: str,
    pg_engine: AsyncEngine,
    user_id: str,
    conversation_id: str,
    journey_sim: ProviderSim,
    edges: Edges,
) -> None:
    case = CASES[connector_id]
    if case.login_only:
        pytest.skip("signs in only from its CLI: see test_cli_login_journey")
    if case.not_simulable:
        pytest.skip(f"not simulable: {case.not_simulable}")
    sim = journey_sim
    with emitted_log_records() as records:
        refused = await connect_connector(user_id, connector_id, case.bad_fields)
        assert refused.status == "error", refused
        assert "refused" in (refused.error or ""), (refused.error, sim.requests())
        assert await _credential_row(pg_engine, user_id, connector_id) == {}

        connected = await connect_connector(user_id, connector_id, case.fields)
        assert connected.status == "connected", (connected.error, sim.unmatched())
        assert connected.message == f"Connected as {case.identity}", connected.message

        row = await _credential_row(pg_engine, user_id, connector_id)
        assert row["credential"].startswith(_SEALED_PREFIX), row["credential"][:20]
        assert row["access_token"] is None and row["refresh_token"] is None
        for secret in case.secrets:
            assert secret not in json.dumps(row, default=str)
        _, spec = await load_connector(user_id, connector_id)
        stored = await ConnectorCredentialStore(user_id).get(connector_id, CredentialPurpose.RUN)
        assert stored is not None

        # An SDK call is a script, which no listed read can vouch for: it always asks.
        reads_ask = isinstance(spec, SdkConnectorSpec)
        policy = await _policy(user_id, connector_id, case.read)
        assert policy == (_CONNECTOR_ASK if reads_ask else PolicyAllow())
        if isinstance(policy, WhyAsked):
            await _approve_on_the_ledger(user_id, conversation_id, connector_id, case.read, edges)
        read = await _run(user_id, connector_id, case.read)
        assert _answer(read)["ok"] is True, (read.content, sim.unmatched())
        assert case.read_expect in _visible(read), (_visible(read), sim.unmatched())

        outputs = [_visible(read)]
        if not case.reads_only:
            assert await _policy(user_id, connector_id, case.write) == _CONNECTOR_ASK
            await _approve_on_the_ledger(user_id, conversation_id, connector_id, case.write, edges)
            write = await _run(user_id, connector_id, case.write)
            assert _answer(write)["ok"] is True, (write.content, sim.unmatched())
            assert case.write_expect in _visible(write), (_visible(write), sim.unmatched())
            method, path = case.write_request
            seen = [
                r
                for r in sim.requests(case.service)
                if (r["method"], r["path"]) == (method, path) and r["authed"]
            ]
            assert seen, f"the provider never received an authenticated {method} {path}"
            outputs.append(_visible(write))

        await disconnect_connector(user_id, connector_id, remove=True)
        after = await _credential_row(pg_engine, user_id, connector_id)
        assert after == {} or after["status"] != "connected", after
        assert (
            await ConnectorCredentialStore(user_id).get(connector_id, CredentialPurpose.RUN) is None
        )

    assert sim.unmatched() == [], f"requests no fixture answered: {sim.unmatched()}"
    everything = "\n".join([*outputs, json.dumps(records, default=str), repr(connected)])
    for secret in case.secrets:
        assert secret not in everything, f"{connector_id}: a secret reached an output or the log"
