"""Every step of an erasure through its real client, against stand-in servers at the HTTP boundary.

Real: erase_account and each step, the Dodo, Composio, E2B, WorkOS, PostHog and Langfuse clients,
the LangGraph checkpointer, Postgres and Redis. Stand-ins: the servers those clients call (respx),
Cloudinary's and Resend's SDK calls, which do not go through httpx, and a temporary directory as
the workspace mount.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
import json
from pathlib import Path
import re
from unittest.mock import AsyncMock, MagicMock, patch

from composio import Composio
from dodopayments import DodoPayments
import httpx
import pytest
import respx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation, present, worker_database_url
from workos import AsyncWorkOSClient

from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.config.deployment import BlobStoreKind
from app.config.settings import settings
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.device_tokens import device_token_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.device_token_models import PlatformType
from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.models.user_models import (
    BioStatus,
    OnboardingPhase,
    OnboardingPreferences,
    UserDocument,
    UserUpdate,
)
from app.scripts.delete_user_account import rows_to_delete
from app.services import conversation_service
from app.services.account_deletion import erase
from app.services.account_deletion.erase import ErasureIncompleteError, erase_account
from app.services.composio.composio_service import ComposioService
from app.services.composio.langchain_composio_service import LangchainProvider
from app.services.payments.payment_service import payment_service
from app.services.sandbox.local_sandbox import LocalDockerSandbox
from shared.py.ids import new_object_id

AT = datetime(2026, 6, 1, tzinfo=UTC)
DODO = "https://test.dodopayments.com"
COMPOSIO = "https://backend.composio.dev"
WORKOS = "https://api.workos.com"
LANGFUSE = "https://langfuse.test"
POSTHOG = "https://us.posthog.com"
PHOTO = "https://res.cloudinary.com/gaia-cloud/image/upload/v1/user_photo.png"

_KEYS = {
    "DODO_PAYMENTS_API_KEY": "dodo",
    "COMPOSIO_KEY": "composio",
    "E2B_API_KEY": "e2b_" + "0" * 40,
    "E2B_DOMAIN": "e2b.test",
    "RESEND_API_KEY": "resend",
    "RESEND_AUDIENCE_ID": "aud",
    "POSTHOG_PROJECT_TOKEN": "phc",
    "POSTHOG_PERSONAL_API_KEY": "phx",
    "POSTHOG_PROJECT_ID": "7",
    "LANGFUSE_PUBLIC_KEY": "pk",
    "LANGFUSE_SECRET_KEY": "sk",
    "LANGFUSE_HOST": LANGFUSE,
    "LINK_CONTENT_BUCKET": None,
    "ENV": "development",
}


def dodo_subscription(user: UserDocument, status: str, **fields: object) -> dict[str, object]:
    return {
        "subscription_id": f"sub_{user.id}",
        "status": status,
        "product_id": "pdt_pro",
        "customer": {"customer_id": "cus_1", "email": user.email, "name": "Gone"},
        "metadata": {"user_id": user.id},
        "created_at": "2026-06-01T00:00:00Z",
        "next_billing_date": "2027-01-01T00:00:00Z",
        "previous_billing_date": "2026-12-01T00:00:00Z",
        "currency": "USD",
        "quantity": 1,
        "recurring_pre_tax_amount": 2000,
        "cancel_at_next_billing_date": False,
        "billing": {"country": "IN"},
        "addons": [],
        "meters": [],
        "on_demand": False,
        "payment_frequency_count": 1,
        "payment_frequency_interval": "Month",
        "subscription_period_count": 1,
        "subscription_period_interval": "Year",
        "tax_inclusive": True,
        "trial_period_days": 0,
        **fields,
    }


@pytest.fixture
async def checkpointer(pg_engine: AsyncEngine) -> AsyncIterator[CheckpointerManager]:
    del pg_engine
    manager = CheckpointerManager(
        conninfo=worker_database_url("pgrepo").replace("postgresql+asyncpg", "postgresql")
    )
    await manager.setup()
    yield manager
    await manager.close()


@pytest.fixture
def servers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, checkpointer: CheckpointerManager
) -> respx.MockRouter:
    """Point every client at its stand-in; the router fails a call nothing expects."""
    for name, value in _KEYS.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(settings, "JUICEFS_HOST_MOUNT_PATH", str(tmp_path))
    monkeypatch.setattr("app.services.storage.juicefs._is_mounted", lambda: True)
    monkeypatch.setattr(
        payment_service,
        "client",
        DodoPayments(bearer_token="dodo", base_url=DODO),
        raising=False,
    )
    composio = ComposioService.__new__(ComposioService)
    composio.composio = Composio(
        provider=LangchainProvider(), api_key="composio", base_url=COMPOSIO
    )
    monkeypatch.setattr(erase, "get_composio_service", lambda: composio)
    workos = AsyncWorkOSClient(api_key="sk_test", client_id="client_test")
    monkeypatch.setattr(erase, "get_async_workos_client", lambda: workos)

    async def manager() -> CheckpointerManager:
        return checkpointer

    monkeypatch.setattr(conversation_service, "get_checkpointer_manager", manager)
    monkeypatch.setattr("app.services.blob_store.require_cloudinary", lambda: None)
    monkeypatch.setattr(
        "app.services.blob_store.cloudinary.config", lambda: MagicMock(cloud_name="gaia-cloud")
    )
    return respx.MockRouter(assert_all_called=True)


async def person_to_erase(engine: AsyncEngine, *, subscribed: bool = True) -> UserDocument:
    user = await user_repository.create(
        UserDocument(email=f"{new_object_id()}@gaia.dev", name="Gone", timezone="Asia/Kolkata")
    )
    await user_repository.complete_onboarding(
        user.id,
        phase=OnboardingPhase.COMPLETED,
        bio_status=BioStatus.PENDING,
        preferences=OnboardingPreferences(profession="founder"),
    )
    await ensure_postgres_conversation(engine, new_object_id(), user.id)
    await device_token_repository.register(
        user_id=user.id,
        token=f"ExponentPushToken[{user.id}]",
        platform=PlatformType.IOS,
        device_id=f"iphone-{user.id}",
    )
    if subscribed:
        await subscription_repository.create(
            SubscriptionDocument(
                dodo_subscription_id=f"sub_{user.id}",
                user_id=user.id,
                product_id="pdt_pro",
                status=SubscriptionStatus.CANCELLED,
                created_at=AT,
            )
        )
    return present(await user_repository.get(user.id))


async def _checkpoints(engine: AsyncEngine, *threads: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint)"
                " VALUES (:thread, '', '1', '{}')"
            ),
            [{"thread": thread} for thread in threads],
        )


async def _leaving_person(engine: AsyncEngine, mount: Path) -> UserDocument:
    user = await person_to_erase(engine)
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE subscriptions SET status = 'active' WHERE user_id = :id"), {"id": user.id}
        )
        await connection.execute(
            text(
                "INSERT INTO e2b_sandboxes (user_id, shard_id, state, sandbox_id)"
                " VALUES (:id, 0, 'active', 'sbx-1')"
            ),
            {"id": user.id},
        )
    [conversation_id] = await conversation_repository.ids_for_user(user.id)
    await _checkpoints(engine, conversation_id, f"executor_{conversation_id}", f"beside_{user.id}")
    for tree in ("users", "skills"):
        (mount / tree / user.id).mkdir(parents=True)
        (mount / tree / user.id / "notes.md").write_text("mine")
    return present(await user_repository.update(user.id, UserUpdate(picture=PHOTO)))


def _composio_page(ids: list[str]) -> httpx.Response:
    return httpx.Response(
        200, json={"items": [{"id": i} for i in ids], "total_pages": 1, "current_page": 1}
    )


async def test_every_store_is_emptied_through_its_own_client(
    pg_engine: AsyncEngine, servers: respx.MockRouter, tmp_path: Path
) -> None:
    user = await _leaving_person(pg_engine, tmp_path)
    [conversation_id] = await conversation_repository.ids_for_user(user.id)
    chats = {conversation_id, f"executor_{conversation_id}"}
    sub_url = f"{DODO}/subscriptions/sub_{user.id}"
    servers.get(sub_url).respond(200, json=dodo_subscription(user, "active"))
    ended = servers.patch(sub_url).respond(200, json=dodo_subscription(user, "cancelled"))
    servers.get(f"{DODO}/payments").respond(200, json={"items": []})
    accounts = servers.get(
        url__regex=re.escape(COMPOSIO) + r"/api/v3[^/]*/connected_accounts"
    ).mock(side_effect=[_composio_page(["ca_1", "ca_2"]), _composio_page([])])
    revoked = servers.delete(
        url__regex=re.escape(COMPOSIO) + r"/api/v3[^/]*/connected_accounts/ca_\d"
    ).respond(200, json={"success": True})
    killed = servers.delete("https://api.e2b.test/sandboxes/sbx-1").respond(204)
    posthog = servers.post(f"{POSTHOG}/api/projects/7/persons/bulk_delete/").respond(202, json={})
    servers.get(f"{LANGFUSE}/api/public/traces").respond(
        200, json={"data": [], "meta": {"page": 1, "limit": 100, "totalItems": 0, "totalPages": 0}}
    )
    logins = servers.get(f"{WORKOS}/user_management/users").respond(
        200,
        json={
            "object": "list",
            "data": [
                {
                    "object": "user",
                    "id": "user_w",
                    "email": user.email,
                    "email_verified": True,
                    "created_at": "2026-06-01T00:00:00Z",
                    "updated_at": "2026-06-01T00:00:00Z",
                }
            ],
            "list_metadata": {"before": None, "after": None},
        },
    )
    login = servers.delete(f"{WORKOS}/user_management/users/user_w").respond(202)

    with (
        servers,
        patch("app.services.blob_store.cloudinary.uploader") as uploader,
        patch("app.services.email.providers.resend_provider.resend.Contacts") as contacts,
    ):
        uploader.destroy.return_value = {"result": "ok"}
        await erase_account(user)

        # Inside the block: the router forgets its calls when it closes.
        assert json.loads(ended.calls.last.request.content) == {"status": "cancelled"}
        assert accounts.call_count == 2
        assert {call.request.url.path[-4:] for call in revoked.calls} == {"ca_1", "ca_2"}
        assert killed.called and login.called
        assert json.loads(posthog.calls.last.request.content)["distinct_ids"] == [user.id]
        assert logins.calls.last.request.url.params["email"] == user.email

    uploader.destroy.assert_called_once_with("user_photo", resource_type="image", invalidate=True)
    contacts.remove.assert_called_once_with(audience_id="aud", email=user.email)
    assert not (tmp_path / "users" / user.id).exists()
    assert not (tmp_path / "skills" / user.id).exists()
    async with pg_engine.connect() as connection:
        threads = await connection.execute(text("SELECT thread_id FROM checkpoints"))
        assert {row[0] for row in threads}.isdisjoint(chats)
        assert await connection.scalar(
            text("SELECT count(*) FROM checkpoints WHERE thread_id = :thread"),
            {"thread": f"beside_{user.id}"},
        )
    assert await rows_to_delete(user.id) == {}


#: Every key a self-hosted GAIA may leave unset.
_HOSTED_ONLY = (
    "DODO_PAYMENTS_API_KEY",
    "COMPOSIO_KEY",
    "E2B_API_KEY",
    "RESEND_API_KEY",
    "RESEND_AUDIENCE_ID",
    "POSTHOG_PROJECT_TOKEN",
    "POSTHOG_PERSONAL_API_KEY",
    "POSTHOG_PROJECT_ID",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_HOST",
)


async def test_a_member_of_a_self_hosted_gaia_with_no_outside_service_is_erased_whole(
    pg_engine: AsyncEngine,
    servers: respx.MockRouter,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in _HOSTED_ONLY:
        monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    monkeypatch.setattr(settings, "BLOB_STORE", BlobStoreKind.LOCAL)
    monkeypatch.setattr(settings, "LOCAL_CODE_SANDBOX", True)
    monkeypatch.setattr(settings, "LOCAL_FILE_STORAGE_PATH", str(tmp_path / "files"))
    monkeypatch.setattr("app.services.blob_store._is_mountpoint", lambda _path: True)
    user, member = [await person_to_erase(pg_engine, subscribed=False) for _ in range(2)]
    [conversation_id] = await conversation_repository.ids_for_user(user.id)
    await _checkpoints(pg_engine, conversation_id)
    trees = [tmp_path / tree for tree in ("users", "skills", "files")]
    for person in (user, member):
        for tree in trees:
            (tree / person.id).mkdir(parents=True)
            (tree / person.id / "notes.md").write_text("mine")
    before = await rows_to_delete(member.id)

    # The router knows no address, so any call to an outside service fails the test.
    with servers, patch.object(LocalDockerSandbox, "kill", AsyncMock()) as container:
        await erase_account(user)

    container.assert_awaited_once_with()
    assert [(tree / user.id).exists() for tree in trees] == [False] * 3
    assert [(tree / member.id).exists() for tree in trees] == [True] * 3
    assert await rows_to_delete(user.id) == {}
    assert await rows_to_delete(member.id) == before
    async with pg_engine.connect() as connection:
        threads = await connection.execute(text("SELECT thread_id FROM checkpoints"))
        assert conversation_id not in {row[0] for row in threads}


async def test_a_dodo_that_does_not_confirm_keeps_the_whole_account(
    pg_engine: AsyncEngine, servers: respx.MockRouter, tmp_path: Path
) -> None:
    user = await _leaving_person(pg_engine, tmp_path)
    sub_url = f"{DODO}/subscriptions/sub_{user.id}"
    # Dodo answers 200 and still has it active: only its own word ends the charging.
    servers.get(sub_url).respond(200, json=dodo_subscription(user, "active"))
    servers.patch(sub_url).respond(200, json=dodo_subscription(user, "active"))

    with servers, pytest.raises(ErasureIncompleteError, match="did not end"):
        await erase_account(user)

    [kept] = await subscription_repository.list_for_user(user.id)
    assert kept.status == SubscriptionStatus.ACTIVE
    assert (tmp_path / "users" / user.id / "notes.md").exists()


pytestmark = pytest.mark.usefixtures("pg_engine")


async def test_the_images_gaia_made_are_found_by_owner_and_once(pg_engine: AsyncEngine) -> None:
    user, someone_else = [await person_to_erase(pg_engine, subscribed=False) for _ in range(2)]
    entries = [
        (user, "reply", {"image": {"url": "https://img.test/reply.png"}}),
        (user, "work_finished", {"image": {"url": "https://img.test/work.png"}}),
        (user, "work_finished", {"image": {"url": "https://img.test/work.png"}}),
        (user, "reply", {"text": "no image"}),
        (user, "user_message", {"image": {"url": "https://elsewhere.test/pasted.png"}}),
        (someone_else, "reply", {"image": {"url": "https://img.test/theirs.png"}}),
    ]
    async with pg_engine.begin() as connection:
        for seq, (owner, kind, body) in enumerate(entries, start=1):
            [conversation_id] = await conversation_repository.ids_for_user(owner.id)
            await connection.execute(
                text(
                    "INSERT INTO conversation_entries"
                    " (id, conversation_id, user_id, seq, entry_id, at, kind, body)"
                    " VALUES (:id, :c, :u, :seq, :entry, now(), :kind, CAST(:body AS jsonb))"
                ),
                {
                    "id": new_object_id(),
                    "c": conversation_id,
                    "u": owner.id,
                    "seq": seq,
                    "entry": f"e{seq}",
                    "kind": kind,
                    "body": json.dumps(body),
                },
            )

    found = await conversation_repository.image_urls_for_user(user.id)

    assert sorted(found) == ["https://img.test/reply.png", "https://img.test/work.png"]
