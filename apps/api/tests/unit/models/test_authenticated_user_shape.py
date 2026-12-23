"""AuthenticatedUser must not drift from UserDocument.

build_user_context() copies every UserDocument field into the auth context
and layers the auth-context fields on top, and GET /me serves that object, so
AuthenticatedUser has to stay a superset of the document's fields. It can't
simply BE UserDocument: the auth context adds fields the document doesn't have
(auth_provider, the per-path flags) and is frozen and closed.

That leaves the field list duplicated, so this test is the guard: add a field to
UserDocument without adding it here (and to build_user_context) and CI fails
instead of the model silently going stale.
"""

from pydantic import ValidationError
import pytest

from app.models.user_models import AuthenticatedUser, UserDocument
from app.utils.auth_utils import build_user_context
from tests.helpers import unchecked
from tests.user_document_factories import user_document_sample_values

# Set by build_user_context(), not present on the document.
AUTH_CONTEXT_ONLY_KEYS = {
    "user_id",
    "auth_provider",
    "impersonated",
    # The WorkOS admin who started this session, from the session itself.
    "impersonator",
    "bot_authenticated",
    "dev_bypass",
}

# `id` exists on StoredDocument; build_user_context carries it as `user_id`.
DOCUMENT_KEYS_NOT_PROPAGATED = {"id"}


def test_authenticated_user_covers_every_user_document_field() -> None:
    doc_fields = set(UserDocument.model_fields) - DOCUMENT_KEYS_NOT_PROPAGATED
    auth_keys = set(AuthenticatedUser.model_fields)

    missing = doc_fields - auth_keys
    assert not missing, (
        f"UserDocument gained {sorted(missing)} but AuthenticatedUser did not. "
        "build_user_context carries the whole document into request.state.user, "
        "so any new document field must be declared on AuthenticatedUser too."
    )


def test_authenticated_user_declares_no_unknown_fields() -> None:
    """Every field is either a document field (stored or computed) or a known auth-context field."""
    doc_fields = set(UserDocument.model_fields) | set(UserDocument.model_computed_fields)
    auth_keys = set(AuthenticatedUser.model_fields)

    unexplained = auth_keys - doc_fields - AUTH_CONTEXT_ONLY_KEYS
    assert not unexplained, (
        f"AuthenticatedUser declares {sorted(unexplained)}, which is neither a "
        "UserDocument field nor a documented auth-context key. Either it was "
        "removed from UserDocument (delete it here too) or it needs adding to "
        "AUTH_CONTEXT_ONLY_KEYS with a reason."
    )


def test_build_user_context_copies_every_document_field() -> None:
    """A field build_user_context forgets to copy is declared yet never set, the drift this guards."""
    values = user_document_sample_values()
    doc = UserDocument.model_validate({"id": "507f1f77bcf86cd799439011", **values})

    user = build_user_context(doc, auth_provider="workos")

    assert user.user_id == "507f1f77bcf86cd799439011"
    for name, value in values.items():
        assert getattr(user, name) == value, f"build_user_context dropped {name}"


def test_authenticated_user_is_frozen_and_closed() -> None:
    user = AuthenticatedUser(user_id="u1")
    with pytest.raises(ValidationError):
        unchecked(user).user_id = "u2"
    with pytest.raises(ValidationError):
        AuthenticatedUser.model_validate({"user_id": "u1", "_id": "legacy"})
    assert user.with_timezone("Asia/Kolkata").timezone == "Asia/Kolkata"
    assert user.timezone is None


def test_every_auth_context_key_is_actually_set_somewhere() -> None:
    """The auth-context keys must be real — not aspirational."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[3] / "app"
    haystack = "\n".join(p.read_text() for p in src.rglob("*.py") if "test" not in p.name)
    for key in sorted(AUTH_CONTEXT_ONLY_KEYS):
        assert f'"{key}"' in haystack or f"{key}=" in haystack, (
            f"AuthenticatedUser declares auth-context key {key!r} but nothing in "
            "app/ ever sets it — either it is dead or it was renamed."
        )
