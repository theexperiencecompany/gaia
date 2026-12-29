"""Request/response schemas for the dev-only identity + seeding endpoints."""

from uuid import UUID

from pydantic import BaseModel, Field

from app.constants.briefing import BriefingKind, BriefingRunOutcome
from app.models.mobile_device_models import PhoneIdentity


class CreateDevUserRequest(BaseModel):
    """Mint (find-or-create) a dev user by email."""

    email: str = Field(min_length=3, max_length=320, description="User email (unique key)")
    name: str | None = Field(default=None, max_length=200, description="Display name")


class SeedDevDataRequest(BaseModel):
    """Seed deterministic sample data for an existing dev user."""

    email: str = Field(min_length=3, max_length=320)
    todos: int = Field(default=0, ge=0, le=100)
    conversations: int = Field(default=0, ge=0, le=100)
    platform_links: list[str] = Field(
        default_factory=list,
        description="Platforms to link (discord, slack, telegram, whatsapp)",
    )
    postmarks: int = Field(
        default=0,
        ge=0,
        description="Delivered past Air Mail briefs to seed, each with a distinct city stamp",
    )
    editions: int = Field(
        default=0,
        ge=0,
        description="Delivered past daily briefs to seed, one per non-postal edition family, plus a weekly recap",
    )
    pro: bool = Field(
        default=False,
        description="Grant an active dev Pro subscription, so paid-only surfaces open",
    )
    notifications: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Titles of in-app notifications to deliver to the user, one per title",
    )


class SeedDevDataResponse(BaseModel):
    """Summary of what the seed run created."""

    email: str
    user_id: str
    todos_created: int
    conversations_created: int
    postmarks_created: int
    editions_created: int
    platforms_linked: list[str]
    pro: bool
    notifications_created: int
    # Contract for harness clients: inject messages as these ids — never
    # re-derive the format client-side.
    platform_user_ids: dict[str, str]


class DevDeletedCounts(BaseModel):
    """How many rows teardown removed, per collection."""

    todos: int
    conversations: int
    projects: int
    user: int


class DeleteDevUserResponse(BaseModel):
    """Summary of the user + owned data removed during teardown."""

    email: str
    user_id: str
    deleted: DevDeletedCounts


class RunDevAgentRequest(BaseModel):
    """Run the executor or one subagent directly, skipping the comms agent."""

    email: str = Field(min_length=3, max_length=320, description="Dev user to run as")
    task: str = Field(
        min_length=1,
        max_length=20000,
        description="Task text; sim-mode directives ([[tool:...]], [[say:...]]) work here",
    )
    conversation_id: str | None = Field(
        default=None,
        max_length=100,
        description="Pass the same id across calls to keep the agent's thread state",
    )
    model: str | None = Field(
        default=None,
        max_length=100,
        description="DEV_MODEL_OPTIONS key (e.g. custom, minimax-m3). Unset = DEV_DEFAULT_MODEL.",
    )


class DevBriefingRunResponse(BaseModel):
    """How a dev-triggered briefing run ended."""

    user_id: str
    kind: BriefingKind
    outcome: BriefingRunOutcome


class DevRunUsage(BaseModel):
    """Token usage, USD cost, and model-call count recorded for a dev agent run."""

    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    llm_calls: int = 0


class DevToolCall(BaseModel):
    """Concise trace of one tool call executed during a dev agent run."""

    name: str
    args_preview: str = ""
    failed: bool = False
    duration_ms: float | None = None


class DevToolTimingSummary(BaseModel):
    """Aggregated wall timing for one tool name during a dev agent run."""

    calls: int = 0
    total_ms: float = 0.0
    max_ms: float = 0.0
    errors: int = 0


class DevRunTimings(BaseModel):
    """End-to-end execution timing breakdown recorded for a dev agent run."""

    total_ms: float = 0.0
    prep_ms: float = 0.0
    llm_ms: float = 0.0
    llm_calls: int = 0
    first_llm_ttft_ms: float | None = None
    tool_ms: float = 0.0
    tool_calls: int = 0
    sandbox_acquire_ms: float = 0.0
    by_tool: dict[str, DevToolTimingSummary] = Field(default_factory=dict)


class DevAgentRunResponse(BaseModel):
    """Outcome of a direct agent run."""

    user_id: str
    conversation_id: str
    thread_id: str
    agent: str
    message: str
    converged: bool = True
    """False when the agent stopped making progress instead of reaching an answer.

    Not reaching a conclusion is an agent outcome, not a server fault, so it is
    reported in the response rather than raised as a 500. A caller that treats
    every 500 as infrastructure would otherwise exclude these from its accuracy
    and quietly flatter the agent.
    """
    usage: DevRunUsage | None = None
    timings: DevRunTimings | None = None
    tool_calls: list[DevToolCall] = Field(default_factory=list)


class PersonaSignInRequest(BaseModel):
    """The phone to sign in, and whether to wipe the person first."""

    phone: PhoneIdentity
    start_over: bool = Field(default=False, description="Delete the person and make them again")


class PretendProduct(BaseModel):
    """A plan as the pretend App Store prices it."""

    id: str
    display_price: str = Field(description="As the store writes it, with its symbol")
    price: float
    currency: str


class PretendPurchaseRequest(BaseModel):
    """What the phone hands the store: the prepared purchase, unchanged."""

    product_id: str
    account_token: UUID


class PretendPurchase(BaseModel):
    """A purchase as the phone's store reports it."""

    id: str
    signed: str = Field(description="The transaction the pretend store signed (JWS)")
