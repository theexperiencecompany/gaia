"""The migration tool's tests import the app's models, so they boot its settings offline first."""

import importlib
import os

import pytest

importlib.import_module("tests.offline_env")

LOCAL_MONGO_URI = "mongodb://localhost:27017"
_OPT_IN = "USE_REAL_SERVICES"


@pytest.fixture(scope="session")
def local_mongo_uri() -> str:
    """Return the local MongoDB's URI for a test that needs a real server.

    The lane runs with no MongoDB, so a test on one runs only when USE_REAL_SERVICES=1 says
    a server is up; then a dead server fails the test instead of skipping it.
    """
    if os.environ.get(_OPT_IN, "0") != "1":
        pytest.skip(f"needs a real MongoDB at {LOCAL_MONGO_URI}: set {_OPT_IN}=1 with one running")
    return LOCAL_MONGO_URI
