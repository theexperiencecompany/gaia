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


class ChromaProviderKey(StrEnum):
    """Lazy-loader registry keys of the Chroma clients and the embeddings they index with."""

    CLIENT = "chromadb_client"
    CONSTRUCTOR = "chromadb_constructor"
    LANGCHAIN = "langchain_chroma"
    EMBEDDINGS = "google_embeddings"


CHROMA_COLLECTION_SUFFIX = os.getenv("GAIA_CHROMA_COLLECTION_SUFFIX", "")

# The embeddings of the collections still in ChromaDB, when a Google key is configured.
GEMINI_EMBEDDING_MODEL = "models/gemini-embedding-001"
# A rate-limited or 5xx query embed is retried this often, the jittered wait doubling to the cap:
# about 3.5s at most on the reply path, against losing every search one retrieve_tools fans out.
GEMINI_EMBED_QUERY_RETRIES = 3
GEMINI_EMBED_QUERY_RETRY_MIN_SECONDS = 0.5
GEMINI_EMBED_QUERY_RETRY_MAX_SECONDS = 4.0
