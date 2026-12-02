"""The credential key settings load from their own env names and from the MCP_ENCRYPTION_KEY* names self-hosters already set."""

import pytest

from app.config.settings import Settings

pytestmark = pytest.mark.unit

OLD_KEY = "b2xkLWtleS1vbGQta2V5LW9sZC1rZXktb2xkLWtleTA="
NEW_KEY = "bmV3LWtleS1uZXcta2V5LW5ldy1rZXktbmV3LWtleTA="


def _settings() -> Settings:
    return Settings(MONGO_DB="gaia", REDIS_URL="redis://localhost:6379")


def _clear(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("KEY", "KEYS", "KEY_ID"):
        monkeypatch.delenv(f"CREDENTIAL_ENCRYPTION_{name}", raising=False)
        monkeypatch.delenv(f"MCP_ENCRYPTION_{name}", raising=False)


@pytest.mark.parametrize("prefix", ["CREDENTIAL", "MCP"])
def test_each_env_name_loads_the_key_ring_settings(
    monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv(f"{prefix}_ENCRYPTION_KEY", NEW_KEY)
    monkeypatch.setenv(f"{prefix}_ENCRYPTION_KEYS", f'{{"2": "{OLD_KEY}"}}')
    monkeypatch.setenv(f"{prefix}_ENCRYPTION_KEY_ID", "2")

    loaded = _settings()

    assert loaded.CREDENTIAL_ENCRYPTION_KEY == NEW_KEY
    assert loaded.CREDENTIAL_ENCRYPTION_KEYS == {2: OLD_KEY}
    assert loaded.CREDENTIAL_ENCRYPTION_KEY_ID == 2


def test_the_old_name_wins_when_both_are_set_so_an_install_keeps_its_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv("MCP_ENCRYPTION_KEY", OLD_KEY)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", NEW_KEY)

    assert _settings().CREDENTIAL_ENCRYPTION_KEY == OLD_KEY
