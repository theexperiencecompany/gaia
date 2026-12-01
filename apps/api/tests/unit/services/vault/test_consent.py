"""Where a vault item may ever go, and what consent each place needs: the rules every use and the gate read."""

import pytest

from app.constants.vault import ONCE_SCOPE_PREFIX, SANDBOX_SCOPE, VaultUseKind
from app.models.hil_models import ApprovalDescription
from app.models.vault_db_models import VaultItem, VaultItemKind
from app.services.vault.consent import (
    Consent,
    VaultUse,
    VaultUseRefusedError,
    scope_for,
    vault_uses,
    with_consents,
)


def _item(kind: VaultItemKind, hosts: list[str]) -> VaultItem:
    return VaultItem(id="item-1", user_id="u", name="GitHub", kind=kind, hosts=hosts, secret="v3")


def _browser(site: str | None) -> VaultUse:
    return VaultUse("GitHub", VaultUseKind.BROWSER, site)


SANDBOX = VaultUse("GitHub", VaultUseKind.SANDBOX)


@pytest.mark.parametrize(
    ("site", "scope"),
    [("github.com", "github.com"), ("gist.github.com", "github.com")],
    ids=["the site", "a subdomain"],
)
def test_a_login_is_typed_on_its_site_and_its_subdomains(site: str, scope: str) -> None:
    assert scope_for(_item(VaultItemKind.LOGIN, ["github.com"]), _browser(site)) == scope


@pytest.mark.parametrize(
    "site", ["notgithub.com", "github.com.evil.io", "gitlab.com", None], ids=str
)
def test_a_login_is_refused_on_any_other_site(site: str | None) -> None:
    with pytest.raises(VaultUseRefusedError, match="used only on github.com"):
        scope_for(_item(VaultItemKind.LOGIN, ["github.com"]), _browser(site))


@pytest.mark.parametrize(
    ("kind", "hosts", "says"),
    [
        (VaultItemKind.LOGIN, ["github.com"], "never set in the sandbox"),
        (VaultItemKind.API_KEY, ["api.openai.com"], "cannot be held to a host"),
    ],
    ids=["a login", "a host-bound key"],
)
def test_the_sandbox_refuses_what_it_cannot_hold_to_a_site(
    kind: VaultItemKind, hosts: list[str], says: str
) -> None:
    with pytest.raises(VaultUseRefusedError, match=says):
        scope_for(_item(kind, hosts), SANDBOX)


def test_an_unbound_key_goes_to_the_sandbox_and_never_into_a_page() -> None:
    key = _item(VaultItemKind.API_KEY, [])

    assert scope_for(key, SANDBOX) == SANDBOX_SCOPE
    with pytest.raises(VaultUseRefusedError, match="never typed into a page"):
        scope_for(key, _browser("openai.com"))


@pytest.mark.parametrize("use", [_browser("anything.io"), SANDBOX], ids=["browser", "sandbox"])
def test_a_note_needs_consent_for_each_use(use: VaultUse) -> None:
    assert scope_for(_item(VaultItemKind.NOTE, []), use) == ONCE_SCOPE_PREFIX


def test_only_the_tools_that_use_the_vault_name_uses_and_only_in_their_secrets() -> None:
    browser = {"secrets": {"gh": {"item": "GitHub", "site": "https://www.github.com/login"}}}
    bash = {"secrets": {"OPENAI_API_KEY": "OpenAI"}}

    assert vault_uses("browser_task", browser) == [
        VaultUse("GitHub", VaultUseKind.BROWSER, "github.com")
    ]
    assert vault_uses("bash", bash) == [VaultUse("OpenAI", VaultUseKind.SANDBOX)]
    assert vault_uses("send_email", bash) == []
    assert vault_uses("bash", {"secrets": "OpenAI"}) == []


def test_the_approval_card_names_each_item_and_where_it_goes() -> None:
    card = ApprovalDescription(
        action="Start a browser task", headline="Sign in", confirm="start it", details=[]
    )
    consents = [
        Consent("i1", "GitHub", VaultItemKind.LOGIN, "github.com"),
        Consent("i2", "OpenAI", VaultItemKind.API_KEY, SANDBOX_SCOPE),
        Consent("i3", "Codes", VaultItemKind.NOTE, ONCE_SCOPE_PREFIX),
    ]

    shown = with_consents(card, consents)

    assert [detail.value for detail in shown.details] == [
        "GitHub on github.com",
        "OpenAI in GAIA's code sandbox",
        "Codes for this task",
    ]
    assert shown.covers_call is False
