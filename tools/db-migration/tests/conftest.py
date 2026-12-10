"""The migration tool's tests import the app's models, so they boot its settings offline first.

The few tests that need Mongo's own behaviour (index reuse, BSON round-trips) take local_mongo:
they run with MIGRATION_TEST_MONGO=1, fail when opted in but no Mongo answers, and skip otherwise.
"""

from collections.abc import Iterator
import importlib
import os

from pymongo import MongoClient
from pymongo.errors import PyMongoError
import pytest

importlib.import_module("tests.offline_env")

LOCAL_MONGO_URI = "mongodb://localhost:27017"
OPT_IN = "MIGRATION_TEST_MONGO"
PROBE_TIMEOUT_MS = 2000


@pytest.fixture
def local_mongo() -> Iterator[MongoClient[dict[str, object]]]:
    if os.environ.get(OPT_IN) != "1":
        pytest.skip(f"needs a local Mongo: run with {OPT_IN}=1")
    client: MongoClient[dict[str, object]] = MongoClient(
        LOCAL_MONGO_URI, serverSelectionTimeoutMS=PROBE_TIMEOUT_MS
    )
    try:
        client.admin.command("ping")
    except PyMongoError as error:
        pytest.fail(f"{OPT_IN}=1 but no Mongo answers at {LOCAL_MONGO_URI}: {error}")
    yield client
    client.close()
