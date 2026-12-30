from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

from typing_extensions import TypedDict

from app.constants.agents import OUTCOMES_EXPLAINED
from app.constants.browser import BrowserTool
from app.constants.chat import ConversationSource
from app.constants.general import RUN_ENDING_TOOLS


class LLMProviderName(StrEnum):
    """Logical provider names, keying the catalog in app/constants/providers.py.

    Also the value of the provider configurable that picks a lane per request.
    """

    GEMINI = "gemini"
    OPENROUTER = "openrouter"
    CUSTOM = "custom"
    OPENAI = "openai"
    # Keyless local lane. The store credential or an explicitly-set
    # OLLAMA_BASE_URL picks the endpoint at load time; nothing keys off the name
    # beyond registration.
    OLLAMA = "ollama"
    # Workers AI's OpenAI-compatible API. Takes every role only when listed in OVERRIDE_PROVIDERS.
    CLOUDFLARE = "cloudflare"


class LLMProviderKey(StrEnum):
    """Lazy-loader registry keys.

    Single source of truth for the @lazy_provider names and the lookup in
    _get_available_providers.
    """

    GEMINI = "gemini_llm"
    OPENROUTER = "openrouter_llm"
    CUSTOM = "custom_llm"
    OPENAI = "openai_llm"
    OLLAMA = "ollama_llm"
    CLOUDFLARE = "cloudflare_llm"


class BackgroundCostChannel(StrEnum):
    """The channel a metered call books under when no user surface started it (resolve_channel)."""

    WORKFLOW = "workflow"
    #: A tracked todo GAIA works on by itself, in the todo's own chat.
    TODO = "todo"
    SYSTEM = "system"


#: The surface a metered call books under: a user surface, or a background channel.
CostChannel = ConversationSource | BackgroundCostChannel

#: Channels no person typed into. Their charged calls are work done on a user's behalf, so they
#: never count as the user being active (usage heatmap, percentile badge).
UNATTENDED_CHANNELS: Final[tuple[str, ...]] = (
    *(channel.value for channel in BackgroundCostChannel),
    ConversationSource.WORKFLOW_SYSTEM.value,
    ConversationSource.BACKGROUND.value,
)


class ModelUse(StrEnum):
    """What a one-shot model call is for; resolve_model maps it to a provider, model and routing."""

    #: Every small auxiliary one-shot: titles, follow-ups, structured helpers, the browser writer.
    HELPER = "helper"
    #: The HIL approval judge, which runs on its own model (see HIL_JUDGE_MODEL_NAME).
    JUDGE = "judge"
    #: The memory pipeline's own provider (see MEMORY_MODEL_NAME).
    MEMORY = "memory"
    #: Every image -> text call (see VISION_MODEL_NAME).
    VISION = "vision"


class ReasoningLevel(StrEnum):
    """How much a one-shot call wants the model to think, independent of any provider's wire shape."""

    #: No reasoning at all.
    OFF = "off"
    #: The provider's cheapest non-zero effort.
    LIGHT = "light"


class DevLLMApi(StrEnum):
    """Which OpenAI-compatible API the custom dev endpoint (DEV_LLM_*) is called through."""

    CHAT_COMPLETIONS = "chat_completions"
    RESPONSES = "responses"


#: OpenRouter's reasoning efforts, the values its request's reasoning.effort accepts.
OpenRouterEffort = Literal["xhigh", "high", "medium", "low", "minimal", "none"]


class OpenRouterReasoning(TypedDict):
    """OpenRouter's reasoning request object, as GAIA sends it: an effort and nothing else.

    ChatOpenRouter declares its reasoning field dict[str, Any]; this is the part
    of that free-form object GAIA writes.
    """

    effort: OpenRouterEffort


class OpenRouterProviderRouting(TypedDict):
    """OpenRouter's provider-routing block, as GAIA sends it: a hard only-these pin."""

    only: list[str]


class OpenRouterModelKwargs(TypedDict):
    """The model_kwargs payload carrying a provider-routing block."""

    provider: OpenRouterProviderRouting


@dataclass(frozen=True, slots=True)
class DevModelOption:
    """One entry of the DEV-ONLY model menu (DEV_MODEL_OPTIONS below).

    A frozen dataclass: a fixed in-process record, read by attribute, that
    crosses no validation boundary.
    """

    #: Keyed like LLM_MODEL_PROFILES; the enum stops the menu
    #: naming a lane the client cannot resolve.
    provider: LLMProviderName
    #: None = pin no model; the client's own default serves the request.
    model: str | None
    reasoning: bool
    #: Optional explicit effort when reasoning=True; None falls back to the role default.
    reasoning_effort: OpenRouterEffort | None = None


class LaneConfig(TypedDict):
    """A ModelLane's JSON-safe form, stored on configurable[LANE_FIELD_ID].

    Here, not beside ModelLane, so AgentConfigurable (a leaf module) can
    declare the key without importing the LLM client.
    """

    provider: LLMProviderName
    model: str | None
    reasoning: OpenRouterReasoning | None
    provider_pin: OpenRouterModelKwargs | None
    # Derived from model on every read; still written so an older worker can read the lane.
    max_input_tokens: int


