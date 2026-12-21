"""The session fence: a credential survives only by declaration, and a fake never overwrites a declared live key."""

from tests.conftest import fence_credentials

_REAL = "AIza-real-looking-key"  # pragma: allowlist secret
_FAKE = "sk-hermetic-test-key-not-real"  # pragma: allowlist secret


def test_a_declared_google_key_reaches_a_real_model_run() -> None:
    """Regression: mise eval:browser died on API_KEY_INVALID because the fake replaced the exported key."""
    environ = {"GOOGLE_API_KEY": _REAL}

    fence_credentials(environ, frozenset({"GOOGLE_API_KEY"}))

    assert environ["GOOGLE_API_KEY"] == _REAL


def test_an_undeclared_google_key_is_replaced_by_its_fake() -> None:
    environ = {"GOOGLE_API_KEY": _REAL}

    fence_credentials(environ, frozenset())

    assert environ["GOOGLE_API_KEY"] == _FAKE


def test_a_declared_but_unset_google_key_still_gets_its_fake() -> None:
    environ: dict[str, str] = {}

    fence_credentials(environ, frozenset({"GOOGLE_API_KEY"}))

    assert environ["GOOGLE_API_KEY"] == _FAKE


def test_an_undeclared_credential_is_blanked() -> None:
    environ = {"OPENAI_API_KEY": "sk-live"}  # pragma: allowlist secret

    fence_credentials(environ, frozenset())

    assert environ["OPENAI_API_KEY"] == ""
