"""Integration tests for the dev-only identity + seeding layer."""

from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import timedelta
import io
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, patch
import zipfile

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
import pytest

from app.api.v1.endpoints.dev import run_briefing_now, seed_dev_user_data
from app.constants.auth import DEV_USER_MISSING_HINT
from app.constants.briefing import BriefingKind, BriefingRunOutcome
from app.constants.mascot import MascotEyeStyle, MascotSkin
from app.constants.payments import DEV_PRO_PRODUCT_ID, DEV_PRO_TERM_DAYS
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.projects import project_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.user_mascots import user_mascot_repository
from app.db.repositories.users import user_repository
from app.models.files_models import FileDocument
from app.models.mascot_models import Mascot
from app.models.payment_models import SubscriptionStatus
from app.models.user_models import AuthenticatedUser, UserDocument
from app.schemas.dev_schemas import (
    DeleteDevUserResponse,
    DevAgentRunResponse,
    DevBriefingRunResponse,
    DevDeletedCounts,
    SeedDevDataRequest,
    SeedDevDataResponse,
)
from app.services import dev_service
from app.services.briefing.errors import BriefingGenerationError
from app.services.platform_link_service import PlatformLinkService
from app.utils.errors import AppError, ConversationAlreadyExistsError
from shared.py.ids import new_object_id
from tests.helpers import captured_wide_event, last_await

DEV_EMAIL = "dev@gaia.local"


@asynccontextmanager
async def _noop_lifespan(app: FastAPI):
    yield


def _cors_only(app: FastAPI) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def _build_app() -> FastAPI:
    """Create the real app with a no-op lifespan and CORS-only middleware."""
    with (
        patch("app.core.app_factory.lifespan", _noop_lifespan),
        patch("app.core.app_factory.configure_middleware", _cors_only),
    ):
        from app.core.app_factory import create_app

        return create_app()


async def _client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_XLSX_PARTS = {
    "[Content_Types].xml": (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
        'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
    ),
    "_rels/.rels": (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    ),
    "xl/workbook.xml": (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Inventory" sheetId="1" r:id="rId1"/></sheets></workbook>'
    ),
    "xl/_rels/workbook.xml.rels": (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    ),
    "xl/worksheets/sheet1.xml": (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Title</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>Year</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>Time-Parking 2</t></is></c>'
        '<c r="B2"><v>2009</v></c></row>'
        '<row r="3"><c r="A3" t="inlineStr"><is><t>The Widest Goalpost</t></is></c>'
        '<c r="B3"><v>2021</v></c></row>'
        "</sheetData></worksheet>"
    ),
}