# LangChain's field-resolution keys, written at TWO definition sites (Gemini's
# ConfigurableField and OpenRouter's) and produced at a third (ModelLane.binding_keys);
# nothing enforced they agreed, which is how the Gemini/OpenRouter model ids got SWAPPED.
MODEL_FIELD_ID = "model"
PROVIDER_FIELD_ID = "provider"
REASONING_FIELD_ID = "reasoning"
MODEL_KWARGS_FIELD_ID = "model_kwargs"

# The configurable key the whole resolved ModelLane rides under.
LANE_FIELD_ID = "lane"

GEMINI_PROVIDER = "gemini"
OPENROUTER_PROVIDER = "openrouter"
OPENAI_PROVIDER = "openai"

DEFAULT_LLM_PROVIDER = OPENROUTER_PROVIDER

# The response_metadata key for the upstream that actually served an OpenRouter
# call ("Baidu", "StreamLake", ...), unlike model_provider (LangChain-owned,
# stamped with the aggregator's own name). Set by openrouter_provider_name_patch.
PROVIDER_NAME_METADATA_KEY = "provider_name"
# Whether an OpenRouter call ran on our own provider key (BYOK): then its cost is only
# OpenRouter's fee and the upstream bills cost_details.upstream_inference_cost. The usage
# key, and the response_metadata key openrouter_provider_name_patch copies it to.
OPENROUTER_BYOK_KEY = "is_byok"
# The response_metadata flag on a reply code writes in place of a model call (the
# budget wall, a browser run's stop); the accounting middleware meters nothing for it.
STOP_ANSWER_METADATA_KEY = "stop_answer"
# The response_metadata flag on the step a run opens with, which code writes to load what the
# run was handed: no model call to meter, and no work of the run's own.
OPENING_STEP_METADATA_KEY = "opening_step"
# The response_metadata keys marking a reply a fallback provider served, and the
# model it served: read by the SSE downgrade notice and priced by accounting.
FELL_BACK_METADATA_KEY = "gaia_fell_back"
FALLBACK_MODEL_METADATA_KEY = "gaia_fallback_model"

# How often DeltaChannel writes a full snapshot (every Nth update); between
# snapshots only deltas persist, so storage grows ~O(N) instead of O(N²). Lower =
# more storage but faster reconstruction; higher = less storage, deeper replay.
MESSAGES_SNAPSHOT_FREQUENCY = 50

# Capped tiers (comms, workflow authoring, scout learns) end at their limit; a run the
# subagent runner drives continues past it, one segment at a time, while it makes progress.
AGENT_RECURSION_LIMIT = 40  # Comms; a provider subagent's segment
# The executor runs long multi-step tool loops across several integrations. Both the
# graph runtime limit and the accounting middleware's denominator read this.
EXECUTOR_SEGMENT_STEPS = 100
# Spawned subagents run sweep slices (fetch, mine, read, report).
SPAWN_SEGMENT_STEPS = 30
# The workflow authoring subagent only discovers integrations/triggers then emits
# JSON, never executes, so a handful of discovery calls is plenty. On hitting the
# limit the runner forces a final answer instead of crashing ("stop wandering").
WORKFLOW_SUBAGENT_RECURSION_LIMIT = 20
# Emit a ``recursion_high_water_mark`` wide event when a run uses ≥80% of
# its limit so we can tune the cap from real traffic.
RECURSION_HWM_FRACTION = 0.80
# Remaining supersteps (this fraction of a capped run's limit, floored) at which acall_model
# starts showing the wrap-up notice, so the model answers before GraphRecursionError.
# Never shown to a segmented run, whose limit is not its end.
RECURSION_WRAPUP_REMAINING_FRACTION = 0.2
RECURSION_WRAPUP_MIN_STEPS = 6
# Consecutive segments with no progress (loop_guard's progress stamp) before a
# segmented run winds down with one tool-less report call and ends stalled.
NO_PROGRESS_SEGMENTS = 2
# What a stalled run's report call is told: its tools are gone, so it reports.
NO_PROGRESS_WRAPUP_NOTICE = (
    "[System notice: this run has stopped making progress and its tools are gone. "
    "Report what you finished, what is left, and what you kept repeating.]"
)

# Tool results that prove no work happened: discovery-only or failed calls.
# finish_task and ask_user are how a run ends, not work it did: counting them would
# let a run that only declared itself finished pass for one that did something.
COMPLETION_NON_WORK_TOOLS = frozenset({"retrieve_tools", *RUN_ENDING_TOOLS})
# What a reply with nothing in it is stored as.
EMPTY_MODEL_REPLY = "Empty response from model."

