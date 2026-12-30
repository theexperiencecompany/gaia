"""Constants for the GAIA memory engine."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
import os
from pathlib import Path


@dataclass(frozen=True)
class EmbeddingModel:
    """A memory embedder and the cosine thresholds calibrated to its vectors."""

    name: str
    dims: int
    #: Byte-identical text at or above this collapses without an LLM call.
    duplicate_similarity: float
    #: At or above this a fact goes to the LLM as a possible update/extend/duplicate. Set by
    #: contradictions, which share few words ("is vegetarian", "started eating chicken again").
    reconcile_similarity: float
    #: At or above this two wordings are the same agenda item, with no LLM to say otherwise.
    same_item_similarity: float
    #: At or above this a recall candidate is confident on dense similarity alone.
    confident_cosine: float


# Self-host: fastembed ONNX, offline. mxbai ranks gold facts top-3 on 6/6 hard implicit
# probes vs 3/6 for bge-small; paraphrase dupes ~0.96, contradictions 0.75-0.89.
LOCAL_EMBEDDING_MODEL = EmbeddingModel(
    name=os.getenv("GAIA_EMBEDDING_MODEL", "mixedbread-ai/mxbai-embed-large-v1"),
    dims=int(os.getenv("GAIA_EMBEDDING_DIM", "1024")),
    duplicate_similarity=0.92,
    # contradictions 0.61-0.92 on 10 pairs, unrelated facts 0.39-0.54; 0.70 hid 4 of the 10
    reconcile_similarity=0.58,
    same_item_similarity=0.70,
    confident_cosine=0.515,
)
# GAIA Cloud. Quantile-mapped from the local model's thresholds on 178k prod memory
# pairs (2026-12-04, correlation 0.83).
HOSTED_EMBEDDING_MODEL = EmbeddingModel(
    name="text-embedding-3-small",
    dims=1536,
    duplicate_similarity=0.92,
    # contradictions 0.45-0.96 on the same 10 pairs; 0.55 hid 4 ("single", "dating Leila")
    reconcile_similarity=0.42,
    same_item_similarity=0.55,
    confident_cosine=0.38,
)

EMBEDDING_MODELS: dict[str, EmbeddingModel] = {
    model.name: model for model in (LOCAL_EMBEDDING_MODEL, HOSTED_EMBEDDING_MODEL)
}
# Memories ranked by their short vector, then again by their full one. On production's vectors the
# full ranking's top 30 were all within the short one's top 120 (24 of 24 searches).
RESCORE_CANDIDATES_PER_HIT = 4
RESCORE_CANDIDATES_MIN = 120

# ONNX CPU mem arena retains buffers to fill RAM (~5GB for ~2GB of weights); off
# keeps RSS near model size. Thread cap bounds per-thread arenas. Vectors unchanged.
ONNX_ENABLE_CPU_MEM_ARENA = os.getenv("MEMORY_ONNX_CPU_MEM_ARENA", "0") == "1"
try:
    ONNX_INTRA_OP_THREADS = max(1, int(os.getenv("MEMORY_ONNX_THREADS", "4")))
except ValueError:
    ONNX_INTRA_OP_THREADS = 4
# The Python the model processes run on: onnxruntime has no build for the app's. The image sets it;
# a checkout has the environment scripts/dev/sync-models.sh makes.
MODEL_PYTHON = os.getenv("MEMORY_MODEL_PYTHON") or str(
    Path(__file__).resolve().parents[4] / ".venv-models" / "bin" / "python"
)
# Calls a model process works on at once, so one long batch of embeddings does not hold up a query.
MODEL_PROCESS_THREADS = 4
# Idle model processes (~115 MB for the reranker) exit after this many quiet seconds and restart on demand.
MODEL_PROCESS_IDLE_TIMEOUT_S = 600.0
# Minutes of each hour when the API runs a background GC + glibc malloc_trim pass (off :00/:05 bursts).
MEMORY_TRIM_CRON_MINUTES: tuple[int, ...] = (3, 8, 13, 18, 23, 28, 33, 38, 43, 48, 53, 58)
# jina-reranker-v1-turbo-en (~150MB) measurably beats ms-marco-MiniLM on
# implicit conversational queries: top-3 gold rank 4/6 vs 2/6 at the same ~30ms.
RERANKER_MODEL_NAME = "jinaai/jina-reranker-v1-turbo-en"
# The commit the image bakes (apps/api/Dockerfile), for a deployment that downloads it instead.
RERANKER_MODEL_REVISION = "b8c14f4e723d9e0aab4732a7b7b93741eeeb77c2"
# Reranker activations grow with pair length x batch and the allocator keeps the peak:
# one pasted 2000-word query held +1.8GB. Capped at 4 x 1000 chars: worst +100MB, +6ms.
RERANK_BATCH_TEXTS = 4
RERANK_MAX_CHARS = 1000
# Every text in an ONNX pass is padded to its longest, so one long text makes the rest as slow:
# 139 tool descriptions took 298 s at 32 a pass and 74 s at 1, with the same vectors.
LOCAL_EMBEDDING_BATCH_TEXTS = 1
# Recall on a user's turn stops waiting on the embedder or reranker after this and degrades.
INTERACTIVE_EMBEDDING_TIMEOUT_SECONDS = 5.0

MODEL_CACHE_DIR = os.getenv("MEMORY_MODEL_CACHE_DIR") or None
# Read-only models baked into the API image at build time, one dir per HF repo id
# (<dir>/<org>/<name>), so first boot never downloads them. A model not baked there
# (a GAIA_EMBEDDING_MODEL override) still goes through MODEL_CACHE_DIR.
BAKED_MODELS_DIR = os.getenv("MEMORY_BAKED_MODELS_DIR") or None


class PassageKind(StrEnum):
    """What a searchable passage of a past chat holds."""

    #: What the user said, alone.
    SAID = "said"
    #: One statement of a longer message: "by the way, I met Emma over lunch" is lost in the
    #: meaning of a message about advertising.
    SENTENCE = "sentence"
    #: Their message and the answer to it, or what GAIA said unprompted.
    EXCHANGE = "exchange"


# Past chats are searched in passages. One per exchange ties four-turn windows on hit@3 and
# beats them on hit@1 (0.65 vs 0.57, 60 LongMemEval questions).
PASSAGE_MAX_CHARS = 1_600
# How much of what it answers each later window of a long exchange repeats.
PASSAGE_OPENING_CHARS = 200
# An item near the edge of a window is whole in the next one.
PASSAGE_OVERLAP_CHARS = 200
# A pasted book is searchable for its first ~280k characters.
PASSAGES_PER_EXCHANGE = 200
# How much of one message counts as said; the rest of a pasted document is in the exchange.
SAID_MAX_CHARS = 800
# With what its sentences state searched too, every message holding the answer is among the closest
# 8 for 64% of 203 LongMemEval questions at 1,000 chats, not 54%, and 45% at 5,000, not 34%.
SENTENCES_PER_MESSAGE = 24
SENTENCE_MIN_CHARS = 40
SENTENCE_MAX_CHARS = 600
# Numbers kept of a passage's vector: 512 find what 1,536 do (within 1 point), in a sixth of the room.
PASSAGE_VECTOR_DIMS = 512
# Conversations the catch-up reads the state of at once.
CHAT_INDEX_PAGE = 200
# One after another, production's 3,218 chats would not fit the release step's 30 minutes.
CHAT_INDEX_CONCURRENCY = 8

# Past chats read back whole. With the single messages below, every message holding the answer is
# shown for 100% of 232 LongMemEval questions at 48 chats, 89% at 1,000 and 77% at 5,000.
CHATS_READ_WHOLE = 6
# Single messages from any other chat: an answer can be spread thin ("how many races have I run").
CHAT_MESSAGES = 60
# Exchanges, for what GAIA said.
CHAT_EXCHANGES = 8
# How deep each ranking goes, and what the words' ranking counts beside the meaning's. Words
# are worth nothing at 50 chats and 5 points at 5,000.
CHAT_CANDIDATES = 50
CHAT_WORDS_WEIGHT = 0.5
# Heads every chat search. Of 57 questions nothing said answers, 50 are called unanswerable
# with it and 42 without; 151 answerable ones come out the same (LongMemEval and LoCoMo).
CHAT_RESULTS_NOTE = (
    "These are the past chats closest to the search, oldest first, not necessarily about it. An "
    "answer can be spread over several of them: go through each one, and count one event told "
    "twice once. Check that they are about exactly what was asked, the same person, thing and "
    "time: when they only come close, say what they do say and that the rest was never mentioned. "
    "Where two disagree, the later one holds, and what the user said about their own life holds "
    "over what you told them."
)
# Heads a search whose dates held nothing: people ask when it happened, and tell it later.
CHAT_OTHER_DAYS_NOTE = (
    "Nothing said on those dates comes close, so this is from every other day. What happened on a "
    "date is often told on a later one."
)
# Without these a model that is not told keeps rewording a search for what was never said.
CHAT_MORE_RESULTS_NOTE = (
    "What your earlier searches already showed is left out; read it above. A search without dates "
    "goes through every past chat, so when a second one in other words doesn't bring it, they "
    "never told you: stop searching and answer with what the chats do say."
)
CHAT_NOTHING_NEW_NOTE = (
    "Nothing new: the closest chats are the ones your earlier searches already showed. If it isn't "
    "in them, they never told you: stop searching and answer with what the chats do say."
)
# 6 of 268 benchmark questions went past this, up to 23 times, mostly for what was never said.
CHAT_SEARCHES_PER_REPLY = 8
CHAT_SEARCHED_ENOUGH_NOTE = (
    "Not searched: you have already looked through their past chats {searches} times for this. "
    "Answer now with what the chats do say, and say plainly what they never told you."
)
# What is read back of one chat: a day of heavy messaging would crowd out the others.
CHAT_SAID_MAX_CHARS = 4_000

# Hybrid recall pipeline: candidate counts per retriever and the RRF
# fusion constant (k=60). Rerank pool capped at 16 -- never below the
# caller's limit -- with graph siblings appended after the cap.
RRF_K = 60
ANN_CANDIDATES = 30
FTS_CANDIDATES = 30
RERANK_CANDIDATES = 16
DEFAULT_RECALL_LIMIT = 8
#: Memories injected into an agent's context per turn. Comms and the executor
#: share it, and with it the recall cache key, so the executor reuses comms's recall.
MEMORY_RECALL_BLOCK_LIMIT = 5

# Rows one expiry-sweep UPDATE retires, so a backlog never holds one long cross-user write.
EXPIRY_SWEEP_BATCH_SIZE = 500

# Users whose views the nightly sweep repairs at once.
EXPIRY_REPAIR_CONCURRENCY = 8

# Final ranking blends cross-encoder relevance with fused retrieval rank —
# the two fail on different query shapes, and the blend rescues both.
RERANK_BLEND_WEIGHT = 0.6

# Confidence tiering: CONFIDENT means any absolute signal vouches (cosine over the
# model's confident_cosine, cross-encoder logit, or FTS anchor); weak results are capped.
CONFIDENT_RERANK_LOGIT = -2.5
MAX_WEAK_RESULTS = 4

# Recency boost applied after reranking:
# score *= 1 + RECENCY_BOOST_WEIGHT * e^(-age_days / RECENCY_BOOST_DECAY_DAYS)
RECENCY_BOOST_WEIGHT = 0.15
RECENCY_BOOST_DECAY_DAYS = 30

# Importance boost applied after reranking:
# score *= IMPORTANCE_BOOST_BASE + IMPORTANCE_BOOST_WEIGHT * importance
IMPORTANCE_BOOST_BASE = 0.8
IMPORTANCE_BOOST_WEIGHT = 0.4

# Optional 1-hop graph expansion: entities on the top results pull in
# sibling memories, which are then reranked alongside the base pool.
GRAPH_EXPANSION_SOURCE_RESULTS = 3
GRAPH_EXPANSION_MAX_SIBLINGS = 3

# Episode (journal) search: verbatim entry matching looks back this many
# days; query tokens shorter than the minimum are noise and dropped.
EPISODE_SEARCH_DAYS = 14
EPISODE_ENTRY_CANDIDATES = 20
EPISODE_SEARCH_MIN_TOKEN_LENGTH = 3
DEFAULT_EPISODE_RECALL_LIMIT = 5

# Cache TTLs (seconds). Core context is invalidated on every ingestion, so
# the 1h TTL is a backstop; recall is cached briefly per (user, query).
CORE_CONTEXT_CACHE_TTL = 3600
MEMORY_SEARCH_CACHE_TTL = 60

# Redis key templates. Every ingestion invalidates both: search results are
# stale the moment a fact lands, and the core context embeds recent facts.
MEMORY_SEARCH_CACHE_PATTERN = "user:{user_id}:memories:*"
CORE_CONTEXT_CACHE_KEY = "user:{user_id}:memory:core"

# Comms fast lane. Past the query embed's p95 (306ms from prod) with room to spare, and under what
# the turn's whole context takes (810ms p50): at 0.25 s, 18% of prod replies went out without matches.
FAST_RECALL_BUDGET_SECONDS = 0.75
# The reads left after the semantic wait: its hits by id, then their entities and
# parents (5-45ms in prod). The word search overlaps the wait instead (65-90ms).
FAST_RECALL_READ_RESERVE_SECONDS = 0.06
# Past this the lane answers with pins and word matches, so a late embedding
# costs only the vector hits, never the whole section.
FAST_RECALL_SEMANTIC_BUDGET_SECONDS = FAST_RECALL_BUDGET_SECONDS - FAST_RECALL_READ_RESERVE_SECONDS
# The worker tiers' deep recall, off the reply path: its rerank alone was 2.3s p50
# in prod, so this only cuts off a hung store, never a slow-but-working recall.
MEMORY_RECALL_BUDGET_SECONDS = 10.0
FAST_RECALL_SEMANTIC_K = 5
# Hosted model whose vectors live in memory_vectors; changing it means a backfill.
# Noise floor only: gold scored p50 0.47 but abstention probes reached 0.36
# (text-embedding-3-small, 2026-11-15); 0.20 keeps 98%+ of gold on both sets.
FAST_RECALL_MIN_SIMILARITY = 0.20
# What the user said in past chats that comes closest to their message, ~500 tokens. Eight hold what
# a request leaves unsaid ("suggest a hotel in Miami") for 17 of 17 LongMemEval preference cases.
SAID_BEFORE = 8
# The message that answers scored 0.42 at p25 and 0.31 at p5.
SAID_BEFORE_MIN_SIMILARITY = 0.30
# A miss is a reply that has forgotten them, and prod turns wait 0.8 s (p50) to 3.4 s (p95) on
# their context anyway: a lookup like it runs past 1 s on 1.7% of turns.
SAID_BEFORE_BUDGET_SECONDS = 2.0
SAID_BEFORE_MAX_CHARS = 400
MEMORY_VECTOR_MODEL = HOSTED_EMBEDDING_MODEL.name
HOSTED_EMBEDDING_TIMEOUT_SECONDS = 30.0
HOSTED_EMBEDDING_RETRIES = 2
HOSTED_EMBEDDING_BATCH_TEXTS = 256
# OpenAI's embeddings limits: 8192 tokens per input, 300k per request (kept a margin under both).
HOSTED_EMBEDDING_MAX_INPUT_TOKENS = 8191
HOSTED_EMBEDDING_MAX_REQUEST_TOKENS = 290_000
QUERY_EMBEDDING_TTL_SECONDS = 60
FAST_RECALL_MAX_TOKENS = 32
PRECOMPUTED_RECALL_LIMIT = 8
PRECOMPUTED_RECALL_TTL = 86_400
# Outside MEMORY_SEARCH_CACHE_PATTERN: ingestion wipes that seconds after a turn.
PRECOMPUTED_RECALL_KEY = "user:{user_id}:recall_next:{conversation_id}"

# Optimistic per-user counter mirroring count_live_memories, so the free-cap
# check avoids a Postgres COUNT on the hot path. 24h TTL so any drift self-heals
# on expiry; maintained by INCR/DECR at every mutation site (app/memory/cap_counter.py).
MEMORY_LIVE_COUNT_CACHE_KEY = "user:{user_id}:memory:live_count"
MEMORY_LIVE_COUNT_CACHE_TTL = 86_400

# How long a `state` fact stays live before the nightly sweep forgets it. State
# has no natural expiry the extractor could name ("18 workflows active"), so
# ingestion stamps a flat window; two months balances re-assertion vs. staleness.
STATE_FACT_TTL_DAYS = 60

# Agenda items are facts with ``shelf_life=task``: a commitment with a date is
# useless long after it, but an undated intention deserves a longer leash than
# a state value before the sweep drops it.
AGENDA_ITEM_TTL_DAYS = 90
# How long a dated item outlives its day: long enough to ask how it went, or hear it slipped.
AGENDA_OVERDUE_GRACE_DAYS = 7
# A pattern ("usually orders Thai on Fridays") is concluded from this many things the user
# did, on as many different days. Two is a coincidence.
PATTERN_MIN_EVIDENCE = 3
# Below this there is nothing to see a pattern in, so no model is asked.
PATTERN_MIN_MEMORIES = 8
PATTERN_LOOKBACK_DAYS = 120
PATTERN_SOURCE_LIMIT = 200
PATTERNS_PER_RUN = 5
# Users one night looks at, and how many at once; the rest are looked at when they next say something.
PATTERN_USERS_PER_RUN = 500
PATTERN_USER_CONCURRENCY = 4

# Category folder every agenda item files under (it is also a real folder in
# the taxonomy the extraction prompt offers).
AGENDA_CATEGORY_PATH = "agenda"
# How many agenda items the always-injected block renders (the rest stay
# searchable). Sized so a real backlog arrives whole rather than cut to a
# handful — a commitment the agent cannot see is one it silently drops.
AGENDA_INJECTED_ITEM_CAP = 30

# Reconciliation looks at this many nearest existing memories per new fact —
# with 5, older duplicates fell outside the window and stayed live forever,
# since reconciliation could only ever supersede the newest.
RECONCILE_CANDIDATES = 15

# How many recent facts are shown to the extractor as "do NOT re-extract".
RECENT_FACTS_LIMIT = 10

# Near-duplicate gate for journal entries (difflib ratio): one production day
# carried the same discussion five times, reworded. Calibrated: rewordings
# score 0.91-0.95, distinct events 0.40 and below, so 0.85 drops spam with margin.
EPISODE_ENTRY_DEDUPE_RATIO = 0.85

# The tool a user's "forget that" runs: what they said up to it is never learned or searched again.
FORGET_MEMORY_TOOL = "forget_memory"

# Per-thread high-water mark for passive ingestion (last extracted message id).
# Without it the whole thread was re-sent every turn — one production
# conversation with 152 checkpoints re-extracted the transcript ~76 times.
MEMORY_INGEST_MARK_KEY = "user:{user_id}:memory:ingested:{thread_id}"
# The mark only has to outlive the gap between two turns of one conversation.
# Losing it degrades to a full re-ingest (the old behaviour), never to a lost
# disclosure, so a generous month is the right side to err on.
MEMORY_INGEST_MARK_TTL = 30 * 86_400
# One ingestion per thread, and one reconcile-and-store per user, at a time: two that overlap
# each miss what the other is storing and keep the same fact twice. Extraction runs 12s at p95.
MEMORY_INGEST_LOCK_KEY = "user:{user_id}:memory:ingest_lock:{thread_id}"
MEMORY_WRITE_LOCK_KEY = "user:{user_id}:memory:write_lock"
MEMORY_LOCK_LEASE_SECONDS = 30
MEMORY_LOCK_RENEW_SECONDS = 10
MEMORY_LOCK_ACQUIRE_TIMEOUT_SECONDS = 60
MEMORY_LOCK_MAX_HOLD_SECONDS = 180
# How many already-ingested messages ride along ahead of the delta so a new
# message that only makes sense in context ("yes, that one") still resolves.
MEMORY_DELTA_CONTEXT_MESSAGES = 6

# Worth-learning gate for conversational ingestion. No message-count or
# tool-call gating (a single disclosure must be remembered): any user message
# with at least this many characters is ingested; trivial turns cost nothing.
MIN_USER_CONTENT_CHARS = 8

# Max LIVE memory facts a free user may accumulate; pro is uncapped. At the
# cap, NEW inserts are skipped (silently, or with an upsell card for add_memory);
# UPDATES still apply. Pricing-card copy derives from this in scripts/payment_setup.py.
FREE_MEMORY_FACT_LIMIT = 50  # TUNE

# Headroom below FREE_MEMORY_FACT_LIMIT within which the cached live count is
# NOT trusted: the free-cap check takes an authoritative COUNT instead, so a
# batch near the cap can never overshoot the hard maximum on stale/drifted cache.
FREE_MEMORY_CAP_COUNT_SAFETY_MARGIN = 10

# Max length of an agent/user-supplied forget reason (matches the DB column).
FORGET_REASON_MAX_CHARS = 200
# What may give away a subject the user wants forgotten: up to this many notes, messages and
# exchanges each, read by a model that picks. A fact restated weighs more than a wide net.
FORGET_CANDIDATES = 40
FORGET_MIN_SIMILARITY = 0.25
FORGET_SHOWN_CHARS = 600

# Consolidation (core-doc rewriting) is debounced per user: every ingestion
# merges its affected doc types into a Redis pending set, and a single
# in-process waiter rewrites the docs once the debounce window elapses.
CONSOLIDATION_DEBOUNCE_SECONDS = 120
CONSOLIDATION_PENDING_KEY = "user:{user_id}:memory:consolidate:pending"
CONSOLIDATION_PENDING_TTL = 3600
# An experience is worth a line in user.md only when it defines them (a wedding, a move):
# the extractor scores those 0.9+. A museum visit stays one search away.
CORE_EXPERIENCE_MIN_IMPORTANCE = 0.85
# Safety valve, not a window: user.md/people.md re-derive from EVERY live fact,
# since a freshest-50 rewrite could never be contradicted by the fact it
# corrupted ("Khyati Sheth, Oct 19 2022" became "Khyal Shetal, Oct 19 2026").
CONSOLIDATION_FACTS_LIMIT = 500
# Hard cap on a core document, enforced after rewrite (one retry, then the
# previous version stands) — prompt-only enforcement let agenda.md reach 4,886.
# Matches CORE_CONTEXT_SECTION_MAX_CHARS to avoid trimming or clipping documents.
DOCUMENT_TARGET_MAX_CHARS = 4000

# /workspace/memory projection: journal pages older than this are dropped
# from the on-disk view (Postgres keeps the full history).
PROJECTION_JOURNAL_DAYS = 30

# Core-document preview length on the settings-UI overview screen.
DOCUMENT_PREVIEW_CHARS = 280

# Wall-clock format for timestamped episode journal entries.
EPISODE_ENTRY_TIME_FORMAT = "%H:%M"

# Always-injected "recent activity": today is shown as its most recent few raw
# entries (continuity), never the whole day. Past days collapse to their
# one-line rollover summary. The full journal stays available via search.
RECENT_ACTIVITY_ENTRY_CAP = 6

# Category folders form a real directory tree; deep enough to segregate
# ("preferences/restaurants"), shallow enough to browse. Paths deeper than
# this are truncated at ingestion.
CATEGORY_PATH_MAX_DEPTH = 3

# Max transcript size fed to the extraction LLM; over the cap, keep head+tail
# and drop the middle. Sized so a ~100k-char session survives whole: a smaller
# cap made the window SLIDE every turn, breaking the byte-prefix cache (measured ~30% hit rate).
EXTRACTION_TRANSCRIPT_MAX_CHARS = 100_000
EXTRACTION_TRANSCRIPT_HEAD_CHARS = 40_000
EXTRACTION_TRANSCRIPT_TAIL_CHARS = 60_000

# Default importance assigned to a fact when the extractor omits it.
DEFAULT_MEMORY_IMPORTANCE = 0.5

#: Facts one reconcile call decides; more are decided by several calls at once. A chat turn
#: rarely has this many, so it still makes one.
RECONCILE_FACTS_PER_CALL = 8
#: Earlier facts of the same list one fact is compared with, to find what the list says twice.
REPEAT_CANDIDATES = 5
#: Database calls one ingestion makes at once, of the 10 connections every user shares.
INGEST_DB_CONCURRENCY = 4

# Agent-tool payloads streamed to the frontend (``memory_data`` events) cap
# text so chat payloads stay small; the settings UI fetches full content.
MEMORY_TOOL_CONTENT_MAX_CHARS = 400
MEMORY_TOOL_DOCUMENT_MAX_CHARS = 4000

# GET /memory/episodes: default lookback window and the hard range cap.
MEMORY_EPISODES_DEFAULT_DAYS = 14
MEMORY_EPISODES_MAX_RANGE_DAYS = 90

# Relevance cutoff: keep only candidates whose PRE-boost blended relevance is
# at least this fraction of the pool's best. Blend is 0.6*sigmoid(rerank logit)
# + 0.4*(cosine/best cosine): real matches cluster ~0.85-1.0, tail below 0.4.
RELEVANCE_DROPOFF_RATIO = 0.4

# Request-body length caps. A memory is one atomic fact, so it stays short;
# a core document is a living markdown page, so it gets far more room.
MEMORY_CONTENT_MAX_CHARS = 10_000
MEMORY_DOCUMENT_CONTENT_MAX_CHARS = 50_000
CATEGORY_PATH_MAX_CHARS = 120

# What another assistant remembers about the user, pasted into settings. Small parts, all
# read at once: a call takes as long as the facts it writes out, and a long list handed over
# whole comes back with some missing.
MEMORY_IMPORT_MAX_CHARS = 60_000
MEMORY_IMPORT_PART_CHARS = 1_500
MEMORY_IMPORT_TASK = "import_memories"
#: The rate-limit bucket an import spends from; the route and config/rate_limits.py read it here.
MEMORY_IMPORT_FEATURE_KEY = "memory_import"
#: How long the settings page can still read how an import ended.
MEMORY_IMPORT_RESULT_TTL_SECONDS = 3600

# Canonical UUID-string pattern for memory-id path parameters.
UUID_PATH_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


class MemoryKind(StrEnum):
    """What a memory row represents."""

    FACT = "fact"
    EXPERIENCE = "experience"


class MemoryShelfLife(StrEnum):
    """How long an extracted assertion stays true — decides where it is stored.

    TASK and JOURNAL never reach the memories table: the extractor uses
    them to route a commitment to the agenda and an event (or something GAIA
    itself produced) to the journal, instead of freezing either as a fact.
    """

    DURABLE = "durable"
    STATE = "state"
    TASK = "task"
    JOURNAL = "journal"


class MemoryRelationType(StrEnum):
    """How a memory version relates to its parent in the supersession chain."""

    UPDATES = "updates"
    EXTENDS = "extends"
    DERIVES = "derives"


class MemoryEntityType(StrEnum):
    """What kind of thing a named entity is."""

    PERSON = "person"
    PLACE = "place"
    ORGANIZATION = "organization"
    PROJECT = "project"
    TOPIC = "topic"
    OTHER = "other"


class ReconcileOutcome(StrEnum):
    """LLM verdict on how a newly extracted fact relates to an existing memory."""

    NEW = "NEW"
    UPDATES = "UPDATES"
    EXTENDS = "EXTENDS"
    DUPLICATE = "DUPLICATE"


class MemoryDocType(StrEnum):
    """Core markdown documents maintained per user."""

    USER_MD = "user_md"
    MEMORY_MD = "memory_md"
    AGENDA_MD = "agenda_md"
    PEOPLE_MD = "people_md"


# On-disk filenames for the core documents in the /workspace/memory projection.
MEMORY_DOC_FILENAMES: dict[MemoryDocType, str] = {
    MemoryDocType.USER_MD: "user.md",
    MemoryDocType.MEMORY_MD: "memory.md",
    MemoryDocType.AGENDA_MD: "agenda.md",
    MemoryDocType.PEOPLE_MD: "people.md",
}

# Stands in for what a document lost when it overran its budget. Fixed text, so
# the notice never itself grows with the content it replaces.
CORE_CONTEXT_TRUNC_MARKER = "\n…[document clipped to bound prompt size]…\n"

# Per-section bounds: a single head/tail cut let an oversized agenda eat the
# journal, so each section has its own budget. A runaway backstop, NOT a diet —
# bounds sit above a healthy document (measured: agenda.md reached 4,886).
CORE_CONTEXT_SECTION_MAX_CHARS: dict[MemoryDocType, int] = {
    MemoryDocType.USER_MD: 4_000,
    MemoryDocType.MEMORY_MD: 4_000,
    MemoryDocType.AGENDA_MD: 3_000,
}


class MemoryImportStatus(StrEnum):
    """How far an import of another assistant's memories has got."""

    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class MemorySourceType(StrEnum):
    """Where a memory was ingested from."""

    CONVERSATION = "conversation"
    TOOL = "tool"
    EMAIL = "email"
    MANUAL = "manual"
    MIGRATION = "migration"


# --- One-time memory backfill (daily cron `backfill_active_users`) ----------
# Users created before the memory pipeline shipped never went through
# memory_node; a daily cron seeds them once. SET TO THE PRODUCTION DEPLOY DATE.
MEMORY_BACKFILL_ELIGIBLE_BEFORE = datetime(2026, 6, 15, tzinfo=UTC)
# Per-run cap so the backlog drains over several days instead of spiking the
# extraction LLM (the marker makes each run resume where the last left off).
MEMORY_BACKFILL_MAX_USERS_PER_RUN = 50
# Most-recent conversations replayed per user.
MEMORY_BACKFILL_MAX_CONVERSATIONS = 100
