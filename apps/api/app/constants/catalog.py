"""The discovery catalog: the tool and trigger documents agents search semantically."""

from pathlib import Path

from app.constants.memory import HOSTED_EMBEDDING_MODEL, LOCAL_EMBEDDING_MODEL

CATALOG_STORE_PROVIDER = "catalog_store"
CATALOG_EMBEDDINGS_PROVIDER = "catalog_embeddings"

# The catalog's embeddings when a Google key is configured; the local model otherwise.
GEMINI_EMBEDDING_MODEL = "models/gemini-embedding-001"
# A rate-limited or 5xx query embed is retried this often, the jittered wait doubling to the cap:
# about 3.5s at most on the reply path, against losing every search one retrieve_tools fans out.
GEMINI_EMBED_QUERY_RETRIES = 3
GEMINI_EMBED_QUERY_RETRY_MIN_SECONDS = 0.5
GEMINI_EMBED_QUERY_RETRY_MAX_SECONDS = 4.0

# The catalog's namespaces that are not an integration's tool space.
SUBAGENTS_NAMESPACE = "subagents"
TRIGGERS_NAMESPACE = "workflow_triggers"
KNOWLEDGE_NAMESPACE = "gaia_knowledge"

# GAIA's own knowledge base: the docs page the API image ships, chunked by heading.
# The repo root in a checkout and /app in the image.
GAIA_KNOWLEDGE_PATH = Path(__file__).resolve().parents[4] / "docs" / "GAIA.md"
# A heading section shorter than this carries no answer by itself and is not indexed.
KNOWLEDGE_MIN_SECTION_CHARS = 50
# Below this a section is not about what was asked. Per embedder, each keeps 21 of 24 questions
# about GAIA; of 140 everyday requests 8%, 31% and 47% still get a section (2026-12-24).
KNOWLEDGE_MIN_SIMILARITY = {
    GEMINI_EMBEDDING_MODEL: 0.655,
    HOSTED_EMBEDDING_MODEL.name: 0.33,
    LOCAL_EMBEDDING_MODEL.name: 0.555,
}

# Documents embedded and written per request: the ~1.6k-tool catalog lands in a handful of
# commits, so a failure part-way keeps what was written and the next boot resumes the diff.
CATALOG_WRITE_CHUNK_DOCS = 256

# Toolkits the startup warmup fetches at once. Each fetch holds a toolkit's full schemas
# and grows the default executor by a thread, and neither goes back to the OS afterwards.
CATALOG_WARMUP_CONCURRENCY = 4

# Cross-replica seed lock: on a cold catalog every replica would otherwise embed all of it at
# once (N x embedding cost). A follower that cannot acquire within the window runs the
# idempotent seed unsynchronized.
CATALOG_SEED_LOCK_KEY_PREFIX = "lock:catalog:seed:"
CATALOG_SEED_LOCK_LEASE_SECONDS = 30
CATALOG_SEED_LOCK_RENEW_SECONDS = 10
CATALOG_SEED_LOCK_ACQUIRE_TIMEOUT_SECONDS = 120
# Hard cap on renewal: past this the lease expires so a wedged seed cannot block every
# replica's indexing forever. Well above the real embedding time of the whole catalog.
CATALOG_SEED_LOCK_MAX_HOLD_SECONDS = 300
