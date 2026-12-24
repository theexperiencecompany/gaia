"""orjson is unpatched (CVE-2026-111182, -111189, -120506): what imports it must get the patched fork."""

from importlib import metadata

import langgraph.store.postgres.base as postgres_store
import pytest


def test_the_vulnerable_package_is_not_installed() -> None:
    with pytest.raises(metadata.PackageNotFoundError):
        metadata.version("orjson")


def test_a_library_that_imports_orjson_keeps_an_attackers_key_apart_from_a_cached_one() -> None:
    library_json = vars(postgres_store)["orjson"]
    library_json.loads(b'{"admin":false}')

    # This key's hash collides with "admin", which orjson then returns in its place.
    colliding = "group:tkim2bobgfja6gmln7n"
    assert library_json.loads(f'{{"{colliding}":true}}') == {colliding: True}