# Why a finish_task sharing its step is refused: its result was written before theirs were known.
FINISH_BESIDE_OTHER_CALLS = (
    "finish_task was called beside calls that answer something, so its result cannot rest on "
    "theirs. They ran: read what they returned, then call finish_task alone"
)
FINISH_BESIDE_FAILED = (
    "{tool}, called beside finish_task, failed. Read why, put it right or say so, then finish"
)
FINISH_BESIDE_GATED = (
    "{tool} ran, but it can need the user's approval, so a result written before its answer may "
    "say the wrong thing. Read what it returned, then call finish_task alone"
)
FINISH_BESIDE_HELD_BACK = (
    "{tool}, called beside finish_task, has not run: its answer says whether it waits for the "
    "user, was declined or could not be checked. Say where it stands, then finish"
)
# Joined to a result written in the same step as the run's last actions.
FINISH_BESIDE_RETURNED = "\n\nWhat the last actions returned:\n{results}"
# What one action's answer may add to that result: enough for its ids, links, and bounded lists.
FINISH_ACTION_RESULT_MAX_CHARS = 3_500
# Tools a run calls for what they return, though they can also change something.
TOOLS_RUN_FOR_THEIR_OUTPUT = frozenset(
    {
        "activate_integration",
        "bash",
        "browser_open",
        "browser_python",
        "browser_submit",
        "deep_research",
        "run_on_device",
        "spawn_subagent",
    }
)
# The run's own list of steps: its answers tell the user nothing.
STEP_LIST_TOOLS = frozenset({"plan_tasks", "update_tasks"})
# What the executor is told when the finish gate refuses its stop; {problem} names why.
# Never bounded by a count: a run that keeps trying is stopped by the loop guard's signals.
FINISH_GATE_REFUSAL = (
    "Not finished: {problem}. Every part of the task must actually be done and "
    "confirmed with tools, not assumed. Nothing runs after your reply ends, so never "
    "tell the user you are still working or that more results are coming: do the "
    "remaining work now with tools, or mark what cannot be done cancelled, then finish "
    "with finish_task: your complete final result and its outcome, backed by this "
    f"run's tool calls. {OUTCOMES_EXPLAINED} When the run needs something only the user can "
    "give, call ask_user instead."
)
# A plain-text stop that PROMISES future work is never valid: the run is over the
# moment the reply ends, so "hang tight" is a lie. Lowercase substrings matched
# against the final reply; each entry must be an unambiguous forward commitment.
COMPLETION_PROMISE_MARKERS: tuple[str, ...] = (
    "hang tight",
    "still digging",
    "still working on",
    "still fetching",
    "still searching",
    "still looking",
    "keep digging",
    "keep looking",
    "give me a moment",
    "give me a sec",
    "one moment while",
    "bear with me",
    "stay tuned",
    "i'll get back to you",
    "will get back to you",
    "i'll keep you posted",
    "keep you posted",
    "i'll follow up",
    "will follow up shortly",
    "check back soon",
    "coming right up",
    "working on it now",
    "in the background",
)

#: The most failing fields an invalid-arguments error names, and the longest line it writes for one.
INVALID_ARGUMENTS_MAX_FIELDS = 10
INVALID_ARGUMENTS_MAX_LINE_CHARS = 200

# Per-tool-call timeout: a hung integration call previously hung the entire run
# forever (no timeout existed at any dispatch layer). Orchestration tools that
# legitimately run for minutes are exempt — they own their lifecycle management.
TOOL_EXECUTION_TIMEOUT_SECONDS = 120
TOOL_TIMEOUT_EXEMPT_TOOLS = frozenset(
    {
        "call_executor",
        "cancel_executor",
        "spawn_subagent",
        "deep_research",
        *BrowserTool,
        # bash carries its own deadline down (the e2b server-side command timeout,
        # capped at BASH_MAX_TIMEOUT_SECONDS); bounding it here capped every command
        # at 120s while the tool advertised 300 and killed code-mode execute() calls.
        "bash",
    }
)
# How much longer the tool node waits than the bound closer to the tool: it must
# expire strictly after dispatch_tool's inner bound, else the outer deadline wins
# and the model only ever sees the node's generic timeout text.
TOOL_TIMEOUT_BACKSTOP_BUFFER_SECONDS = 15

# Run-metadata key carrying each call's label so TTFT callbacks can attribute a
# sample: one turn's callback list is shared by the comms call and its title,
# follow-up and memory side calls, which the run-level agent name cannot separate.
LLM_LABEL_METADATA_KEY: Final = "llm_label"
# Run-metadata key ainvoke_llm sets on every call it makes: whether it is an agent graph's own
# step, which is charged to the user's allowance, or a helper's, which never is.
LLM_AGENT_STEP_METADATA_KEY: Final = "llm_agent_step"
#: The llm_calls agent_name of a history summary, so its spend and duration can be read apart.
HISTORY_FOLD_LABEL: Final = "history_fold"

# Attempts for the model-level transient-error retry before the caller falls back
# to the default model (see with_llm_retry in app/agents/llm/client.py).
LLM_RETRY_MAX_ATTEMPTS = 3

