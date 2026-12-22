"""Auth gates: the dev bypass, instance admin and OAuth redirect rules.

Rules: (1) the dev tools (auth bypass, dev router) exist only on a development deployment, and
production never runs local auth (config/deployment.py:171-190); (2) instance setup and member
management answer 403 to anyone without the admin role and to everyone unless local auth is the
provider (api/v1/dependencies/instance_admin.py:23); (3) a redirect path the OAuth flows accept
keeps the browser on GAIA's own frontend (services/oauth/oauth_state_service.py:144).
Why: a misconfigured env var must not log every visitor in as one user, a non-admin must not take
over an instance, and an OAuth link must not become an open redirect on heygaia.io.
"""

from collections.abc import Coroutine
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Literal
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.api.v1.dependencies import instance_admin
from app.config.deployment import (
    BlobStoreKind,
    DeploymentKind,
    InvalidDeploymentError,
    deployment_profile,
)
from app.constants.auth import InstanceRole
from app.services.oauth.oauth_state_service import is_safe_redirect_path

FRONTEND = "https://app.gaia.test"


def _returned(coroutine: Coroutine[object, object, object]) -> object:
    """Run a coroutine that never awaits to its return value, with no event loop."""
    try:
        coroutine.send(None)
    except StopIteration as done:
        return done.value
    raise AssertionError("the dependency awaited something")


def dev_tools_only_on_development(
    kind: DeploymentKind,
    auth_mode: Literal["workos", "local"],
    unlimited_usage: bool,
    local_code_sandbox: bool,
    blob_store: BlobStoreKind | None,
) -> None:
    """Check no deployment but development enables dev tools, and production never boots local auth."""
    assert blob_store is None or blob_store in tuple(BlobStoreKind)
    try:
        profile = deployment_profile.__wrapped__(
            kind,
            auth_mode,
            unlimited_usage=unlimited_usage,
            local_code_sandbox=local_code_sandbox,
            blob_store=blob_store,
        )
    except InvalidDeploymentError:
        return
    assert profile.dev_tools == (kind is DeploymentKind.DEVELOPMENT)
    assert not (kind is DeploymentKind.PRODUCTION and profile.local_auth)


def only_a_local_admin_passes_the_instance_gate(
    local_auth: bool, role: InstanceRole | None
) -> None:
    """Check the instance-admin dependency lets exactly a local-auth admin through, else 403."""
    assert role is None or role in tuple(InstanceRole)
    user = SimpleNamespace(role=role)
    deployment = SimpleNamespace(local_auth=local_auth)
    with patch.object(instance_admin, "settings", SimpleNamespace(deployment=deployment)):
        try:
            passed = _returned(instance_admin.require_instance_admin(user)) is user
            refused = False
        except HTTPException as error:
            passed, refused = False, error.status_code == 403
    assert passed == (local_auth and role is InstanceRole.ADMIN)
    assert passed or refused


def an_accepted_redirect_stays_on_the_frontend(path: str) -> None:
    """Check a path the OAuth flows accept, as a Location value, never leaves the frontend's host."""
    assert len(path) <= 6
    if not is_safe_redirect_path(path):
        return
    target = urlsplit(urljoin(FRONTEND + "/start", path))
    assert (target.scheme, target.netloc) == ("https", "app.gaia.test")
