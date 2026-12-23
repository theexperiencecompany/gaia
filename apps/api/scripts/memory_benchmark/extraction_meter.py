"""Counting what the memory module's own model calls spend during a benchmark or eval."""

from unittest.mock import patch

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables import RunnableConfig

from app.memory import extraction


def meter_extraction(meter: BaseCallbackHandler) -> None:
    """Attach meter to every extraction, reconcile, answer and judge call for the rest of the process."""
    unmetered = extraction._silent_config

    def metered(user_id: str) -> RunnableConfig:
        return {**unmetered(user_id), "callbacks": [meter]}

    patch.object(extraction, "_silent_config", metered).start()