# OpenAI's error type on every quota 429 (spend limit, unpaid plan); a short-lived 429 carries another.
OPENAI_QUOTA_ERROR_TYPE: Final = "insufficient_quota"

# Auxiliary one-shots route on their own sticky session: sharing the
# conversation's key re-pinned its provider from a background call (measured).
AUX_SESSION_SUFFIX = "-aux"

# Total wall-clock ceiling for one ainvoke_llm call, backstopping a provider that accepts
# the connection and never answers. Sized for the slowest legitimate caller, not a per-caller
# budget: pass a tighter value on a user-blocking path, or timeout=None to opt out entirely.
LLM_INVOKE_TIMEOUT_SECONDS = 300

# Follow-up suggestions are of use only while their reply is still being read. In 21 days of
# production calls the median took 2.5 s, p99 9.7 s and none over 30 s.
FOLLOW_UP_ACTIONS_TIMEOUT_SECONDS = 20

# Longest a streaming model call may go before its first chunk. Healthy TTFT is p50 ~2 s,
# p90 ~5 s; no Workers AI call in 3 days took over 60 s, 11 of 12,575 took 30-60 s.
LLM_FIRST_CHUNK_DEADLINE_SECONDS = 45
# Longest silence between two chunks of one streaming reply; a healthy high-effort
# reply's longest measured gap was 24 s (see DEV_LLM_READ_TIMEOUT_SECONDS).
LLM_CHUNK_IDLE_DEADLINE_SECONDS = 60
# Longest an unstreamed call may take to answer, whole. The slowest of 11,360 real answers in 30
# days took 123 s (24,000 tokens); the 7 past 180 s were hung calls, one of them for 54 tokens.
# Half the ceiling above, so a second attempt still fits.
LLM_REPLY_DEADLINE_SECONDS = 150

# Near-deterministic default for every LLM call; creative tasks opt into more
# variation via resolve_model(temperature=...).
DEFAULT_LLM_TEMPERATURE = 0.1

# Context window of the default model, in input tokens; update whenever
# DEFAULT_MODEL_NAME changes. Summarization and compaction measure a run against
# it capped at the run's model price tier (model_pricing.input_token_budget).
DEFAULT_MAX_TOKENS = 1_000_000
# Changing the default model is high blast radius: update DEFAULT_MAX_TOKENS
# (else fractional-token middleware fails to build) and add a MODEL_PRICING entry.
# Text-only default for every tier: image tool results are captioned, not shown.
DEFAULT_MODEL_NAME = "openai/gpt-6-luna"
# The HIL intent judge runs here, not AUX_MODEL_NAME: accuracy and tail latency
# beat sharing the graph lane's cache. The eval (50 scenarios, real LLMs) put
# this at 42/50 in 1.9s p95 vs the default's 40/50 in 20s p95. Changing re-runs it.
HIL_JUDGE_MODEL_NAME = "google/gemini-3.5-flash-lite"
# OpenRouter `models`-array fallback for the judge only: tried in order on
# rate limits, downtime, and moderation refusals — never on verdicts. The
# fallback's bias is fail-safe (it over-asks rather than over-approves).
HIL_JUDGE_FALLBACK_MODEL_NAMES: tuple[str, ...] = (DEFAULT_MODEL_NAME,)
# Stand-in when a call names no model id. It has no price, so its appearance is an
# alertable bug, not a benign default: the ledger records it as unpriced, with an error.
UNKNOWN_MODEL_NAME = "unknown"
# No explicit routing: OpenRouter's default + session_id sticky measured BEST
# (82.2%) vs. a first-party `only` pin (64-66%). Same id as the graph on its own
# sticky sessions ("-aux") — a separate model id here couldn't cache TOOL requests.
AUX_MODEL_NAME = DEFAULT_MODEL_NAME

# The OpenRouter chat models GAIA runs, mapped to whether images survive in their
# TOOL results (vetted live by tests/model_onboarding). Add a model here (with its
# MODEL_PRICING entry) and nowhere else; False routes tool media through the caption fallback.
OPENROUTER_MODEL_TOOL_IMAGE_SUPPORT: dict[str, bool] = {
    DEFAULT_MODEL_NAME: False,
}
# Provider routing belongs to the model it was chosen for: a pin naming providers that
# do not serve a model fails every call to it. A model absent here gets no provider block.
OPENROUTER_PROVIDER_ROUTING: dict[str, OpenRouterModelKwargs] = {
    "minimax/minimax-m3": {"provider": {"only": ["minimax"]}},
    "z-ai/glm-5.2": {"provider": {"only": ["z-ai"]}},
}
# Retained for the direct-Gemini lane, which is still selectable as a provider
# alternative and in the dev model menu — it is no longer the default.
DEFAULT_GEMINI_MODEL_NAME = "gemini-3.1-flash-lite"

# The model behind every memory-pipeline call. Deliberately a DIFFERENT provider:
# concurrent same-provider requests wipe each other's cached chains mid-read
# (measured: comms chain collapses to ~0 vs. ~99.5% held with Gemini).
MEMORY_MODEL_NAME = DEFAULT_GEMINI_MODEL_NAME

