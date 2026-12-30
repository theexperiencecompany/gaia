"""Deterministic, zero-LLM-cost, sticky-per-run difficulty routing for the executor.

Runs once at executor run start (never mid-thread, which would bust OpenAI prompt
caching). Short, unambiguous single-app everyday CRUD and reads run with zero
reasoning on the cheap direct OpenAI lane, other everyday assistant turns stay on
low effort, structured analytical, verification, and multi-step research tasks bump
to medium effort on the same cheap model, and high-confidence frontier turns
escalate to high reasoning effort on the same cheap OpenAI model.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import PurePosixPath
import re
from typing import Final, cast

from langchain_core.messages import AnyMessage, HumanMessage

from app.agents.llm.dev_lane import dev_default_option
from app.agents.llm.lane import ModelLane, apply_lane_to_config, dev_option
from app.agents.llm.multimodal import extract_text_content, has_media_blocks
from app.constants.llm import (
    LANE_FIELD_ID,
    OPENAI_AGENT_MODEL_NAME,
    SIM_STUB_MODEL_NAME,
    LLMProviderName,
    OpenRouterEffort,
    OpenRouterReasoning,
)
from app.models.agent_models import AgentConfigurable, AgentRunnableConfig
from app.models.payment_models import PlanType
from shared.py.wide_events import log

#: Dev-eval sentinel that explicitly opts into smart difficulty routing even if
#: DEV_DEFAULT_MODEL is set in the environment.
AUTO_ROUTING_MODEL_KEY: Final[str] = "auto"

#: High-effort escalation target on the direct OpenAI agent model (keeps default
#: routing on gpt-6-luna with high reasoning budget instead of jumping models).
FRONTIER_ESCALATION_MODEL: Final[str] = OPENAI_AGENT_MODEL_NAME
FRONTIER_ESCALATION_EFFORT: Final[OpenRouterEffort] = "high"
MEDIUM_ESCALATION_EFFORT: Final[OpenRouterEffort] = "medium"

_LOW_EFFORTS: Final[frozenset[str]] = frozenset({"low", "minimal", "none"})

#: Dense visual formats where small-model vision hits a capability ceiling.
_IMAGE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
)

#: Non-image document, tabular, code, archive, and audio formats that benefit from
#: medium-effort structured reasoning on the cheap lane.
_STRUCTURED_FILE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".xlsx",
        ".xls",
        ".csv",
        ".pdf",
        ".pptx",
        ".ppt",
        ".docx",
        ".doc",
        ".zip",
        ".xml",
        ".json",
        ".jsonld",
        ".py",
        ".pdb",
        ".mp3",
        ".wav",
        ".m4a",
        ".ogg",
        ".flac",
        ".txt",
    }
)

# Matches `- <filename>  (id: <file_id>)` inside format_files_list's `[Uploaded files]` block.
_UPLOADED_FILE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*-\s+(.+?)\s+\(id:\s*[^)]+\)",
    re.MULTILINE,
)
# Matches harness/inline attachment headers `[Attachment: <filename>]`.
_INLINE_ATTACHMENT_RE: Final[re.Pattern[str]] = re.compile(
    r"^\[Attachment:\s*([^\]]+)\]",
    re.MULTILINE,
)

# --- Frontier escalation signals (high confidence only) ----------------------
_DEEP_ANALYSIS_RE: Final[re.Pattern[str]] = re.compile(
    r"\b("
    r"think\s+deeply|"
    r"deep\s+research|"
    r"deep\s+dive|"
    r"thorough\s+analysis|"
    r"comprehensive\s+(?:analysis|report|audit|investigation)|"
    r"in-depth\s+(?:analysis|report|research)|"
    r"rigorous\s+(?:proof|analysis|derivation)"
    r")\b",
    re.IGNORECASE,
)
_MULTI_DOC_SYNTHESIS_RE: Final[re.Pattern[str]] = re.compile(
    r"\b("
    r"compare|cross-?reference|reconcile|synthesi[sz]e|correlate|combine|"
    r"difference\s+between|discrepanc(?:y|ies)|audit|analy[sz]e"
    r")\b",
    re.IGNORECASE,
)

# --- Medium-effort cheap-lane signals (still 25x cheaper than flagship) ------
_ANALYTICAL_COMPUTATION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b("
    r"calculate|compute|solve\s+for|equation|formula|derivative|integral|"
    r"probability|standard\s+deviation|p-?value|statistical\s+significance|"
    r"optimal\s+strategy|molecular\s+weight|cipher|"
    r"percentage\s+(?:of|change|increase|decrease)|"
    r"(?:absolute|integer|numerical|population|exact)\s+difference|"
    r"nearest\s+(?:tenth|hundredth|thousandth|integer|whole\s+number)|"
    r"round(?:ed)?\s+(?:the\s+value\s+)?(?:up|down)?\s*to\s+the\s+(?:nearest|next)|"
    r"convert\s+.{1,60}\s+(?:to|into)|"
    r"ratio\s+of|sum\s+of|total\s+number\s+of|"
    r"how\s+many\s+(?:of\s+the|times|total|more|fewer|less|different|unique|distinct|"
    r"countries|years|days|hours|minutes|seconds|letters|words|slides|pages|"
    r"rows|items|people|species|movies|albums|songs|episodes|players|teams|"
    r"members|files|lines|stanzas|notes|fractions|images|papers|articles|"
    r"stations|animals|records|entries|occurrences|references|citations)"
    r")\b",
    re.IGNORECASE,
)
_STRUCTURED_VERIFICATION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b("
    r"cross-?reference|reconcile|discrepanc(?:y|ies)|"
    r"audit\s+(?:the|my|all|these)|"
    r"verify\s+(?:whether|that|if|all|every|each)|"
    r"fact-?check|step[- ]by[- ]step|"
    r"alphabetical\s+order|chronological\s+order|"
    r"sorted\s+(?:alphabetically|chronologically|numerically)|alphabeti[sz]ed|"
    r"(?:comma|semicolon|tab)[- ](?:separated|delimited)|"
    r"(?:without|no)\s+(?:abbreviations?|punctuation|whitespace|leading\s+zeros?)|"
    r"exactly\s+as\s+it\s+appears|"
    r"(?:format|provide|express|report)\s+(?:your|the)\s+(?:answer|response|result)\s+"
    r"(?:as|in|like\s+this|using)|"
    r"your\s+answer\s+should\s+be|"
    r"answer\s+(?:in\s+plain\s+text|using\s+the\s+format)|"
    r"just\s+(?:give|return|output)\s+(?:me\s+)?the\s+"
    r"(?:number|integer|city\s+name|last\s+name|first\s+name|full\s+name)|"
    r"(?:nominative|accusative|genitive|dative)\s+form|"
    r"excluding\s+those|does\s+not\s+appear|did\s+not\s+mention|"
    r"(?:prior\s+to|through)\s+(?:1[89]\d{2}|20[0-2]\d)|"
    r"as\s+of\s+(?:the\s+)?(?:january|february|march|april|may|june|july|august|"
    r"september|october|november|december|\d{4})"
    r")\b",
    re.IGNORECASE,
)
_MULTI_STEP_RESEARCH_RE: Final[re.Pattern[str]] = re.compile(
    r"\b("
    r"riddle|logic\s+puzzle|revision\s+history|wikipedia\s+(?:page|article)s?|"
    r"(?:latest|last)\s+(?:\w+\s+)?\d{4}\s+(?:version|edition|article|paper|census)|"
    r"cite[ds]?\s+as\s+a\s+reference|"
    r"scientific\s+reports|arxiv|pubmed|journal\s+article|"
    r"(?:19|20)\d{2}\s+(?:paper|study|exhibition|census)|"
    r"(?:in|from|on)\s+the\s+paper\b|paper\s+(?:about|titled)\b|"
    r"(?:compound|species|scientific)\s+database|official\s+script|data\.[a-z0-9.-]+\.gov|"
    r"youtube\b.{0,80}\b(?:video|short|channel)|(?:video|short)\b.{0,40}\bon\s+youtube|"
    r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+"
    r"(?:word|line|sentence|verse|chorus|single|album|episode|scene|chapter|section)\b"
    r".{1,80}"
    r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+"
    r"(?:word|line|sentence|verse|chorus|single|album|episode|scene|chapter|section)"
    r")\b",
    re.IGNORECASE,
)

# --- Trivial zero-reasoning fast-path signals (ultra-conservative) -----------
_TRIVIAL_MAX_CHARS: Final[int] = 100

#: Fails closed to low effort on any multi-step, conditional, ambiguous, or complex signal.
_TRIVIAL_DISQUALIFIER_RE: Final[re.Pattern[str]] = re.compile(
    r'[";—–]|--|\?.*\S|\b\d{1,2}/\d{1,2}\b|\b\d+(?:st|nd|rd|th)\b|@|https?://|www\.|,|'
    r"\b(?:"
    r"and|then|also|plus|unless|except|but|or|actually|instead|"
    r"never|don't|do\s+not|without|only|both|each|every|all\s+of|"
    r"two|three|four|five|before|after|until|while|when|where|why|how\s+come|"
    r"tracked|canvas|subtasks?|labels?|labelled|labeled|tags?|tagged|"
    r"projects?|priority|urgent|workflows?|automate|recurring|"
    r"daily|weekly|monthly|weekdays?|weeks?|"
    r"draft|reply|send|forward|delete|remove|cancel|move|reschedule|invite|block|schedule|"
    r"summari[sz]e|summary|clash(?:es)?|overlap|free|compare|warmer|colder|best|"
    r"celsius|fahrenheit|downloadable|pdf|csv|xlsx|docx|pptx|"
    r"subagent|browser|standing\s+instruction|remember|forget|"
    r"unknown|gift\s+card|bank|password|script|python|sql|regex|titled|due"
    r")\b|"
    r"\bif\s+(?:not|it|that|the|there|i\s+(?:don't|do\s+not|ignore|skip)|someone)\b",
    re.IGNORECASE,
)

_TRIVIAL_REQUEST_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    # Plain single todo create.
    re.compile(
        r"^(?:please\s+)?(?:add|create)\s+(?:"
        r"(?:a\s+)?(?:new\s+)?(?:todo|to-do|task)\s*(?::|to)\s*\S.+|"
        r"\S.+\s+to\s+my\s+(?:todos|to-dos|todo\s+list|to-do\s+list|tasks)"
        r")[.!]?$",
        re.IGNORECASE,
    ),
    # Plain single todo complete / mark done.
    re.compile(
        r"^(?:please\s+)?(?:"
        r"(?:mark|set)\s+\S.+\s+(?:as\s+)?(?:done|complete|completed|finished)|"
        r"complete\s+(?:the\s+|my\s+)?\S.+\s+(?:todo|to-do|task)"
        r")[.!]?$",
        re.IGNORECASE,
    ),
    # Plain todo list / read.
    re.compile(
        r"^(?:please\s+)?(?:"
        r"(?:list|show|check|view|get)\s+(?:all\s+)?my\s+(?:open\s+|overdue\s+|current\s+)?(?:todos|to-dos|tasks)|"
        r"what(?:'s|\s+is)\s+on\s+my\s+(?:todo|to-do)\s+list(?:\s+(?:right\s+now|today))?|"
        r"is\s+there\s+anything\s+on\s+my\s+(?:todo|to-do)\s+list(?:\s+right\s+now)?"
        r")[?.!]?$",
        re.IGNORECASE,
    ),
    # Simple one-shot reminder with explicit clock time or relative duration with unit.
    re.compile(
        r"^(?:please\s+)?(?:remind\s+me\s+|set\s+(?:a\s+)?reminder\s+)"
        r"(?=.*(?:\bat\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|"
        r"\bat\s+(?:[01]?\d|2[0-3]):[0-5]\d\b|"
        r"\bin\s+\d+\s+(?:min(?:ute)?s?|hours?|hrs?)\b))"
        r".+\S[.!]?$",
        re.IGNORECASE,
    ),
    # Simple single-day calendar read.
    re.compile(
        r"^(?:please\s+)?(?:"
        r"what(?:'s|\s+is|\s+are)\s+on\s+my\s+(?:google\s+)?calendar|"
        r"(?:what|how\s+many)\s+(?:meetings|events)\s+do\s+i\s+have|"
        r"(?:check|show|list)\s+(?:what\s+(?:meetings|events)\s+i\s+have\s+on\s+my\s+|my\s+)?"
        r"(?:google\s+)?(?:calendar|schedule|meetings|events)"
        r")\s+(?:for\s+)?(?:today|tomorrow|this\s+week|"
        r"on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))[?.!]?$",
        re.IGNORECASE,
    ),
    # Simple single-city weather lookup.
    re.compile(
        r"^(?:please\s+)?(?:"
        r"what(?:'s|\s+is)\s+the\s+(?:current\s+)?(?:weather|temperature|forecast)\s+(?:like\s+)?in\s+[a-z][a-z\s.-]{1,35}|"
        r"(?:is\s+it\s+going\s+to|will\s+it)\s+(?:rain|snow)\s+in\s+[a-z][a-z\s.-]{1,35}|"
        r"weather\s+in\s+[a-z][a-z\s.-]{1,35}"
        r")[?.!]?$",
        re.IGNORECASE,
    ),
    # Simple email read (latest, unread, count, or today).
    re.compile(
        r"^(?:please\s+)?(?:"
        r"(?:check|show|list)\s+(?:if\s+i\s+have\s+any\s+|my\s+)?(?:latest|recent|new|unread)\s+"
        r"(?:emails?|messages?)(?:\s+from\s+[a-z][a-z\s.-]{0,30})?|"
        r"how\s+many\s+unread\s+emails?\s+do\s+i\s+have|"
        r"what\s+emails?\s+came\s+in\s+today"
        r")[?.!]?$",
        re.IGNORECASE,
    ),
)


class DifficultyTier(StrEnum):
    """Execution difficulty tier chosen once at executor run start."""

    TRIVIAL = "trivial"
    LOW = "low"
    MEDIUM = "medium"
    FRONTIER = "frontier"


def _reasoning_effort(lane: ModelLane) -> OpenRouterEffort | None:
    reasoning: OpenRouterReasoning | None = lane.reasoning
    return reasoning.get("effort") if reasoning is not None else None


@dataclass(frozen=True, slots=True)
class DifficultyDecision:
    """Result of sticky run-start difficulty routing, ready for wide-event logging."""

    tier: DifficultyTier
    lane: ModelLane
    reasons: tuple[str, ...]
    escalated: bool

    def to_wide_event(self) -> dict[str, object]:
        """Serialize routing metadata for the difficulty_routing wide-event namespace."""
        effort = (
            _reasoning_effort(self.lane)
            if self.lane.reasoning
            else ("none" if self.tier is DifficultyTier.TRIVIAL else None)
        )
        return {
            "difficulty_tier": self.tier.value,
            "routed_lane": f"{self.lane.provider.value}:{self.lane.model or 'default'}",
            "routed_effort": effort,
            "routed_reasons": list(self.reasons),
            "escalated": self.escalated,
        }


@dataclass(frozen=True, slots=True)
class AttachmentSummary:
    """Extracted attachment filenames and inline-image presence for routing."""

    names: tuple[str, ...] = ()
    has_inline_images: bool = False


def _file_extension(name: str) -> str:
    cleaned = name.strip().strip("`\"'")
    if not cleaned:
        return ""
    return PurePosixPath(cleaned).suffix.lower()


def _extract_names_from_text(text: str) -> list[str]:
    names: list[str] = []
    if "[Uploaded files]" in text:
        _, _, after = text.partition("[Uploaded files]")
        files_section = after.split("\n\n", 1)[0]
        names.extend(
            match.group(1).strip()
            for match in _UPLOADED_FILE_LINE_RE.finditer(files_section)
            if match.group(1).strip()
        )
    names.extend(
        match.group(1).strip()
        for match in _INLINE_ATTACHMENT_RE.finditer(text)
        if match.group(1).strip()
    )
    return names


def extract_attachment_names(
    messages: Sequence[AnyMessage] | None = None,
    task: str = "",
) -> tuple[tuple[str, ...], bool]:
    """Extract attached filenames and inline-image presence from initial run inputs.

    Pure and I/O-free: inspects uploaded-file blocks, inline attachment headers,
    and multimodal image blocks.
    """
    names: list[str] = []
    has_inline_images = False
    texts: list[str] = [task] if task else []

    for msg in messages or ():
        if not isinstance(msg, HumanMessage):
            continue
        has_inline_images = has_inline_images or has_media_blocks(msg.content)
        text = extract_text_content(msg.content)
        if text:
            texts.append(text)

    for text in texts:
        names.extend(_extract_names_from_text(text))

    return tuple(dict.fromkeys(names)), has_inline_images


def _can_use_trivial(lane: ModelLane) -> bool:
    """Only direct OpenAI gpt-6-luna on a low-effort base lane may drop to zero reasoning."""
    if lane.provider is not LLMProviderName.OPENAI:
        return False
    if lane.model not in (None, OPENAI_AGENT_MODEL_NAME):
        return False
    return _reasoning_effort(lane) == "low"


def _is_trivial_request(signal_text: str) -> bool:
    """Return whether signal_text is a short, unambiguous single-app CRUD or simple read."""
    if not signal_text or len(signal_text) > _TRIVIAL_MAX_CHARS or "\n" in signal_text:
        return False
    if _TRIVIAL_DISQUALIFIER_RE.search(signal_text):
        return False
    return any(pattern.match(signal_text) for pattern in _TRIVIAL_REQUEST_PATTERNS)


def _trivial_decision(base_lane: ModelLane) -> DifficultyDecision:
    trivial_lane = replace(base_lane, reasoning=None)
    return DifficultyDecision(DifficultyTier.TRIVIAL, trivial_lane, ("trivial_everyday",), False)


def _can_bump_to_medium(lane: ModelLane) -> bool:
    if lane.reasoning is None:
        return False
    return _reasoning_effort(lane) in _LOW_EFFORTS


def _can_escalate_to_frontier(lane: ModelLane, plan_type: str | None) -> bool:
    """Only escalate to high effort on direct OpenAI and non-FREE plans."""
    if lane.provider is not LLMProviderName.OPENAI:
        return False
    if lane.model not in (None, OPENAI_AGENT_MODEL_NAME):
        return False
    return plan_type != PlanType.FREE.value


def _bypass_decision(base_lane: ModelLane, explicit_override: bool) -> DifficultyDecision | None:
    if explicit_override:
        return DifficultyDecision(DifficultyTier.LOW, base_lane, ("explicit_override",), False)
    if base_lane.model == SIM_STUB_MODEL_NAME or base_lane.provider is LLMProviderName.CUSTOM:
        return DifficultyDecision(DifficultyTier.LOW, base_lane, ("non_routable_lane",), False)
    if base_lane.provider is LLMProviderName.OPENAI and base_lane.model not in (
        None,
        OPENAI_AGENT_MODEL_NAME,
    ):
        return DifficultyDecision(
            DifficultyTier.FRONTIER, base_lane, ("already_stronger_lane",), False
        )
    return None


def _medium_decision(base_lane: ModelLane, reasons: tuple[str, ...]) -> DifficultyDecision:
    if _can_bump_to_medium(base_lane):
        medium_lane = replace(base_lane, reasoning={"effort": MEDIUM_ESCALATION_EFFORT})
        return DifficultyDecision(DifficultyTier.MEDIUM, medium_lane, reasons, True)
    return DifficultyDecision(DifficultyTier.MEDIUM, base_lane, reasons, False)


def _frontier_decision(
    base_lane: ModelLane, reasons: tuple[str, ...], plan_type: str | None
) -> DifficultyDecision:
    if _can_escalate_to_frontier(base_lane, plan_type):
        frontier_lane = replace(
            base_lane,
            model=FRONTIER_ESCALATION_MODEL,
            reasoning={"effort": FRONTIER_ESCALATION_EFFORT},
        )
        return DifficultyDecision(
            DifficultyTier.FRONTIER, frontier_lane, reasons, frontier_lane != base_lane
        )
    # Non-OpenAI provider or FREE plan (protects $0.05/day budget): cap at medium effort.
    return _medium_decision(base_lane, (*reasons, "frontier_capped_to_medium"))


def _collect_signal_reasons(
    signal_text: str, attachments: Sequence[str], has_inline_images: bool
) -> tuple[list[str], list[str]]:
    extensions = [_file_extension(name) for name in attachments]
    has_image_file = any(ext in _IMAGE_EXTENSIONS for ext in extensions)
    doc_count = sum(1 for ext in extensions if ext in _STRUCTURED_FILE_EXTENSIONS)

    frontier_reasons: list[str] = []
    if has_inline_images or has_image_file:
        frontier_reasons.append("dense_image_attachment")
    if signal_text and _DEEP_ANALYSIS_RE.search(signal_text):
        frontier_reasons.append("explicit_deep_analysis")
    if doc_count >= 2 and signal_text and _MULTI_DOC_SYNTHESIS_RE.search(signal_text):
        frontier_reasons.append("multi_document_synthesis")

    medium_reasons: list[str] = []
    if doc_count >= 1:
        medium_reasons.append("structured_file_attachment")
    if signal_text and _ANALYTICAL_COMPUTATION_RE.search(signal_text):
        medium_reasons.append("analytical_computation")
    if signal_text and _STRUCTURED_VERIFICATION_RE.search(signal_text):
        medium_reasons.append("structured_verification")
    if signal_text and _MULTI_STEP_RESEARCH_RE.search(signal_text):
        medium_reasons.append("multi_step_research")
    return frontier_reasons, medium_reasons


def route_executor_difficulty(
    *,
    base_lane: ModelLane,
    user_request: str | None = None,
    task: str = "",
    attachments: Sequence[str] | AttachmentSummary = (),
    plan_type: str | None = None,
    explicit_override: bool = False,
) -> DifficultyDecision:
    """Choose the sticky executor lane once at run start from deterministic task signals.

    Pure function: never calls an LLM, never mutates inputs, and never downgrades an
    explicit override or an already-stronger model lane.
    """
    if bypass := _bypass_decision(base_lane, explicit_override):
        return bypass

    if isinstance(attachments, AttachmentSummary):
        names, has_inline_images = attachments.names, attachments.has_inline_images
    else:
        names, has_inline_images = tuple(attachments), False

    # Prefer the user's verbatim message so internal prompt/harness wrappers never trigger signals.
    signal_text = (user_request or "").strip() or task.strip()
    frontier_reasons, medium_reasons = _collect_signal_reasons(
        signal_text, names, has_inline_images
    )
    if frontier_reasons:
        return _frontier_decision(base_lane, tuple(frontier_reasons), plan_type)
    if medium_reasons:
        return _medium_decision(base_lane, tuple(medium_reasons))
    if (
        not names
        and not has_inline_images
        and _can_use_trivial(base_lane)
        and _is_trivial_request(signal_text)
    ):
        return _trivial_decision(base_lane)
    return DifficultyDecision(DifficultyTier.LOW, base_lane, ("default_everyday",), False)


def is_explicit_dev_override(model: str | None) -> bool:
    """Whether a dev direct-executor request explicitly pinned a model instead of auto routing."""
    if model == AUTO_ROUTING_MODEL_KEY:
        return False
    if model is not None:
        return dev_option(model) is not None
    return dev_default_option() is not None


def apply_executor_difficulty_routing(
    config: AgentRunnableConfig,
    *,
    task: str,
    source_configurable: AgentConfigurable,
    initial_messages: Sequence[AnyMessage] | None = None,
    resumes: bool = False,
    explicit_override: bool | None = None,
) -> DifficultyDecision | None:
    """Apply sticky run-start difficulty routing to a prepared executor config and log wide-event metadata.

    Returns None when the run is resuming a paused checkpoint or carries no resolved lane.
    """
    if resumes:
        return None
    raw_configurable = config.get("configurable")
    if not isinstance(raw_configurable, dict):
        return None
    configurable: AgentConfigurable = cast(AgentConfigurable, raw_configurable)
    base_lane = ModelLane.from_configurable(configurable.get(LANE_FIELD_ID))
    if base_lane is None:
        return None

    has_override = (
        explicit_override
        if explicit_override is not None
        else bool(source_configurable.get("dev_executor_model")) or dev_default_option() is not None
    )
    attachments, has_inline_images = extract_attachment_names(initial_messages, task)
    user_request = source_configurable.get("user_request")
    raw_plan = configurable.get("plan_type") or source_configurable.get("plan_type")
    plan_type = raw_plan if isinstance(raw_plan, str) else None

    decision = route_executor_difficulty(
        base_lane=base_lane,
        user_request=user_request if isinstance(user_request, str) else None,
        task=task,
        attachments=AttachmentSummary(names=attachments, has_inline_images=has_inline_images),
        plan_type=plan_type,
        explicit_override=has_override,
    )
    if decision.lane != base_lane:
        apply_lane_to_config(config, decision.lane)
    log.set(difficulty_routing=decision.to_wide_event())
    return decision


__all__ = [
    "AUTO_ROUTING_MODEL_KEY",
    "FRONTIER_ESCALATION_EFFORT",
    "FRONTIER_ESCALATION_MODEL",
    "MEDIUM_ESCALATION_EFFORT",
    "AttachmentSummary",
    "DifficultyDecision",
    "DifficultyTier",
    "apply_executor_difficulty_routing",
    "extract_attachment_names",
    "is_explicit_dev_override",
    "route_executor_difficulty",
]
