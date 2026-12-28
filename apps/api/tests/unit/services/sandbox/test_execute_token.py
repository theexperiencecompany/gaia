"""Sandbox execute tokens — the ONLY auth on the code-mode callback route.

A forgeable/eternal token would let arbitrary sandbox code run any tool as any
user, so tamper, expiry and unconfigured-secret all fail loud.
"""

import base64
import json
from unittest.mock import patch

from pydantic import ConfigDict, ValidationError
import pytest

from app.config.settings import settings
from app.constants.chat import TemporaryChat
from app.constants.execute import SANDBOX_EXECUTE_TOKEN_SECRET_MIN_CHARS
from app.models.execute_models import AllowedEffect, ConnectedApp
from app.services.sandbox import execute_token
from app.services.sandbox.execute_token import (
    AppRun,
    ExecuteGrant,
    SandboxExecuteClaims,
    SandboxRunClaims,
    mint_execute_token,
    verify_sandbox_token,
)
from app.utils.errors import AppError
from tests.helpers import signed_sandbox_token

SECRET = "unit-test-secret-0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def _secret():
    with patch.object(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", SECRET):
        yield


@pytest.mark.unit
class TestExecuteToken:
    def test_round_trip_preserves_claims(self) -> None:
        token = mint_execute_token(
            ExecuteGrant(
                effect=AllowedEffect.READ_WRITE,
                apps_read_only=False,
                user_id="u1",
                run_id="run-9",
                stream_id="s7",
                workflow_id="wf7",
                scoped_tool_names=None,
                app=None,
            ),
            ttl_seconds=60,
        )
        claims = verify_sandbox_token(token, SandboxExecuteClaims)
        assert claims.user_id == "u1"
        assert claims.run_id == "run-9"
        assert claims.stream_id == "s7"
        assert claims.workflow_id == "wf7"

    def test_tampered_signature_is_rejected(self) -> None:
        token = mint_execute_token(
            ExecuteGrant(
                effect=AllowedEffect.READ_WRITE,
                apps_read_only=False,
                user_id="u1",
                run_id="run-9",
                scoped_tool_names=None,
                app=None,
            ),
            ttl_seconds=60,
        )
        payload, _, signature = token.partition(".")
        flipped = ("0" if signature[0] != "0" else "1") + signature[1:]
        with pytest.raises(AppError) as err:
            verify_sandbox_token(f"{payload}.{flipped}", SandboxExecuteClaims)
        assert err.value.status_code == 401
        # The sandbox client relays this envelope to the agent as the reason and the remedy.
        assert (err.value.message, err.value.why, err.value.fix) == (
            "Invalid sandbox execute token",
            "signature mismatch, malformed payload, or expired",
            "Re-run the bash command; each run mints a fresh short-lived token",
        )

    @pytest.mark.parametrize(
        "token",
        [
            pytest.param("cGF5bG9hZA.s\u00efgnature", marks=pytest.mark.regression),
            "p\u00e4yload.signature",
        ],
    )
    def test_a_token_with_a_non_ascii_character_is_rejected(self, token: str) -> None:
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401

    def test_tampered_payload_is_rejected(self) -> None:
        token = mint_execute_token(
            ExecuteGrant(
                effect=AllowedEffect.READ_WRITE,
                apps_read_only=False,
                user_id="u1",
                run_id="run-9",
                scoped_tool_names=None,
                app=None,
            ),
            ttl_seconds=60,
        )
        other = mint_execute_token(
            ExecuteGrant(
                effect=AllowedEffect.READ_WRITE,
                apps_read_only=False,
                user_id="attacker",
                run_id="run-9",
                scoped_tool_names=None,
                app=None,
            ),
            ttl_seconds=60,
        )
        spliced = other.partition(".")[0] + "." + token.partition(".")[2]
        with pytest.raises(AppError):
            verify_sandbox_token(spliced, SandboxExecuteClaims)

    def test_expired_token_is_rejected(self) -> None:
        token = mint_execute_token(
            ExecuteGrant(
                effect=AllowedEffect.READ_WRITE,
                apps_read_only=False,
                user_id="u1",
                run_id="run-9",
                scoped_tool_names=None,
                app=None,
            ),
            ttl_seconds=-1,
        )
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401

    def test_a_token_is_valid_through_its_expiry_second_and_not_after(self) -> None:
        with patch.object(execute_token, "_epoch_now", return_value=1_000):
            token = mint_execute_token(
                ExecuteGrant(
                    effect=AllowedEffect.READ_WRITE,
                    apps_read_only=False,
                    user_id="u1",
                    run_id="run-9",
                    scoped_tool_names=None,
                    app=None,
                ),
                ttl_seconds=60,
            )
        with patch.object(execute_token, "_epoch_now", return_value=1_060):
            assert verify_sandbox_token(token, SandboxExecuteClaims).exp == 1_060
        with (
            patch.object(execute_token, "_epoch_now", return_value=1_061),
            pytest.raises(AppError) as err,
        ):
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401

    def test_garbage_is_rejected(self) -> None:
        with pytest.raises(AppError):
            verify_sandbox_token("not-a-token", SandboxExecuteClaims)

    def test_unset_secret_refuses_to_mint(self) -> None:
        with (
            patch.object(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", None),
            pytest.raises(AppError) as err,
        ):
            mint_execute_token(
                ExecuteGrant(
                    effect=AllowedEffect.READ_WRITE,
                    apps_read_only=False,
                    user_id="u1",
                    run_id="run-9",
                    scoped_tool_names=None,
                    app=None,
                ),
                ttl_seconds=60,
            )
        assert err.value.status_code == 503
        assert (err.value.message, err.value.why, err.value.fix) == (
            "Sandbox execute tokens are not configured",
            "SANDBOX_EXECUTE_TOKEN_SECRET is unset",
            f"Set SANDBOX_EXECUTE_TOKEN_SECRET (min {SANDBOX_EXECUTE_TOKEN_SECRET_MIN_CHARS} chars)"
            " to enable code mode",
        )


_FAR_FUTURE = 4_102_444_800


@pytest.mark.unit
class TestEffectClaim:
    def test_the_round_trip_preserves_the_effect(self) -> None:
        token = mint_execute_token(
            ExecuteGrant(
                user_id="u1",
                run_id="run-9",
                scoped_tool_names=None,
                effect=AllowedEffect.READ_ONLY,
                apps_read_only=False,
                app=None,
            ),
            ttl_seconds=60,
        )
        assert verify_sandbox_token(token, SandboxExecuteClaims).effect is AllowedEffect.READ_ONLY

    def test_a_signed_payload_without_an_effect_is_rejected(self) -> None:
        """A token minted before the claim existed must never read as read-write."""
        token = signed_sandbox_token(
            {
                "user_id": "u1",
                "run_id": "run-9",
                "scoped_tool_names": None,
                "apps_read_only": False,
                "app": None,
                "exp": _FAR_FUTURE,
            }
        )
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401

    def test_a_signed_payload_that_does_not_say_whether_apps_are_read_only_is_rejected(
        self,
    ) -> None:
        """A missing claim once read as False, free to write to every connected app."""
        token = signed_sandbox_token(
            {
                "user_id": "u1",
                "run_id": "run-9",
                "scoped_tool_names": None,
                "effect": "read_write",
                "app": None,
                "exp": _FAR_FUTURE,
            }
        )
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401

    def test_a_signed_payload_with_an_unknown_claim_is_rejected(self) -> None:
        token = signed_sandbox_token(
            {
                "user_id": "u1",
                "run_id": "run-9",
                "scoped_tool_names": None,
                "apps_read_only": False,
                "effect": "read_only",
                "app": None,
                "exp": _FAR_FUTURE,
                "admin": True,
            }
        )
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401


class _PreviousReleaseClaims(SandboxRunClaims):
    """The execute claims as the release before live-grant reads shipped them (8b2623a7d2)."""

    model_config = ConfigDict(extra="forbid")

    stream_id: str | None = None
    workflow_id: str | None = None
    subagent_id: str | None = None
    sandbox_id: str | None = None
    scoped_tool_names: list[str] | None
    effect: AllowedEffect
    app: ConnectedApp | None


@pytest.mark.unit
class TestAppClaim:
    def test_an_app_token_carries_its_grant_and_no_effect_of_its_own(self) -> None:
        token = mint_execute_token(
            ExecuteGrant(
                user_id="u1",
                run_id="run-9",
                scoped_tool_names=None,
                effect=None,
                apps_read_only=False,
                app=AppRun(grant_id="grant-claude"),
            ),
            ttl_seconds=60,
        )
        claims = verify_sandbox_token(token, SandboxExecuteClaims)
        assert claims.app == AppRun(grant_id="grant-claude")
        assert claims.effect is None

    @pytest.mark.parametrize(
        ("effect", "app"),
        [("read_write", {"grant_id": "grant-claude"}), (None, None)],
        ids=["an-effect-beside-a-grant", "neither"],
    )
    def test_a_token_must_be_an_agent_runs_or_an_apps_never_both_or_neither(
        self, effect: str | None, app: dict[str, str] | None
    ) -> None:
        token = signed_sandbox_token(
            {
                "user_id": "u1",
                "run_id": "run-9",
                "scoped_tool_names": None,
                "apps_read_only": False,
                "effect": effect,
                "app": app,
                "exp": _FAR_FUTURE,
            }
        )
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401

    @pytest.mark.parametrize(
        ("effect", "app"),
        [(AllowedEffect.READ_WRITE, AppRun(grant_id="grant-claude")), (None, None)],
        ids=["an-effect-beside-a-grant", "neither"],
    )
    def test_a_grant_without_exactly_one_authority_cannot_be_minted_and_says_why(
        self, effect: AllowedEffect | None, app: AppRun | None
    ) -> None:
        with pytest.raises(ValidationError) as err:
            ExecuteGrant(
                user_id="u1",
                run_id="run-9",
                scoped_tool_names=None,
                effect=effect,
                app=app,
                apps_read_only=False,
            )
        [error] = err.value.errors()
        assert error["msg"] == (
            "Value error, an agent run's token carries an effect, an app's carries its grant"
        )

    def test_an_app_token_of_the_release_that_froze_its_effect_is_rejected(self) -> None:
        token = signed_sandbox_token(
            {
                "user_id": "u1",
                "run_id": "run-9",
                "scoped_tool_names": None,
                "apps_read_only": False,
                "effect": "read_write",
                "app": {"grant_id": "grant-claude", "name": "Claude"},
                "exp": _FAR_FUTURE,
            }
        )
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401

    def test_the_release_that_froze_an_apps_effect_refuses_this_ones_app_token(self) -> None:
        """Mid-rollout an old pod must refuse an app's token, never dispatch it as GAIA's own."""
        token = mint_execute_token(
            ExecuteGrant(
                user_id="u1",
                run_id="run-9",
                scoped_tool_names=None,
                effect=None,
                apps_read_only=False,
                app=AppRun(grant_id="grant-claude"),
            ),
            ttl_seconds=60,
        )
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, _PreviousReleaseClaims)
        assert err.value.status_code == 401

    def test_a_signed_payload_without_an_app_claim_is_rejected(self) -> None:
        """An app's token must never read as GAIA's own."""
        token = signed_sandbox_token(
            {
                "user_id": "u1",
                "run_id": "run-9",
                "scoped_tool_names": None,
                "apps_read_only": False,
                "effect": "read_write",
                "exp": _FAR_FUTURE,
            }
        )
        with pytest.raises(AppError) as err:
            verify_sandbox_token(token, SandboxExecuteClaims)
        assert err.value.status_code == 401


@pytest.mark.parametrize("temporary", [None, *TemporaryChat])
def test_a_token_carries_the_chats_kind_and_leaves_out_what_an_older_server_would_refuse(
    temporary: TemporaryChat | None,
) -> None:
    grant = ExecuteGrant(
        effect=AllowedEffect.READ_WRITE,
        user_id="u1",
        run_id="r",
        scoped_tool_names=None,
        temporary=temporary,
        apps_read_only=False,
        app=None,
    )
    token = mint_execute_token(grant, ttl_seconds=60)
    claims = verify_sandbox_token(token, SandboxExecuteClaims)
    assert claims.temporary is temporary
    sent = json.loads(base64.urlsafe_b64decode(token.partition(".")[0]))
    assert ("temporary" in sent) is (temporary is not None)