# The model behind every image -> text call. Deliberately NOT tied to
# DEFAULT_MODEL_NAME (may be text-only): a blind describer fails SILENTLY
# (describe_image degrades to None with nothing in the logs).
VISION_MODEL_NAME = DEFAULT_GEMINI_MODEL_NAME
# The same model through OpenRouter, for an instance with no direct Gemini key.
OPENROUTER_VISION_MODEL_NAME = "google/gemini-3.1-flash-lite"

# The keyless local lane's model when the operator configured none. Its key is a
# placeholder the OpenAI client requires and Ollama ignores.
OLLAMA_DEFAULT_MODEL_NAME = "llama3.2"
OLLAMA_PLACEHOLDER_API_KEY = "ollama"  # pragma: allowlist secret

# Image generation outside production, on the operator's OpenAI key. Production
# runs GAIA's own hosted generator instead (HOSTED_IMAGE_GENERATION_URL). OpenAI
# shuts gpt-image-2 down 2027-02-10 (successor: gpt-image-2.6-sunburst / -flare).
OPENAI_IMAGE_MODEL_NAME = "gpt-image-2"
# The ledger label an image generation books under (AIFeature.IMAGE_GENERATION).
IMAGE_GENERATION_LABEL = "image_generation"
# Voice-note transcription on the operator's OpenAI key; billed by the second of audio.
WHISPER_MODEL_NAME: Final = "whisper-1"
# The ledger label a transcription books under (AIFeature.VOICE_TRANSCRIPTION).
AUDIO_TRANSCRIPTION_LABEL = "audio_transcription"
OPENAI_IMAGE_SIZE: Final = "1024x1024"
# What the ledger names the hosted generator, whose Worker does not say which model it runs.
HOSTED_IMAGE_MODEL_NAME: Final = "hosted-image-worker"
HOSTED_IMAGE_GENERATION_URL = "https://generateimage.aryanranderiya1478.workers.dev/"
IMAGE_GENERATION_TIMEOUT_SECONDS = 1000

# GAIA_SIM_MODE (see app/agents/llm/client.py): every model factory resolves to
# the local scripted stub (tools/llm-stub) at this address. The model name is a
# marker the stub ignores; the key satisfies client construction only.
SIM_STUB_BASE_URL = "http://localhost:9797/api/v1"
SIM_STUB_API_KEY = "sk-stub-dev"  # pragma: allowlist secret
SIM_STUB_MODEL_NAME = "gaia-sim-stub"

# Vision fallback model on direct OpenAI (gpt-6-luna has no image input modality).
OPENAI_VISION_MODEL_NAME: Final = "gpt-5.6-luna"
# The executor's and subagents' model, direct on OpenAI; OpenRouter's DEFAULT_MODEL_NAME is
# the same model, so their fallback behaves alike.
OPENAI_AGENT_MODEL_NAME: Final = "gpt-6-luna"
# Comms' own lane, direct to OpenAI on every plan.
COMMS_MODEL_NAME = OPENAI_AGENT_MODEL_NAME
# Comms texts without thinking; a lane's reasoning key raises it per run.
COMMS_REASONING_EFFORT = "none"
OPENAI_MAX_OUTPUT_TOKENS = 16_000
# Reasoning tokens count against this cap; bounds runaway output loops (e.g. 64k).
OPENAI_AGENT_MAX_OUTPUT_TOKENS = 24_000
# The Responses include that returns reasoning encrypted, replayable with store off.
OPENAI_ENCRYPTED_REASONING = "reasoning.encrypted_content"
# create_artifact's own lane, direct to OpenAI: no reasoning keeps the first component on
# screen in about 2.6 s (prototype bench, .agents/plans/artifacts-openui.md).
ARTIFACT_MODEL_NAME: Final = "gpt-6-luna"
ARTIFACT_REASONING_EFFORT: Final = "none"
# The first GPT version that caches at the breakpoints a request marks; an older one rejects
# the field with a 400 (gpt-5.5, 5.4, 5.2, 4.1 and 4o, probed live 2026-12-23).
OPENAI_BREAKPOINT_MIN_VERSION: Final = (5, 6)
# OpenAI rejects a longer prompt_cache_key with a 400 (string_above_max_length).
OPENAI_PROMPT_CACHE_KEY_MAX_CHARS = 64
# OpenCode's gateway 400s (MissingSessionID) a request without this header: it routes by session.
OPENCODE_HOST = "opencode.ai"
OPENCODE_SESSION_HEADER = "x-opencode-session"

# Per-plan model policy (hardcoded; not user-selectable). Both tiers run the SAME
# model today, so the pro monthly-budget degrade in resolve_lane has nothing to
# degrade to — kept so re-pointing PAID_MODEL_NAME makes that guard bite again.
PAID_MODEL_PROVIDER = OPENAI_PROVIDER
PAID_MODEL_NAME = OPENAI_AGENT_MODEL_NAME

