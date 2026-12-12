"""The bounded retry for a repository call whose failure costs more than a few seconds of waiting."""

from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from app.constants.db import (
    TRANSIENT_STORE_RETRY_ATTEMPTS,
    TRANSIENT_STORE_RETRY_INITIAL_SECONDS,
    TRANSIENT_STORE_RETRY_MAX_SECONDS,
)
from app.db.repositories.errors import RepositoryError

# Iterate a .copy() per call: a tenacity controller carries per-call state.
# Re-raises the last RepositoryError once the attempts run out.
TRANSIENT_STORE_RETRY = AsyncRetrying(
    stop=stop_after_attempt(TRANSIENT_STORE_RETRY_ATTEMPTS),
    wait=wait_exponential_jitter(
        initial=TRANSIENT_STORE_RETRY_INITIAL_SECONDS, max=TRANSIENT_STORE_RETRY_MAX_SECONDS
    ),
    retry=retry_if_exception_type(RepositoryError),
    reraise=True,
)