def _minimal_xlsx() -> bytes:
    """Build a genuine OOXML spreadsheet inline (this repo ships no xlsx writer).

    Real bytes matter: the point of the attachment tests is that anydoc
    actually parses them, so a fake payload would defeat the test.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in _XLSX_PARTS.items():
            archive.writestr(name, body)
    return buffer.getvalue()


@contextmanager
def _ingestion_edges_stubbed(capture_metadata=None):
    """Stub only the external edges of FileService.upload.

    Validation, MIME/magic-byte checks, and the local anydoc extraction all run
    for real — those are the behaviour under test. Cloudinary, Postgres, pgvector,
    the JuiceFS mirror, and the summarization LLM are the process boundaries a
    CI run cannot reach.
    """
    user = UserDocument.model_validate({"id": new_object_id(), "email": DEV_EMAIL, "name": "dev"})

    async def summarize(inputs, config=None):
        del config
        return [SimpleNamespace(text="stub summary") for _ in inputs]

    llm = MagicMock()
    llm.abatch = AsyncMock(side_effect=summarize)

    with (
        patch(
            "app.services.dev_service.require_dev_user",
            new_callable=AsyncMock,
            return_value=user,
        ),
        patch(
            "app.services.dev_service.ensure_dev_conversation",
            new_callable=AsyncMock,
        ),
        patch(
            "app.services.files.service.blob_store",
            return_value=MagicMock(put=AsyncMock(return_value="https://cdn.test/file")),
        ),
        patch(
            "app.services.files.service.file_repository.create",
            new_callable=AsyncMock,
            side_effect=capture_metadata,
        ),
        patch("app.services.files.service.index_file", new_callable=AsyncMock),
        patch(
            "app.services.files.service.mirror_upload",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch("app.services.files.service.write_summary_sidecar", new_callable=AsyncMock),
        patch("app.services.files.file_utils.resolve_model", MagicMock()),
        patch("app.services.files.file_utils.with_llm_retry", MagicMock(return_value=llm)),
    ):
        yield


# ---------------------------------------------------------------------------
# Router mounting
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestDevRouterMounting:
    async def test_dev_routes_absent_without_bypass(self, monkeypatch):
        """With no DEV_AUTH_BYPASS_EMAIL, the router is never mounted → 404."""
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", None)
        app = _build_app()

        client = await _client(app)
        async with client:
            response = await client.post("/api/v1/dev/users", json={"email": DEV_EMAIL})
        assert response.status_code == 404

    async def test_dev_routes_mounted_with_bypass(self, monkeypatch):
        """Setting the bypass mounts the router → mint route responds (200)."""
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", DEV_EMAIL)
        app = _build_app()

        with patch(
            "app.api.v1.endpoints.dev.mint_dev_user",
            new_callable=AsyncMock,
            return_value=UserDocument.model_validate(
                {"id": new_object_id(), "email": DEV_EMAIL, "name": "dev"}
            ),
        ) as mock_mint:
            client = await _client(app)
            async with client:
                response = await client.post("/api/v1/dev/users", json={"email": DEV_EMAIL})

        assert response.status_code == 200
        assert response.json()["email"] == DEV_EMAIL
        mock_mint.assert_awaited_once_with(DEV_EMAIL, None)

    # These direct agent-invocation routes run as any impersonated user with the
    # full tool registry — the highest-blast-radius surface on the router — so
    # every one must 404-when-unmounted; nothing else keeps them off prod.
    HIGH_BLAST_RADIUS_ROUTES: ClassVar[list[tuple[str, str, dict[str, str] | None]]] = [
        ("POST", "/api/v1/dev/executor", {"email": DEV_EMAIL, "task": "noop"}),
        ("POST", "/api/v1/dev/attachments", None),
        ("DELETE", "/api/v1/dev/users/dev@gaia.local", None),
    ]

    @pytest.mark.parametrize(
        ("method", "path", "body"),
        HIGH_BLAST_RADIUS_ROUTES,
        ids=lambda v: v if isinstance(v, str) else "",
    )
    async def test_privileged_routes_absent_without_bypass(self, monkeypatch, method, path, body):
        """Every privileged dev route — not just /users — 404s when unmounted."""
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", None)
        app = _build_app()

        client = await _client(app)
        async with client:
            response = await client.request(method, path, json=body)
        assert response.status_code == 404

    async def test_privileged_routes_mounted_with_bypass(self, monkeypatch):
        """With the bypass set, the executor route must be registered and reach 200."""
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", DEV_EMAIL)
        app = _build_app()

        agent_result = DevAgentRunResponse(
            user_id="u1",
            conversation_id="c1",
            thread_id="t1",
            agent="executor",
            message="ok",
        )
        with (
            patch(
                "app.api.v1.endpoints.dev.run_executor_direct",
                new_callable=AsyncMock,
                return_value=agent_result,
            ) as mock_exec,
        ):
            client = await _client(app)
            async with client:
                exec_response = await client.post(
                    "/api/v1/dev/executor", json={"email": DEV_EMAIL, "task": "noop"}
                )

        assert exec_response.status_code == 200
        mock_exec.assert_awaited_once_with(DEV_EMAIL, "noop", None, None)

    async def test_seed_endpoint_forwards_payload(self, monkeypatch):
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", DEV_EMAIL)
        app = _build_app()

        with patch(
            "app.api.v1.endpoints.dev.seed_dev_data",
            new_callable=AsyncMock,
            return_value=SeedDevDataResponse(
                email=DEV_EMAIL,
                user_id="u1",
                todos_created=3,
                conversations_created=2,
                postmarks_created=12,
                editions_created=5,
                platforms_linked=["telegram"],
                platform_user_ids={"telegram": "dev-telegram-u1"},
                pro=True,
                notifications_created=0,
            ),
        ) as mock_seed:
            client = await _client(app)
            async with client:
                response = await client.post(
                    "/api/v1/dev/seed",
                    json={
                        "email": DEV_EMAIL,
                        "todos": 3,
                        "conversations": 2,
                        "platform_links": ["telegram"],
                        "postmarks": 12,
                        "editions": 5,
                        "pro": True,
                    },
                )

        assert response.status_code == 200
        body = response.json()
        assert body["todos_created"] == 3
        assert body["conversations_created"] == 2
        assert body["postmarks_created"] == 12
        assert body["editions_created"] == 5
        assert body["pro"] is True
        mock_seed.assert_awaited_once_with(
            SeedDevDataRequest(
                email=DEV_EMAIL,
                todos=3,
                conversations=2,
                platform_links=["telegram"],
                postmarks=12,
                editions=5,
                pro=True,
            )
        )

    async def test_seed_wide_event_records_the_requested_counts(self):
        seeded = SeedDevDataResponse(
            email=DEV_EMAIL,
            user_id="u1",
            todos_created=3,
            conversations_created=2,
            postmarks_created=12,
            editions_created=0,
            platforms_linked=[],
            platform_user_ids={},
            pro=False,
            notifications_created=0,
        )
        with patch(
            "app.api.v1.endpoints.dev.seed_dev_data",
            new_callable=AsyncMock,
            return_value=seeded,
        ):
            async with captured_wide_event() as event:
                await seed_dev_user_data(
                    SeedDevDataRequest(
                        email=DEV_EMAIL, todos=3, conversations=2, postmarks=12, editions=4
                    )
                )

        assert event["dev"] == {
            "operation": "seed",
            "email": DEV_EMAIL,
            "todos": 3,
            "conversations": 2,
            "postmarks": 12,
            "editions": 4,
            "user_id": "u1",
        }


# ---------------------------------------------------------------------------
# Service logic
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestDevServiceLogic:
    @pytest.fixture(autouse=True)
    def saved_mascot(self) -> Iterator[AsyncMock]:
        """Stand in for the user_mascots table, empty; yields what the seed saves."""
        with (
            patch.object(user_mascot_repository, "get", AsyncMock(return_value=None)),
            patch.object(user_mascot_repository, "save", AsyncMock()) as save,
        ):
            yield save

    async def test_a_seeded_user_has_met_their_gaia(self, saved_mascot: AsyncMock):
        user = UserDocument.model_validate({"id": str(new_object_id()), "email": DEV_EMAIL})
        with (
            patch.object(user_mascot_repository, "get", AsyncMock(return_value=None)) as read,
            patch.object(user_repository, "get_by_email", AsyncMock(return_value=user)),
            patch.object(user_repository, "complete_onboarding", AsyncMock()),
            patch.object(dev_service, "seed_dev_postmarks", AsyncMock()),
            patch.object(dev_service, "seed_dev_editions", AsyncMock()),
        ):
            await dev_service.seed_dev_data(
                SeedDevDataRequest(email=DEV_EMAIL, todos=0, conversations=0)
            )

        read.assert_awaited_once_with(user.id)
        saved_mascot.assert_awaited_once_with(
            user.id,
            Mascot(name="GAIA", skin=MascotSkin.GAIA, eye_style=MascotEyeStyle.SMOOTH),
        )

    async def test_mint_is_idempotent(self):
        """Repeated mints return the same user id (find-or-create delegated)."""
        from app.services import dev_service

        oid = new_object_id()
        user = UserDocument.model_validate({"id": str(oid), "email": DEV_EMAIL, "name": "dev"})

        with (
            patch.object(
                dev_service,
                "store_user_info",
                new_callable=AsyncMock,
                side_effect=[(oid, True), (oid, False)],
            ),
            patch.object(user_repository, "get", new_callable=AsyncMock, return_value=user),
        ):
            first = await dev_service.mint_dev_user(DEV_EMAIL)
            second = await dev_service.mint_dev_user(DEV_EMAIL)

        assert first.id == second.id == str(oid)
        assert first.email == DEV_EMAIL

    async def test_mint_passes_an_explicit_name_through_untouched(self):
        """A caller-supplied name reaches the signup path verbatim."""
        from app.services import dev_service

        created: list[UserDocument] = []

        async def capture_create(document: UserDocument) -> tuple[UserDocument, bool]:
            stored = document.model_copy(update={"id": new_object_id()})
            created.append(stored)
            return stored, True

        async def load_created(user_id: str) -> UserDocument:
            return created[-1]

        with (
            patch.object(
                user_repository,
                "get_by_email",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch.object(user_repository, "get_or_create_by_email", side_effect=capture_create),
            patch.object(user_repository, "get", side_effect=load_created),
        ):
            user = await dev_service.mint_dev_user(DEV_EMAIL, name="Ada Lovelace")

        assert created[0].name == "Ada Lovelace"
        assert user.name == "Ada Lovelace"

    async def test_mint_without_a_name_stores_no_name(self):
        """An unnamed mint stores no name, as real signup does, rather than one guessed from the email."""
        from app.services import dev_service

        created: list[UserDocument] = []

        async def capture_create(document: UserDocument) -> tuple[UserDocument, bool]:
            stored = document.model_copy(update={"id": new_object_id()})
            created.append(stored)
            return stored, True

        async def load_created(user_id: str) -> UserDocument:
            return created[-1]

        with (
            patch.object(
                user_repository,
                "get_by_email",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch.object(user_repository, "get_or_create_by_email", side_effect=capture_create),
            patch.object(user_repository, "get", side_effect=load_created),
        ):
            user = await dev_service.mint_dev_user("ada.lovelace@gaia.local")

        assert created[0].name is None
        assert user.name is None

    async def test_seed_creates_expected_counts(self):
        """Seed calls the real create paths exactly N times each."""
        from app.services import dev_service

        oid = new_object_id()
        user = UserDocument.model_validate({"id": str(oid), "email": DEV_EMAIL})
        mock_complete = AsyncMock()
        with (
            patch.object(
                user_repository,
                "get_by_email",
                new_callable=AsyncMock,
                return_value=user,
            ) as mock_get_by_email,
            patch.object(user_repository, "complete_onboarding", mock_complete),
            patch.object(
                dev_service.TodoService, "create_todo", new_callable=AsyncMock
            ) as mock_todo,
            patch.object(
                dev_service, "create_conversation_service", new_callable=AsyncMock
            ) as mock_convo,
            patch.object(PlatformLinkService, "ensure_linkable", new_callable=AsyncMock),
            patch.object(PlatformLinkService, "link_account", new_callable=AsyncMock) as mock_link,
            patch.object(dev_service, "seed_dev_postmarks", new_callable=AsyncMock) as mock_stamps,
            patch.object(dev_service, "seed_dev_editions", new_callable=AsyncMock) as mock_editions,
        ):
            result = await dev_service.seed_dev_data(
                SeedDevDataRequest(
                    email=DEV_EMAIL,
                    todos=3,
                    conversations=2,
                    platform_links=["telegram", "slack"],
                    postmarks=4,
                    editions=3,
                )
            )

        mock_get_by_email.assert_awaited_once_with(DEV_EMAIL)
        assert mock_todo.await_count == 3
        assert [c.args[0].title for c in mock_todo.await_args_list] == [
            "Sample todo 1",
            "Sample todo 2",
            "Sample todo 3",
        ]
        assert {c.args[1] for c in mock_todo.await_args_list} == {result.user_id}
        assert mock_convo.await_count == 2
        assert mock_link.await_count == 2
        assert result.todos_created == 3
        assert result.conversations_created == 2
        assert result.platforms_linked == ["telegram", "slack"]
        assert result.user_id == str(oid)
        mock_stamps.assert_awaited_once_with(user, 4)
        assert result.postmarks_created == 4
        mock_editions.assert_awaited_once_with(user, 3)
        assert result.editions_created == 3

        # Seeding marks onboarding complete via the gated repository method.
        assert last_await(mock_complete).args[0] == str(oid)
        assert last_await(mock_complete).kwargs["phase"] == dev_service.OnboardingPhase.COMPLETED
        assert last_await(mock_complete).kwargs["bio_status"] == dev_service.BioStatus.NO_GMAIL
        # The seeded preferences are the contract: a profession and a response style,
        # with the Q2 need fields explicitly unset (seeding answers no questions for
        # the user) so a seeded account cannot masquerade as one that picked needs.
        assert last_await(mock_complete).kwargs["preferences"] == dev_service.OnboardingPreferences(
            profession="Developer",
            needs=None,
            other_need=None,
            response_style="casual",
        )

    async def test_seed_delivers_each_requested_notification_to_the_seeded_user(self):
        user = UserDocument.model_validate({"id": str(new_object_id()), "email": DEV_EMAIL})
        with (
            patch.object(
                user_repository, "get_by_email", new_callable=AsyncMock, return_value=user
            ),
            patch.object(user_repository, "complete_onboarding", new_callable=AsyncMock),
            patch.object(dev_service, "seed_dev_postmarks", new_callable=AsyncMock),
            patch.object(dev_service, "seed_dev_editions", new_callable=AsyncMock),
            patch.object(dev_service, "_notify_in_app", new_callable=AsyncMock) as notify,
        ):
            await dev_service.seed_dev_data(
                SeedDevDataRequest(
                    email=DEV_EMAIL, todos=0, conversations=0, notifications=["First", "Second"]
                )
            )

        assert [c.args for c in notify.await_args_list] == [(user.id, "First"), (user.id, "Second")]

    @pytest.mark.parametrize(("already_active", "expect_created"), [(False, True), (True, False)])
    async def test_seed_pro_grants_one_active_subscription(
        self, already_active: bool, expect_created: bool
    ):
        from app.services import dev_service

        oid = new_object_id()
        user = UserDocument.model_validate({"id": str(oid), "email": DEV_EMAIL})
        existing = MagicMock() if already_active else None
        with (
            patch.object(
                user_repository,
                "get_by_email",
                new_callable=AsyncMock,
                return_value=user,
            ),
            patch.object(user_repository, "complete_onboarding", AsyncMock()),
            patch.object(
                subscription_repository,
                "get_active_for_user",
                new_callable=AsyncMock,
                return_value=existing,
            ) as mock_active,
            patch.object(subscription_repository, "create", new_callable=AsyncMock) as mock_create,
            patch.object(
                dev_service, "invalidate_plan_cache", new_callable=AsyncMock
            ) as mock_invalidate,
        ):
            result = await dev_service.seed_dev_data(
                SeedDevDataRequest(
                    email=DEV_EMAIL, todos=0, conversations=0, platform_links=[], pro=True
                )
            )

        assert result.pro is True
        assert mock_create.await_count == int(expect_created)
        assert mock_invalidate.await_count == int(expect_created)
        mock_active.assert_awaited_once_with(str(oid))
        if expect_created:
            created = last_await(mock_create).args[0]
            assert created.user_id == str(oid)
            assert created.status == SubscriptionStatus.ACTIVE.value
            assert created.dodo_subscription_id == f"dev_{oid}"
            assert created.product_id == DEV_PRO_PRODUCT_ID
            assert created.created_at is not None
            assert created.created_at.utcoffset() == timedelta(0)
            assert created.previous_billing_date == created.created_at
            assert created.next_billing_date == created.created_at + timedelta(
                days=DEV_PRO_TERM_DAYS
            )
            mock_invalidate.assert_awaited_once_with(str(oid))

    async def _seed_telegram(
        self,
        user_id: str,
        linked: dict[tuple[str, str], dict[str, object]],
        unlinks: list[str] | None = None,
    ):
        """Seed telegram against a link store that holds one account per (user, platform), as the real one does."""
        from app.services import dev_service
        from app.services.platform_link_service import AccountHasDifferentPlatformError

        async def ensure_linkable(user_id, platform, platform_user_id):
            held = linked.get((user_id, platform))
            if held is not None and held["platform_user_id"] != platform_user_id:
                raise AccountHasDifferentPlatformError("already linked")

        async def link_account(*, user_id, platform, platform_user_id, profile):
            await ensure_linkable(user_id, platform, platform_user_id)
            linked[(user_id, platform)] = {"platform_user_id": platform_user_id, "profile": profile}

        async def unlink_account(user_id, platform):
            if unlinks is not None:
                unlinks.append(platform)
            linked.pop((user_id, platform), None)

        user = UserDocument.model_validate({"id": user_id, "email": DEV_EMAIL, "name": "Dev"})
        with (
            patch.object(
                user_repository,
                "get_by_email",
                new_callable=AsyncMock,
                return_value=user,
            ),
            patch.object(user_repository, "complete_onboarding", new_callable=AsyncMock),
            patch.object(PlatformLinkService, "ensure_linkable", side_effect=ensure_linkable),
            patch.object(PlatformLinkService, "link_account", side_effect=link_account),
            patch.object(PlatformLinkService, "unlink_account", side_effect=unlink_account),
        ):
            return await dev_service.seed_dev_data(
                SeedDevDataRequest(
                    email=DEV_EMAIL, todos=0, conversations=0, platform_links=["telegram"]
                )
            )

    async def test_seed_links_the_seeded_identity_the_harness_injects_as(self):
        user_id = new_object_id()
        linked: dict[tuple[str, str], dict[str, object]] = {}

        result = await self._seed_telegram(user_id, linked)

        assert linked == {
            (user_id, "telegram"): {
                "platform_user_id": result.platform_user_ids["telegram"],
                "profile": {"username": "dev_telegram", "display_name": "Dev"},
            }
        }

    async def test_seed_replaces_a_different_account_already_linked_on_that_platform(self):
        """A real Telegram account and the harness's synthetic one cannot share the slot; the seed wins."""
        user_id = new_object_id()
        linked: dict[tuple[str, str], dict[str, object]] = {
            (user_id, "telegram"): {"platform_user_id": "tg-real", "profile": {"username": "me"}}
        }

        result = await self._seed_telegram(user_id, linked)

        assert linked == {
            (user_id, "telegram"): {
                "platform_user_id": result.platform_user_ids["telegram"],
                "profile": {"username": "dev_telegram", "display_name": "Dev"},
            }
        }

    async def test_reseeding_keeps_the_seeded_link_without_unlinking_it(self):
        """Only a different account is replaced: the harness's own id, already linked, stays put."""
        user_id = new_object_id()
        seeded = {"platform_user_id": f"dev-telegram-{user_id}", "profile": {"username": "x"}}
        linked: dict[tuple[str, str], dict[str, object]] = {(user_id, "telegram"): seeded}
        unlinks: list[str] = []

        await self._seed_telegram(user_id, linked, unlinks)

        assert unlinks == []

    async def test_seed_rejects_unknown_platform_before_writing(self):
        """An invalid platform aborts with 400 and writes nothing."""
        from app.services import dev_service
        from app.utils.errors import AppError

        user = UserDocument.model_validate({"id": new_object_id(), "email": DEV_EMAIL})
        with (
            patch.object(
                user_repository,
                "get_by_email",
                new_callable=AsyncMock,
                return_value=user,
            ),
            patch.object(
                dev_service.TodoService, "create_todo", new_callable=AsyncMock
            ) as mock_todo,
        ):
            with pytest.raises(AppError) as exc:
                await dev_service.seed_dev_data(
                    SeedDevDataRequest(
                        email=DEV_EMAIL, todos=1, conversations=0, platform_links=["myspace"]
                    )
                )

        assert exc.value.status_code == 400
        mock_todo.assert_not_awaited()

    async def test_seed_link_conflict_is_a_409_and_writes_nothing_else(self):
        """A platform account another user holds got an unhandled 500 and half-seeded data."""
        from app.constants.platform_links import LINK_CONFLICT_PLATFORM_TAKEN
        from app.services import dev_service
        from app.services.platform_link_service import PlatformAccountTakenError
        from app.utils.errors import AppError

        user = UserDocument.model_validate({"id": new_object_id(), "email": DEV_EMAIL})
        with (
            patch.object(
                user_repository,
                "get_by_email",
                new_callable=AsyncMock,
                return_value=user,
            ),
            patch.object(user_repository, "complete_onboarding", AsyncMock()),
            patch.object(
                dev_service.TodoService, "create_todo", new_callable=AsyncMock
            ) as mock_todo,
            patch.object(
                dev_service, "create_conversation_service", new_callable=AsyncMock
            ) as mock_convo,
            patch.object(
                PlatformLinkService,
                "ensure_linkable",
                AsyncMock(side_effect=PlatformAccountTakenError("held by another user")),
            ),
        ):
            with pytest.raises(AppError) as exc:
                await dev_service.seed_dev_data(
                    SeedDevDataRequest(
                        email=DEV_EMAIL, todos=2, conversations=1, platform_links=["telegram"]
                    )
                )

        assert exc.value.status_code == 409
        assert exc.value.code == LINK_CONFLICT_PLATFORM_TAKEN
        mock_todo.assert_not_awaited()
        mock_convo.assert_not_awaited()

    async def test_seed_writes_no_link_when_any_platform_conflicts(self):
        """Linking in parallel let telegram commit while slack raised: a 409 with a half-linked user."""
        from app.constants.platform_links import LINK_CONFLICT_PLATFORM_TAKEN
        from app.services import dev_service, platform_link_service
        from app.utils.errors import AppError

        oid = new_object_id()
        user = UserDocument.model_validate({"id": oid, "email": DEV_EMAIL})
        other_user = UserDocument.model_validate(
            {"id": new_object_id(), "email": "other@gaia.local"}
        )

        async def holder(platform: str, _platform_user_id: str):
            return other_user if platform == "slack" else None

        repo = platform_link_service.user_repository
        with (
            patch.object(
                user_repository,
                "get_by_email",
                new_callable=AsyncMock,
                return_value=user,
            ),
            patch.object(user_repository, "complete_onboarding", AsyncMock()),
            patch.object(repo, "get_by_platform_id", AsyncMock(side_effect=holder)),
            patch.object(repo, "get", AsyncMock(return_value=user)),
            patch.object(repo, "link_platform", AsyncMock()) as mock_write,
        ):
            with pytest.raises(AppError) as exc:
                await dev_service.seed_dev_data(
                    SeedDevDataRequest(
                        email=DEV_EMAIL,
                        todos=0,
                        conversations=0,
                        platform_links=["telegram", "slack"],
                    )
                )

        assert exc.value.code == LINK_CONFLICT_PLATFORM_TAKEN
        mock_write.assert_not_awaited()

    async def test_seed_missing_user_404_with_hint(self):
        from app.services import dev_service
        from app.utils.errors import AppError

        with patch.object(
            user_repository, "get_by_email", new_callable=AsyncMock, return_value=None
        ):
            with pytest.raises(AppError) as exc:
                await dev_service.seed_dev_data(
                    SeedDevDataRequest(email=DEV_EMAIL, todos=1, conversations=0, platform_links=[])
                )

        assert exc.value.status_code == 404
        assert DEV_USER_MISSING_HINT in exc.value.fix

    async def test_deleting_a_dev_user_removes_its_brief_state_and_reports_the_counts(self):
        user_id = new_object_id()
        user = UserDocument.model_validate({"id": user_id, "email": DEV_EMAIL})
        with (
            patch.object(
                user_repository, "get_by_email", new_callable=AsyncMock, return_value=user
            ),
            patch.object(todo_repository, "list_for_user", new_callable=AsyncMock, return_value=[]),
            patch.object(
                todo_repository, "delete_all_for_user", new_callable=AsyncMock, return_value=3
            ) as todos_delete,
            patch.object(
                conversation_repository,
                "delete_all_for_user",
                new_callable=AsyncMock,
                return_value=["c1", "c2"],
            ) as conversations_delete,
            patch.object(
                project_repository, "delete_all_for_user", new_callable=AsyncMock, return_value=1
            ) as projects_delete,
            patch.object(
                user_repository, "delete", new_callable=AsyncMock, return_value=True
            ) as user_delete,
            patch.object(dev_service, "mark_sandbox_dead", new_callable=AsyncMock) as mark_dead,
        ):
            result = await dev_service.delete_dev_user(DEV_EMAIL)
        mark_dead.assert_awaited_once_with(user_id)

        todos_delete.assert_awaited_once_with(user_id)
        conversations_delete.assert_awaited_once_with(user_id)
        projects_delete.assert_awaited_once_with(user_id)
        user_delete.assert_awaited_once_with(user_id)
        assert result == DeleteDevUserResponse(
            email=DEV_EMAIL,
            user_id=user_id,
            deleted=DevDeletedCounts(todos=3, conversations=2, projects=1, user=1),
        )