#: Cloudflare Workers AI. The 1M-token window equals DEFAULT_MAX_TOKENS; the model takes
#: images, tools and reasoning_effort none|low|high|max (developers.cloudflare.com/workers-ai).
CLOUDFLARE_MODEL_NAME = "@cf/deepseek-ai/deepseek-v4.1-flash-1017"
CLOUDFLARE_AI_API_URL = "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"
#: One effort for every chat role, comms included: comms ran at "none" on OpenAI, and the
#: model's own default ("high") would stall voice and chat replies.
CLOUDFLARE_REASONING_EFFORT = "low"
CLOUDFLARE_MAX_OUTPUT_TOKENS = 64_000

OPENAI_API_URL = "https://api.openai.com/v1"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1"
# Which OpenRouter models accept image input, straight from the live catalog's
# architecture.input_modalities — vision support needs no per-model curation
# here (see app/agents/llm/model_catalog.py for the cache).
OPENROUTER_MODELS_URL = f"{OPENROUTER_API_URL}/models"
OPENROUTER_MODEL_CATALOG_TTL_SECONDS = 3600
OPENROUTER_MODEL_CATALOG_TIMEOUT_SECONDS = 10
# How long a failed catalog refresh is remembered: the catalog is consulted on
# the pre-model hook, so without a backoff an OpenRouter outage would cost every
# model call a full fetch timeout.
OPENROUTER_MODEL_CATALOG_RETRY_SECONDS = 300

# GLM 5.2's first-party (z-ai) lane exposes a 1M-token window and a 131k output
# ceiling; capping at 64k leaves ample headroom given compaction at 0.40 and
# summary at 0.60 of the window.
OPENROUTER_MAX_OUTPUT_TOKENS = 64_000

# Output cap for one-shot helper calls. OpenRouter reserves credit against
# max_tokens per call, so a 200-token title 402'd against the full 64k
# reservation; 8k is ~10x the largest observed helper output.
HELPER_MAX_OUTPUT_TOKENS = 8_000

# Default reasoning effort for the executor and subagents, passed to the native
# `reasoning` field of ChatOpenAIDirect and ChatOpenRouter.
AGENT_REASONING: OpenRouterReasoning = {"effort": "medium"}
# Interactive executor chat turns run at low effort to cut reasoning spend and latency
# with zero inter-turn prompt-cache busts (isolated workflows and tracked todos stay on medium).
LOW_AGENT_REASONING: OpenRouterReasoning = {"effort": "low"}
# Its own constant so raising it doesn't move the executor's default. It sat at
# "low" while free comms inherited "medium" — a paying user's agent thought LESS
# than a free user's; paid comms must never be thinner than free.
PAID_COMMS_REASONING: OpenRouterReasoning = {"effort": "medium"}


# OFF is "none": deepseek-v4-flash reasoned at "minimal" and "low", and at
# enabled=False too (111-167 tokens on a short prompt, its 8000 cap on a part
# judgement); "none" measured 0. tests/model_onboarding/test_reasoning_off.py.
OPENROUTER_REASONING_EFFORT: Final[dict[ReasoningLevel, Literal["none", "minimal"]]] = {
    ReasoningLevel.OFF: "none",
    ReasoningLevel.LIGHT: "minimal",
}
# OpenAI's own efforts, for the reasoning_effort (chat completions) and
# reasoning.effort (Responses) fields. LIGHT is "low": gpt-6-luna rejects
# "minimal" on both APIs, and every OpenAI reasoning model accepts "low".
OPENAI_REASONING_EFFORT: Final[dict[ReasoningLevel, Literal["none", "low"]]] = {
    ReasoningLevel.OFF: "none",
    ReasoningLevel.LIGHT: "low",
}
# A custom-lane call that names no level: gpt-6-luna's own default is "medium",
# which took memory extraction from a 15 s median to 50 s and a chat turn from 5 s to 31 s.
DEV_LLM_DEFAULT_REASONING: Final = ReasoningLevel.LIGHT

# Output cap for the env-defined custom dev provider, well under the model's
# 65,536 ceiling: these cheap lanes RESERVE max_tokens per request, so a 64k cap
# 402'd as soon as balance dipped, while a 256-token probe still succeeded.
DEV_LLM_MAX_OUTPUT_TOKENS = 16_000

# Longest silence one custom-lane reply may keep: the SDK default (600 s) let one
# stalled gpt-6-luna reply eat LLM_INVOKE_TIMEOUT_SECONDS. Every retry attempt fits
# in that budget; a healthy high-effort reply's longest measured gap was 24 s.
DEV_LLM_READ_TIMEOUT_SECONDS = 90
DEV_LLM_CONNECT_TIMEOUT_SECONDS = 10

# Discounted DEV_LLM_* lanes sit behind Cloudflare, which 403s (error 1010)
# programmatic user agents; a browser UA sent as a default header passes.
DEV_LLM_BROWSER_HEADERS: Final[dict[str, str]] = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}

