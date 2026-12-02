"""A vault item opens only for a use that is allowed and consented to, and every open names the use, place and run."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.vault import ONCE_SCOPE_PREFIX, VaultItemKind, VaultUseKind
from app.models.vault_db_models import VaultItem
from app.services.envelope.cipher import CredentialPurpose, VaultCell, VaultField
from app.services.vault.consent import VaultUse, VaultUseRefusedError
from app.services.vault.resolve import ResolvedItem, resolve_use
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultSecretUsed

MODULE = "app.services.vault.resolve"
USER = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _item(kind: VaultItemKind, hosts: list[str], **columns: str | None) -> VaultItem:
    return VaultItem(
        id="item-1",
        user_id=USER,
        name="GitHub",
        kind=kind,
        hosts=hosts,
        include_subdomains=True,
        secret="stored-secret",
        created_at=NOW,
        secret_updated_at=NOW,
        **columns,
    )


@dataclass
class _Fakes:
    opened: AsyncMock
    consent: AsyncMock
    touched: AsyncMock
    captured: MagicMock
    asked: list[tuple[str, str]] = field(default_factory=list)


@contextmanager
def _vault(item: VaultItem | None, consented: bool = True) -> Iterator[_Fakes]:
    async def find(user_id: str, ref: str) -> VaultItem | None:
        fakes.asked.append((user_id, ref))
        return item

    async def open_value(
        cell: VaultCell, stored: str, purpose: CredentialPurpose, **ctx: str
    ) -> str:
        return f"plain:{cell.field.value}"

    fakes = _Fakes(
        opened=AsyncMock(side_effect=open_value),
        consent=AsyncMock(return_value=consented),
        touched=AsyncMock(),
        captured=MagicMock(),
    )
    with (
        patch(f"{MODULE}.find_item", find),
        patch(f"{MODULE}.audited_open", fakes.opened),
        patch(f"{MODULE}.has_consent", fakes.consent),
        patch(f"{MODULE}.touch_used", fakes.touched),
        patch(f"{MODULE}.capture", fakes.captured),
    ):
        yield fakes


async def test_a_consented_login_opens_every_value_for_its_site_and_the_use_is_recorded() -> None:
    item = _item(VaultItemKind.LOGIN, ["github.com"], username="su", totp_seed="st")
    use = VaultUse("github", VaultUseKind.BROWSER, "gist.github.com")

    with _vault(item) as fakes:
        resolved = await resolve_use(USER, use, "run-1", "ap-1")

    assert resolved == ResolvedItem(
        item_id="item-1",
        name="GitHub",
        kind=VaultItemKind.LOGIN,
        site="github.com",
        include_subdomains=True,
        secret="plain:secret",
        username="plain:username",
        totp_seed="plain:totp_seed",
    )
    assert fakes.asked == [(USER, "github")]
    fakes.consent.assert_awaited_once_with(item, "github.com", "ap-1")
    context = {"use": "browser", "scope": "github.com", "run_id": "run-1"}
    calls = [
        (call.args[0], call.args[1], call.args[2], call.kwargs)
        for call in fakes.opened.await_args_list
    ]
    assert calls == [
        (
            VaultCell(USER, "item-1", VaultField.SECRET),
            "stored-secret",
            CredentialPurpose.RUN,
            context,
        ),
        (VaultCell(USER, "item-1", VaultField.USERNAME), "su", CredentialPurpose.RUN, context),
        (VaultCell(USER, "item-1", VaultField.TOTP_SEED), "st", CredentialPurpose.RUN, context),
    ]
    fakes.touched.assert_awaited_once_with("item-1")
    fakes.captured.assert_called_once_with(
        UserId(USER), VaultSecretUsed(kind="login", use="browser")
    )


async def test_a_value_the_item_does_not_hold_is_not_opened() -> None:
    item = _item(VaultItemKind.LOGIN, ["github.com"])

    with _vault(item) as fakes:
        resolved = await resolve_use(
            USER, VaultUse("github", VaultUseKind.BROWSER, "github.com"), "r", "ap-1"
        )

    assert (resolved.username, resolved.totp_seed) == (None, None)
    assert fakes.opened.await_count == 1


@pytest.mark.parametrize(
    ("item", "use", "site"),
    [
        (_item(VaultItemKind.API_KEY, []), VaultUse("k", VaultUseKind.SANDBOX), None),
        (_item(VaultItemKind.NOTE, []), VaultUse("n", VaultUseKind.BROWSER, "any.io"), None),
        (_item(VaultItemKind.NOTE, []), VaultUse("n", VaultUseKind.SANDBOX), None),
        (
            _item(VaultItemKind.API_KEY, ["api.a.com"]),
            VaultUse("k", VaultUseKind.BROWSER, "api.a.com"),
            "api.a.com",
        ),
    ],
    ids=["sandbox key", "note in a page", "note in the sandbox", "host-bound key in a page"],
)
async def test_only_a_use_typed_on_a_site_carries_that_site(
    item: VaultItem, use: VaultUse, site: str | None
) -> None:
    with _vault(item):
        resolved = await resolve_use(USER, use, "run-1", "ap-1")

    assert resolved.site == site


async def test_an_unbound_key_in_the_sandbox_needs_the_consent_of_the_approval_it_runs_under() -> (
    None
):
    item = _item(VaultItemKind.API_KEY, [])

    with _vault(item) as fakes:
        await resolve_use(USER, VaultUse("k", VaultUseKind.SANDBOX), "run-1", "ap-1")

    fakes.consent.assert_awaited_once_with(item, ONCE_SCOPE_PREFIX, "ap-1")
    assert fakes.opened.await_args.kwargs["scope"] == ONCE_SCOPE_PREFIX
    fakes.captured.assert_called_once_with(
        UserId(USER), VaultSecretUsed(kind="api_key", use="sandbox")
    )


async def test_an_item_that_is_not_there_is_refused_by_name() -> None:
    with _vault(None) as fakes:
        with pytest.raises(VaultUseRefusedError) as refused:
            await resolve_use(USER, VaultUse("Nope", VaultUseKind.SANDBOX), "run-1", "ap-1")

    assert str(refused.value) == "No vault item is named 'Nope'."
    fakes.consent.assert_not_awaited()


async def test_a_use_the_vault_never_allows_is_refused_before_consent_is_asked() -> None:
    item = _item(VaultItemKind.LOGIN, ["github.com"])

    with _vault(item) as fakes:
        with pytest.raises(VaultUseRefusedError, match="never set in the sandbox"):
            await resolve_use(USER, VaultUse("github", VaultUseKind.SANDBOX), "run-1", "ap-1")

    fakes.consent.assert_not_awaited()


@pytest.mark.parametrize(
    ("use", "place"),
    [
        (VaultUse("github", VaultUseKind.BROWSER, "github.com"), "on github.com"),
        (VaultUse("key", VaultUseKind.SANDBOX), "in the sandbox"),
    ],
    ids=["browser", "sandbox"],
)
async def test_a_use_without_the_users_consent_opens_nothing_and_says_where(
    use: VaultUse, place: str
) -> None:
    item = (
        _item(VaultItemKind.LOGIN, ["github.com"])
        if use.use is VaultUseKind.BROWSER
        else _item(VaultItemKind.API_KEY, [])
    )

    with _vault(item, consented=False) as fakes:
        with pytest.raises(VaultUseRefusedError) as refused:
            await resolve_use(USER, use, "run-1", "ap-1")

    assert str(refused.value) == (
        f"The user has not approved 'GitHub' {place}; ask again to get their approval."
    )
    fakes.opened.assert_not_awaited()
    fakes.touched.assert_not_awaited()
    fakes.captured.assert_not_called()
