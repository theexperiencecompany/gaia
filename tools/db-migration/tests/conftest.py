"""The migration tool's tests import the app's models, so they boot its settings offline first."""

import importlib

importlib.import_module("tests.offline_env")