# OpenRouter app attribution, sent as HTTP-Referer/X-Title/X-OpenRouter-Categories.
# Development sends a fixed synthetic referer since a localhost FRONTEND_URL
# lands in the dashboard's "unknown app" bucket.
OPENROUTER_APP_TITLE = "GAIA"
OPENROUTER_DEV_APP_URL = "https://dev.heygaia.io"
OPENROUTER_DEV_APP_TITLE = "GAIA (dev)"
OPENROUTER_APP_CATEGORIES = ["personal-agent", "general-chat"]

# The dev menu key of the env-defined custom endpoint. DEV_DEFAULT_MODEL set to
# it, in development, sends every LLM call there (see app/agents/llm/dev_lane.py).
DEV_CUSTOM_MODEL_OPTION = "custom"

# DEV-ONLY model menu: the dev chat-header selector sends a stable id per role
# and the backend pins the matching model. Gemini models route direct and ignore
# model_kwargs/reasoning. Never used in production.
DEV_MODEL_OPTIONS: dict[str, DevModelOption] = {
    "minimax-m3": DevModelOption(
        provider=LLMProviderName.OPENROUTER,
        model="minimax/minimax-m3",
        reasoning=True,
    ),
    "glm-5.2": DevModelOption(
        provider=LLMProviderName.OPENROUTER,
        model="z-ai/glm-5.2",
        reasoning=True,
    ),
    "gemini-3.5-flash": DevModelOption(
        provider=LLMProviderName.OPENROUTER,
        model="google/gemini-3.5-flash",
        reasoning=False,
    ),
    "deepseek-v4": DevModelOption(
        provider=LLMProviderName.OPENROUTER,
        model="deepseek/deepseek-v4-pro",
        reasoning=False,
    ),
    "deepseek-v4-flash": DevModelOption(
        # Pinned snapshot — same id also served by the cheap OpenRouter-compatible
        # lanes (e.g. Nous Research), so the custom endpoint below can run the
        # identical model for A/B-ing routes.
        provider=LLMProviderName.OPENROUTER,
        model="deepseek/deepseek-v4-flash-0731",
        reasoning=False,
    ),
    DEV_CUSTOM_MODEL_OPTION: DevModelOption(
        # The env-defined endpoint (DEV_LLM_* settings). `model` None = don't pin
        # one here; the client's own default (DEV_LLM_MODEL) serves the request.
        provider=LLMProviderName.CUSTOM,
        model=None,
        reasoning=False,
    ),
    DEFAULT_GEMINI_MODEL_NAME: DevModelOption(
        provider=LLMProviderName.GEMINI,
        model=DEFAULT_GEMINI_MODEL_NAME,
        reasoning=False,
    ),
    "gpt-6-luna-high": DevModelOption(
        provider=LLMProviderName.OPENAI,
        model="gpt-6-luna",
        reasoning=True,
        reasoning_effort="high",
    ),
    "gpt-6.2-sol": DevModelOption(
        provider=LLMProviderName.OPENAI,
        model="gpt-6.2-sol",
        reasoning=True,
        reasoning_effort="medium",
    ),
    "gpt-6.2-sol-high": DevModelOption(
        provider=LLMProviderName.OPENAI,
        model="gpt-6.2-sol",
        reasoning=True,
        reasoning_effort="high",
    ),
    "gpt-6.2-sol-xhigh": DevModelOption(
        provider=LLMProviderName.OPENAI,
        model="gpt-6.2-sol",
        reasoning=True,
        reasoning_effort="xhigh",
    ),
    "gpt-6.3-astra": DevModelOption(
        provider=LLMProviderName.OPENAI,
        model="gpt-6.3-astra",
        reasoning=True,
        reasoning_effort="medium",
    ),
    "gpt-6.3-astra-high": DevModelOption(
        provider=LLMProviderName.OPENAI,
        model="gpt-6.3-astra",
        reasoning=True,
        reasoning_effort="high",
    ),
    "gpt-6.3-astra-xhigh": DevModelOption(
        provider=LLMProviderName.OPENAI,
        model="gpt-6.3-astra",
        reasoning=True,
        reasoning_effort="xhigh",
    ),
}

# --- Tier cost enforcement (free = usage walls, pro = abuse guards) --------------
# Hard ceiling on TOTAL tokens (comms + executor + every subagent) before the
# accounting middleware stops a request; pro is set high enough that only a runaway loop trips it.
FREE_PER_REQUEST_TOKEN_CEILING = 300_000  # TUNE
PRO_PER_REQUEST_TOKEN_CEILING = 5_000_000  # TUNE

# Rolling daily USD cost budget. Free: reaching it blocks ALL chat until reset.
# Pro: an abuse-level burst guard only. Auxiliary background spend (memory,
# onboarding, workflow generation) is metered separately and never charged here.
FREE_DAILY_COST_BUDGET_USD = 0.05  # TUNE
PRO_DAILY_COST_BUDGET_USD = 5.00  # TUNE — abuse guard, not a usage limit