# ---------------------------------------------------------------------------
# X-Dev-User impersonation (real WorkOSAuthMiddleware)
# ---------------------------------------------------------------------------


def _build_bypass_probe_app() -> FastAPI:
    """Build a minimal app running the real bypass middleware plus a probe route."""
    from app.api.v1.middleware.auth import WorkOSAuthMiddleware

    app = FastAPI()

    @app.get("/probe")
    async def probe(request: Request) -> JSONResponse:
        user = getattr(request.state, "user", None)
        if not isinstance(user, AuthenticatedUser):
            return JSONResponse(status_code=401, content={"detail": "no user"})
        return JSONResponse(content={"email": user.email, "dev_bypass": user.dev_bypass})

    app.add_middleware(WorkOSAuthMiddleware, workos_client=MagicMock())
    return app


@pytest.mark.integration
class TestDevUserImpersonation:
    @pytest.fixture
    def bypass_users(self):
        return {
            email: UserDocument.model_validate(
                {"id": new_object_id(), "email": email, "name": name}
            )
            for email, name in ((DEV_EMAIL, "Dev"), ("other@gaia.local", "Other"))
        }

    @pytest.fixture
    async def probe_client(self, monkeypatch, bypass_users):
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", DEV_EMAIL)

        async def fake_get_by_email(email):
            return bypass_users.get(email)

        with patch(
            "app.api.v1.middleware.auth.user_repository.get_by_email",
            AsyncMock(side_effect=fake_get_by_email),
        ):
            app = _build_bypass_probe_app()
            client = await _client(app)
            async with client:
                yield client

    async def test_defaults_to_env_email(self, probe_client):
        response = await probe_client.get("/probe")
        assert response.status_code == 200
        body = response.json()
        assert body["email"] == DEV_EMAIL
        assert body["dev_bypass"] is True

    async def test_header_switches_user(self, probe_client):
        response = await probe_client.get("/probe", headers={"X-Dev-User": "other@gaia.local"})
        assert response.status_code == 200
        assert response.json()["email"] == "other@gaia.local"

    async def test_unknown_header_email_401_with_hint(self, probe_client):
        response = await probe_client.get("/probe", headers={"X-Dev-User": "ghost@nope.local"})
        assert response.status_code == 401
        assert DEV_USER_MISSING_HINT in response.json()["message"]


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestDevAttachments:
    """The dev attachment route must run the product's ingestion, not a copy of it.

    The GAIA-Bench harness skipped 34 of 165 rows on the belief that attachments
    were a product gap; they were not — only this endpoint was missing. A dev
    route that re-implemented extraction would make the benchmark green while
    testing code no user runs, so these tests let the REAL anydoc extraction run
    and assert on cell text only a real .xlsx parse can produce. Only the
    genuinely external edges (Cloudinary, Postgres, pgvector, the summary LLM, the
    JuiceFS mirror) are stubbed.
    """

    @pytest.fixture
    def app(self, monkeypatch):
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", DEV_EMAIL)
        return _build_app()

    async def test_upload_extracts_real_spreadsheet_content(self, app):
        """A real .xlsx POSTed to the route comes back with its actual cells."""
        stored: dict[str, object] = {}

        async def capture_metadata(document):
            stored["document"] = document

        with _ingestion_edges_stubbed(capture_metadata):
            client = await _client(app)
            async with client:
                response = await client.post(
                    "/api/v1/dev/attachments",
                    data={"email": DEV_EMAIL, "conversation_id": "conv-xlsx-1"},
                    files={"file": ("inventory.xlsx", _minimal_xlsx(), XLSX_MIME)},
                )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["type"] == XLSX_MIME
        assert body["conversation_id"] == "conv-xlsx-1"

        pages = body["page_wise_summary"]
        assert isinstance(pages, list) and pages, body
        content = pages[0]["data"]["content"]
        # Cell values that exist only inside the .xlsx bytes — a stubbed or
        # re-implemented extractor cannot produce them.
        assert "Time-Parking 2" in content
        assert "The Widest Goalpost" in content
        assert "2009" in content

        # Persisted with the conversation id, which is what makes the file
        # reachable from a later /dev/executor run on the same conversation.
        document = stored["document"]
        assert isinstance(document, FileDocument)
        assert document.conversation_id == "conv-xlsx-1"

    async def test_upload_rejects_a_content_type_the_product_rejects(self, app):
        """The dev route inherits the shipped allowlist — it does not widen it."""
        with _ingestion_edges_stubbed():
            client = await _client(app)
            async with client:
                response = await client.post(
                    "/api/v1/dev/attachments",
                    data={"email": DEV_EMAIL, "conversation_id": "conv-mkv-1"},
                    files={"file": ("clip.mkv", b"\x1aE\xdf\xa3mkv", "video/x-matroska")},
                )

        assert response.status_code == 415, response.text

    async def test_upload_extracts_real_zip_listing_and_preview(self, app):
        """A valid .zip passes validation and lists its entries and small text previews."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("CATEGORIES.xml", "<cats><cat>Produce</cat></cats>")
            archive.writestr("report.pdf", b"%PDF-1.4")

        with _ingestion_edges_stubbed():
            client = await _client(app)
            async with client:
                response = await client.post(
                    "/api/v1/dev/attachments",
                    data={"email": DEV_EMAIL, "conversation_id": "conv-zip-1"},
                    files={"file": ("bundle.zip", buf.getvalue(), "application/zip")},
                )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["type"] == "application/zip"
        assert "CATEGORIES.xml" in body["description"]
        assert "Produce" in body["description"]
        assert "./user-uploaded/" in body["description"]


class TestDevBriefingRun:
    async def test_runs_the_kinds_pipeline_for_the_users_id(self):
        run_brief = AsyncMock(return_value=BriefingRunOutcome.SENT)
        user = SimpleNamespace(id="u-brief")
        with (
            patch("app.api.v1.endpoints.dev.run_brief", run_brief),
            patch(
                "app.api.v1.endpoints.dev.user_repository.get_by_email",
                new_callable=AsyncMock,
                return_value=user,
            ) as get_by_email,
        ):
            async with captured_wide_event() as event:
                response = await run_briefing_now(BriefingKind.DAILY, DEV_EMAIL)

        get_by_email.assert_awaited_once_with(DEV_EMAIL)
        run_brief.assert_awaited_once_with("u-brief", BriefingKind.DAILY)
        assert response == DevBriefingRunResponse(
            user_id="u-brief", kind="daily", outcome=BriefingRunOutcome.SENT
        )
        assert event["dev"] == {
            "operation": "run_briefing",
            "kind": "daily",
            "email": DEV_EMAIL,
            "user_id": "u-brief",
            "outcome": "sent",
        }

    async def test_an_unknown_kind_is_refused_by_the_route_itself(self, monkeypatch):
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", DEV_EMAIL)
        client = await _client(_build_app())
        async with client:
            response = await client.post(f"/api/v1/dev/briefing/monthly/{DEV_EMAIL}")

        assert response.status_code == 422

    async def test_an_unknown_email_is_a_404_naming_how_to_mint_it(self):
        run_daily = AsyncMock()
        with (
            patch("app.api.v1.endpoints.dev.run_brief", run_daily),
            patch(
                "app.api.v1.endpoints.dev.user_repository.get_by_email",
                new_callable=AsyncMock,
                return_value=None,
            ),
            pytest.raises(AppError) as caught,
        ):
            await run_briefing_now(BriefingKind.DAILY, "ghost@gaia.local")

        assert (caught.value.status_code, caught.value.code) == (404, "dev_user_not_found")
        assert (caught.value.message, caught.value.fix) == (
            "No GAIA user exists for 'ghost@gaia.local'",
            "Mint it via POST /api/v1/dev/users",
        )
        run_daily.assert_not_awaited()

    async def test_a_failed_generation_is_an_envelope_naming_the_reason(self, monkeypatch):
        from app.config.settings import settings as app_settings

        monkeypatch.setattr(app_settings, "DEV_AUTH_BYPASS_EMAIL", DEV_EMAIL)
        reason = "The brief's headline and lede contradict its items: x"
        run_daily = AsyncMock(side_effect=BriefingGenerationError(reason))
        with (
            patch("app.api.v1.endpoints.dev.run_brief", run_daily),
            patch(
                "app.api.v1.endpoints.dev.user_repository.get_by_email",
                new_callable=AsyncMock,
                return_value=SimpleNamespace(id="u-brief"),
            ),
        ):
            client = await _client(_build_app())
            async with client:
                response = await client.post(f"/api/v1/dev/briefing/daily/{DEV_EMAIL}")

        body = response.json()
        assert response.status_code == 502
        assert {k: body[k] for k in ("message", "why", "fix", "code")} == {
            "message": "The daily briefing could not be generated",
            "why": reason,
            "fix": "Read the reason and rerun; a recurring one is a prompt or voice-check bug",
            "code": "briefing_generation_failed",
        }

    async def test_a_failed_generation_carries_the_user_id_and_cause_for_the_wide_event(self):
        failure = BriefingGenerationError("the lede contradicts the items")
        with (
            patch("app.api.v1.endpoints.dev.run_brief", AsyncMock(side_effect=failure)),
            patch(
                "app.api.v1.endpoints.dev.user_repository.get_by_email",
                new_callable=AsyncMock,
                return_value=SimpleNamespace(id="u-brief"),
            ),
            pytest.raises(AppError) as caught,
        ):
            await run_briefing_now(BriefingKind.WEEKLY, DEV_EMAIL)

        assert caught.value.meta == {"user_id": "u-brief"}
        assert caught.value.__cause__ is failure


async def test_a_dev_attachment_carries_its_declared_length_to_the_upload() -> None:
    document = SimpleNamespace(file_id="f1", type="text/plain", page_wise_summary=None)
    user = SimpleNamespace(id="u1")
    with (
        patch.object(dev_service, "require_dev_user", AsyncMock(return_value=user)),
        patch.object(dev_service, "ensure_dev_conversation", AsyncMock()) as ensure_conv,
        patch.object(dev_service.FileService, "upload", AsyncMock(return_value=document)) as upload,
    ):
        await dev_service.attach_dev_file("a@b.c", "c1", MagicMock(), 12)

    ensure_conv.assert_awaited_once_with("u1", "c1")
    assert last_await(upload).kwargs["content_length"] == 12


class TestEnsureDevConversation:
    async def test_creates_conversation_when_absent(self) -> None:
        with (
            patch.object(
                conversation_repository, "exists", AsyncMock(return_value=False)
            ) as mock_exists,
            patch.object(conversation_repository, "create", AsyncMock()) as mock_create,
        ):
            await dev_service.ensure_dev_conversation("u1", "conv-fresh")

        mock_exists.assert_awaited_once_with("conv-fresh", user_id="u1")
        mock_create.assert_awaited_once()
        created_doc = mock_create.call_args.args[0]
        assert created_doc.user_id == "u1"
        assert created_doc.conversation_id == "conv-fresh"

    async def test_noop_when_conversation_already_exists(self) -> None:
        with (
            patch.object(
                conversation_repository, "exists", AsyncMock(return_value=True)
            ) as mock_exists,
            patch.object(conversation_repository, "create", AsyncMock()) as mock_create,
        ):
            await dev_service.ensure_dev_conversation("u1", "conv-existing")

        mock_exists.assert_awaited_once_with("conv-existing", user_id="u1")
        mock_create.assert_not_awaited()

    async def test_handles_concurrent_creation_race_gracefully(self) -> None:
        with (
            patch.object(conversation_repository, "exists", AsyncMock(return_value=False)),
            patch.object(
                conversation_repository,
                "create",
                AsyncMock(side_effect=ConversationAlreadyExistsError(message="exists")),
            ) as mock_create,
        ):
            await dev_service.ensure_dev_conversation("u1", "conv-race")

        mock_create.assert_awaited_once()
