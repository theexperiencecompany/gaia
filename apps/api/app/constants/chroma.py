"""ChromaDB collection naming, shared by every feature that owns a collection.

One Chroma process can be shared by several concurrent test lanes (see
scripts/ci/test-services.sh), and Chroma has no database/namespace
concept — collections are a single flat namespace per server. So the *name* is
the namespace: GAIA_CHROMA_COLLECTION_SUFFIX is appended to every
collection GAIA creates, which is what keeps lane r0's notes_r0 from
being wiped by lane r1's teardown.

The suffix also predates that use: it separates runs that embed with different
models/dimensions, which cannot share a collection. Empty (the default) is the
production naming, so unset envs reproduce the historical names byte for byte.
"""

from enum import StrEnum
import os

from app.constants.cache import ONE_HOUR_TTL


class ChromaProviderKey(StrEnum):
    """Lazy-loader registry keys of the Chroma clients and the embeddings they index with."""

    CLIENT = "chromadb_client"
    CONSTRUCTOR = "chromadb_constructor"
    LANGCHAIN = "langchain_chroma"
    EMBEDDINGS = "google_embeddings"


CHROMA_COLLECTION_SUFFIX = os.getenv("GAIA_CHROMA_COLLECTION_SUFFIX", "")

# Vector collections not owned by the memory engine (app/constants/memory.py)
# or the files feature (app/constants/files.py).
CHROMA_NOTES_COLLECTION = "notes" + CHROMA_COLLECTION_SUFFIX
CHROMA_CANVAS_COLLECTION = "gaia_canvas" + CHROMA_COLLECTION_SUFFIX

# The gaia_knowledge corpus snapshot is reloaded after this long. In-process
# writes drop the snapshot directly; a re-populate from the offline script is a
# separate process and is picked up within this TTL, the cross-process bound.
GAIA_KNOWLEDGE_SNAPSHOT_TTL_SECONDS = ONE_HOUR_TTL

# The embeddings of the collections still in ChromaDB, when a Google key is configured.
GEMINI_EMBEDDING_MODEL = "models/gemini-embedding-001"
# A rate-limited or 5xx query embed is retried this often, the jittered wait doubling to the cap:
# about 3.5s at most on the reply path, against losing every search one retrieve_tools fans out.
GEMINI_EMBED_QUERY_RETRIES = 3
GEMINI_EMBED_QUERY_RETRY_MIN_SECONDS = 0.5
GEMINI_EMBED_QUERY_RETRY_MAX_SECONDS = 4.0