# When remaining daily budget headroom drops to this fraction (0.2 = 80% spent),
# the accounting middleware injects a one-time wrap-up notice, before
# is_daily_budget_exhausted kills the run mid-flight with no answer.
BUDGET_WRAPUP_REMAINING_FRACTION = 0.2

# Rolling monthly USD cost budget for pro: the ECONOMIC guard, ~1x the
# subscription price. Reaching it pauses chat, bots, workflow runs and tracked
# todos until the month resets, the same wall as the daily budget.
PRO_MONTHLY_COST_BUDGET_USD = 25.00  # TUNE
# The one-time heads-up fires here; mirrors USAGE_WARN_THRESHOLD (libs/shared/ts/src/constants/usage.ts),
# where the usage page turns amber.
PRO_MONTHLY_BUDGET_HEADS_UP_FRACTION = 0.75

# TTLs for the budget Redis keys: sized just past their window so keys expire
# on their own (26h > 24h day, 32d > 31d month) even with clock skew.
DAILY_BUDGET_TTL_SECONDS = 26 * 60 * 60
MONTHLY_BUDGET_TTL_SECONDS = 32 * 24 * 60 * 60
# TTL for the per-request aggregate token counter (a single request never runs
# this long; the key just needs to outlive the longest legitimate run).
REQUEST_TOKEN_COUNTER_TTL_SECONDS = 30 * 60

# --- Tool-loop guardrails (LoopGuardMiddleware) ---------------------------------
# "Identical" = same tool+args; "same_tool" = any failure of that tool. WARN appends an
# in-band nudge; STOP skips the call (failure stops in background runs only).
LOOP_GUARD_WARN_IDENTICAL = 2
LOOP_GUARD_WARN_SAME_TOOL = 3
LOOP_GUARD_STOP_IDENTICAL = 5
LOOP_GUARD_STOP_SAME_TOOL = 8
# "Repeat" counts identical calls issued this run, consecutive or not, regardless of
# success or failure: a successful call whose result won't change is as much a loop
# as a failing one (the failure counters above only see failed calls).
LOOP_GUARD_WARN_REPEAT = 3
LOOP_GUARD_STOP_REPEAT = 6
# The middleware is a per-process singleton, so counters are keyed by the run
# (thread_id + root_request_id) and bounded to the most recent N runs (LRU) to keep
# memory flat.
LOOP_GUARD_MAX_TRACKED_RUNS = 512
# The additional_kwargs flag the loop guard stamps on a tool result that moved its run
# forward: its call and its result are both new to the run.
LOOP_GUARD_PROGRESS_KWARG = "loop_guard_progress"
# The additional_kwargs key the loop guard stamps on a result it warned or blocked as
# stuck; its value is the StallSignal a stalled run reports.
LOOP_GUARD_SIGNAL_KWARG = "loop_guard_signal"
# The additional_kwargs flag on a pointer stub that carries no result content of its
# own; outcome review must not count it as successful work or reuse it as a saved result.
LOOP_GUARD_POINTER_KWARG = "loop_guard_pointer"
# Times one (tool, result) may come back for different arguments before the guard stamps
# the result SAME_RESULT: paging that returns nothing new.
LOOP_GUARD_SAME_RESULT_SIGNAL = 3
# The workspace tools. Their outputs are already capped (the bash output limiter, read
# pagination, query_json/grep), so compaction leaves them alone; the files they read
# change under the run, so the loop guard never answers one from an earlier result.
CODING_TOOL_NAMES = frozenset({"bash", "read", "write", "edit", "query_json", "grep"})
# Reads of what the run itself changes, never answered from an earlier result: its
# workspace files, and its own call record.
LOOP_GUARD_FRESH_READS = CODING_TOOL_NAMES | frozenset({"read_run_record"})
# What a repeated read-only call is answered with, after the result its first call saved.
LOOP_GUARD_REUSED_NOTE = (
    "[Loop guard: this exact read already ran earlier in this run; this is its saved "
    "result, not run again. Work from it instead of fetching it again.]"
)
# A non-folded repeat at/after this count is answered with an unchanged stub
# instead of re-running: its saved result is still in context above.
LOOP_GUARD_REUSE_REPEAT = 2
LOOP_GUARD_UNCHANGED_NOTE = (
    "[Loop guard: this exact call already ran earlier in this run and nothing has "
    "written to it since; its result is above — work from that instead of fetching it again.]"
)
LOOP_GUARD_ACTIVATION_REUSED_NOTE = (
    "[Loop guard: this integration is already active in this run and its tools are still "
    "loaded — use them instead of activating it again.]"
)
# A segment whose last turns form one short cycle (period up to MAX_PERIOD turns, seen
# REPEATS times running) is stuck: A,B,A,B,A,B, or a refused finish tried three times.
LOOP_GUARD_CYCLE_MAX_PERIOD = 3
LOOP_GUARD_CYCLE_REPEATS = 3
