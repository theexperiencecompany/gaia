"""The closed vocabularies an llm_calls row is labelled with: what the job was, what the step was for, why the cache broke.

A leaf: the ledger's document, its table, the run config and the recorder all read these.
"""

from enum import StrEnum
from typing import Final


class LlmJob(StrEnum):
    """The piece of work a model call was made for, the way a person would name it."""

    #: The user wrote and GAIA is answering, on any surface.
    CHAT = "chat"
    #: A tracked todo following one email thread.
    EMAIL_THREAD = "email_thread"
    INBOX_DESK = "inbox_desk"
    #: GAIA's nightly look back over its own work.
    DAY_REVIEW = "day_review"
    #: The calendar's own workflows: the briefing and the reminder before a meeting.
    MEETING_PREP = "meeting_prep"
    BRIEF = "brief"
    WORKFLOW = "workflow"
    #: Any other tracked todo.
    TODO = "todo"
    MEMORY = "memory"
    ONBOARDING = "onboarding"
    #: Deciding whether an arriving event is worth waking anything for.
    EVENT_GATE = "event_gate"
    #: Naming, sorting and moderating the integrations a user adds.
    APP_SETUP = "app_setup"
    #: Embedding stored text so a later search finds it.
    INDEXING = "indexing"
    #: A search box or lookup no run asked for.
    SEARCH = "search"
    #: Nothing said what the call was for: a wiring bug, logged as an error with its row.
    UNATTRIBUTED = "unattributed"


#: Jobs that can belong to nobody: shared catalogs are indexed and searched for every user at once.
OWNERLESS_JOBS: Final[frozenset[LlmJob]] = frozenset(
    {LlmJob.INDEXING, LlmJob.SEARCH, LlmJob.APP_SETUP}
)

#: Work the user never asked for and cannot see: we pay for it, and their limits never stop it.
UNBILLED_JOBS: Final[frozenset[LlmJob]] = frozenset({LlmJob.DAY_REVIEW})


class LlmStep(StrEnum):
    """What one model call did inside its job."""

    #: An agent's step that called tools.
    TOOL_STEP = "tool_step"
    #: An agent's step that answered in words.
    REPLY = "reply"
    #: History summarised so the run still fits its context.
    FOLD = "fold"
    #: One oversized tool result summarised.
    DIGEST = "digest"
    #: A yes/no or pick-one decision about something else.
    JUDGE = "judge"
    FOLLOW_UPS = "follow_ups"
    #: Any other single call: extraction, writing, classification.
    ONE_SHOT = "one_shot"
    VISION = "vision"
    ARTIFACT = "artifact"
    IMAGE = "image"
    TRANSCRIPTION = "transcription"
    EMBEDDING = "embedding"
    UNATTRIBUTED = "unattributed"


class CacheBreak(StrEnum):
    """Why an agent step re-read its prompt at full price instead of from the provider's cache."""

    #: No earlier call on this thread to reuse.
    FIRST_CALL = "first_call"
    #: The previous call ran on another model or under another cache key.
    KEY_CHANGED = "key_changed"
    TOOLS_CHANGED = "tools_changed"
    #: A message the previous call sent was edited, removed or moved.
    HISTORY_REWRITTEN = "history_rewritten"
    #: The previous call is older than the provider promises to keep it.
    EXPIRED = "expired"
    #: Nothing on our side changed: the provider missed.
    PROVIDER_MISS = "provider_miss"


#: The labels GAIA's own raw calls book under; a chat model's label comes from its caller.
DIGEST_LABEL: Final = "tool_digest"
EMBEDDING_LABEL: Final = "embedding"
ARTIFACT_LABEL: Final = "create_artifact"
HIL_INTENT_LABEL: Final = "hil_intent"
TRIGGER_GATE_LABEL: Final = "trigger_gate"
EMAIL_VERDICT_LABEL: Final = "email_verdict"
REACTION_ACK_LABEL: Final = "reaction_ack"
DOCUMENT_CHUNK_LABEL: Final = "file_chunk_summary"
PROVIDER_PROBE_LABEL: Final = "provider_probe"

#: Stands in for the agent of a call whose run names none.
UNKNOWN_AGENT_NAME: Final = "unknown"

#: The shortest prompt lifetime OpenAI promises for a default (30 minute) cache write.
PROMPT_CACHE_LIFETIME_SECONDS: Final = 30 * 60
#: How long a thread's last request is remembered, so a later call can say what changed since.
CACHE_FINGERPRINT_TTL_SECONDS: Final = 24 * 60 * 60
#: A step reused its prompt when at least this share of the reusable prefix came from the cache.
CACHE_REUSED_FRACTION: Final = 0.9
