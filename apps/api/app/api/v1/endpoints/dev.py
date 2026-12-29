"""Dev-only identity + seeding endpoints (mounted only in development).

Mint users, seed deterministic sample data, attach files, and tear them down so
coding agents can bootstrap a full environment without a WorkOS login. The router
is mounted by ``create_app`` only when ``ENV == development`` and
``DEV_AUTH_BYPASS_EMAIL`` is set, so every route here 404s in production.
"""

from typing import Annotated

from fastapi import APIRouter, File, Form, Header, UploadFile, status

from app.api.v1.endpoints.mobile_auth import QrClaimResponse, QrUser
from app.constants.briefing import (
    BriefingKind,
)
from app.constants.vfs import SAFE_PATH_ID_PATTERN
from app.db.repositories.users import user_repository
from app.models.files_models import FileDocument
from app.models.user_models import UserDocument
from app.schemas.dev_schemas import (
    CreateDevUserRequest,
    DeleteDevUserResponse,
    DevAgentRunResponse,
    DevBriefingRunResponse,
    PersonaSignInRequest,
    PretendProduct,
    PretendPurchase,
    PretendPurchaseRequest,
    RunDevAgentRequest,
    SeedDevDataRequest,
    SeedDevDataResponse,
)
from app.services.briefing.errors import BriefingGenerationError
from app.services.briefing.pipeline import run_brief
from app.services.dev_agent_service import run_executor_direct
from app.services.dev_personas import Persona, prepare_persona, store_account_of
from app.services.dev_service import (
    attach_dev_file,
    delete_dev_user,
    mint_dev_user,
    require_dev_user,
    seed_dev_data,
)
from app.services.dev_store_service import STORE_PRODUCTS, sell
from app.services.mobile_device_service import link_phone
from app.utils.errors import create_error
from shared.py.wide_events import log

router = APIRouter(prefix="/dev", tags=["Dev"])


@router.post("/users")
async def create_dev_user(payload: CreateDevUserRequest) -> UserDocument:
    """Idempotently mint (find-or-create) a dev user by email."""
    log.set(dev={"operation": "mint_user", "email": payload.email})
    user = await mint_dev_user(payload.email, payload.name)
    log.set(dev={"user_id": user.id})
    return user


@router.post("/seed")
async def seed_dev_user_data(payload: SeedDevDataRequest) -> SeedDevDataResponse:
    """Seed deterministic todos/conversations/briefs/platform links for an existing dev user."""
    log.set(
        dev={
            "operation": "seed",
            "email": payload.email,
            "todos": payload.todos,
            "conversations": payload.conversations,
            "postmarks": payload.postmarks,
            "editions": payload.editions,
        }
    )
    result = await seed_dev_data(payload)
    log.set(dev={"user_id": result.user_id})
    return result


@router.delete("/users/{email}")
async def remove_dev_user(email: str) -> DeleteDevUserResponse:
    """Remove a dev user and the data it owns (teardown for tests)."""
    log.set(dev={"operation": "delete_user", "email": email})
    result = await delete_dev_user(email)
    log.set(dev={"user_id": result.user_id})
    return result


@router.post("/attachments", status_code=status.HTTP_201_CREATED)
async def attach_dev_conversation_file(
    file: Annotated[UploadFile, File()],
    email: Annotated[str, Form(min_length=3, max_length=320)],
    conversation_id: Annotated[str, Form(pattern=SAFE_PATH_ID_PATTERN)],
    content_length: Annotated[int | None, Header(alias="content-length")] = None,
) -> FileDocument:
    """Ingest a file for a dev user's conversation via the real upload service.

    Same ``FileService.upload`` the production upload endpoint runs, so pass the
    ``conversation_id`` a later ``POST /dev/executor`` run uses and the executor
    will surface the file to itself exactly as it does for a real chat upload.
    """
    log.set(dev={"operation": "attach_file", "email": email, "conversation_id": conversation_id})
    document = await attach_dev_file(email, conversation_id, file, content_length)
    log.set(dev={"file_id": document.file_id, "mime_type": document.type})
    return document


@router.post("/executor")
async def run_executor(payload: RunDevAgentRequest) -> DevAgentRunResponse:
    """Run the executor agent directly with a task, skipping the comms agent."""
    log.set(dev={"operation": "run_executor", "email": payload.email})
    result = await run_executor_direct(
        payload.email, payload.task, payload.conversation_id, payload.model
    )
    dev_meta: dict[str, object] = {
        "user_id": result.user_id,
        "thread_id": result.thread_id,
        "converged": result.converged,
        "tool_calls_count": len(result.tool_calls),
    }
    if result.usage is not None:
        dev_meta["llm_calls"] = result.usage.llm_calls
    log.set(dev=dev_meta)
    return result


@router.post("/briefing/{kind}/{email}")
async def run_briefing_now(kind: BriefingKind, email: str) -> DevBriefingRunResponse:
    """Run the full daily/weekly briefing pipeline for a dev user, synchronously.

    The founder-day harness's trigger: same code path as the cron (curation →
    context → silent agent run → persist → deliver), without waiting for 8am.
    """
    log.set(dev={"operation": "run_briefing", "kind": kind, "email": email})
    user = await user_repository.get_by_email(email)
    if user is None:
        raise create_error(
            message=f"No GAIA user exists for '{email}'",
            fix="Mint it via POST /api/v1/dev/users",
            status_code=status.HTTP_404_NOT_FOUND,
            code="dev_user_not_found",
        )
    try:
        outcome = await run_brief(user.id, kind)
    except BriefingGenerationError as e:
        # The model's output failed validation: an upstream failure the harness must see.
        raise create_error(
            message=f"The {kind} briefing could not be generated",
            why=str(e),
            fix="Read the reason and rerun; a recurring one is a prompt or voice-check bug",
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="briefing_generation_failed",
            user_id=user.id,
        ) from e
    log.set(dev={"user_id": user.id, "outcome": outcome.value})
    return DevBriefingRunResponse(user_id=user.id, kind=kind, outcome=outcome)


@router.post("/personas/{persona}/sign-in")
async def sign_in_as_persona(persona: Persona, payload: PersonaSignInRequest) -> QrClaimResponse:
    """Sign a phone in as a ready-made person, making them first or, asked to start over, anew.

    The phone gets a token of its own, as from a QR code, so everything after this is a real sign-in.
    """
    log.set(dev={"operation": "persona", "persona": persona, "start_over": payload.start_over})
    user = await prepare_persona(persona, start_over=payload.start_over)
    token = await link_phone(user.id, payload.phone)
    log.set(user={"id": user.id})
    return QrClaimResponse(
        token=token, user=QrUser(user_id=user.id, email=user.email, name=user.name or "")
    )


@router.get("/store/products")
async def list_pretend_store_products() -> list[PretendProduct]:
    """List what the pretend App Store sells, at the prices the real one has."""
    log.set(dev={"operation": "pretend_store_products"})
    return list(STORE_PRODUCTS.values())


@router.post("/store/purchases")
async def buy_from_pretend_store(payload: PretendPurchaseRequest) -> PretendPurchase:
    """Sell a plan with nobody paying: the phone records what this signs, as it does Apple's."""
    log.set(dev={"operation": "pretend_store_buy", "product_id": payload.product_id})
    return await sell(payload.product_id, payload.account_token)


@router.get("/store/purchases/{email}")
async def list_pretend_store_purchases(email: str) -> list[PretendPurchase]:
    """List the active purchases of the store account on this person's phone, signed again."""
    log.set(dev={"operation": "pretend_store_owned", "email": email})
    return await store_account_of(await require_dev_user(email))
