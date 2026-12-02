"""Where a vault item may ever go, and what consent each place needs: the rules every use and the gate read."""

import pytest

from app.constants.vault import ONCE_SCOPE_PREFIX, VaultItemKind, VaultUseKind
from app.models.hil_models import ApprovalDescription
from app.models.vault_db_models import VaultItem
from app.services.vault import consent as consent_module
from app.services.vault.consent import (
    Consent,
    VaultUse,
    VaultUseRefusedError,
    first_refusal,
    missing_consents,
    scope_for,
    vault_uses,
    with_consents,
)


def _item(kind: VaultItemKind, hosts: list[str], *, subdomains: bool = False) -> VaultItem:
    return VaultItem(
        id="item-1",
        user_id="u",
        name="GitHub",
        kind=kind,
        hosts=hosts,
        include_subdomains=subdomains,
        secret="v3",
    )


def _browser(site: str | None) -> VaultUse:
    return VaultUse("GitHub", VaultUseKind.BROWSER, site)


SANDBOX = VaultUse("GitHub", VaultUseKind.SANDBOX)


def test_a_login_is_typed_on_its_own_host_and_no_subdomain_unless_the_user_chose_them() -> None:
    assert scope_for(_item(VaultItemKind.LOGIN, ["github.com"]), _browser("github.com")) == (
        "github.com"
    )
    with pytest.raises(VaultUseRefusedError, match="used only on github.com"):
        scope_for(_item(VaultItemKind.LOGIN, ["github.com"]), _browser("gist.github.com"))
    opted_in = _item(VaultItemKind.LOGIN, ["github.com"], subdomains=True)
    assert scope_for(opted_in, _browser("gist.github.com")) == "github.com"


@pytest.mark.parametrize(
    ("saved", "elsewhere"),
    [
        ("google.com", "sites.google.com"),
        ("sites.google.com", "evil.sites.google.com"),
        ("mybucket.s3.amazonaws.com", "theirs.s3.amazonaws.com"),
        ("s3.amazonaws.com", "attacker.s3.amazonaws.com"),
    ],
    ids=[
        "user pages under the saved host",
        "a page under a user page",
        "a sibling bucket",
        "any bucket",
    ],
)
def test_a_host_others_publish_under_never_gets_the_saved_login(saved: str, elsewhere: str) -> None:
    with pytest.raises(VaultUseRefusedError, match=f"used only on {saved}"):
        scope_for(_item(VaultItemKind.LOGIN, [saved]), _browser(elsewhere))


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


def test_an_unbound_key_goes_to_the_sandbox_one_approved_command_at_a_time() -> None:
    key = _item(VaultItemKind.API_KEY, [])

    assert scope_for(key, SANDBOX) == ONCE_SCOPE_PREFIX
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
        Consent("i1", "GitHub", VaultItemKind.LOGIN, "github.com", VaultUseKind.BROWSER),
        Consent("i2", "OpenAI", VaultItemKind.API_KEY, ONCE_SCOPE_PREFIX, VaultUseKind.SANDBOX),
        Consent("i3", "Codes", VaultItemKind.NOTE, ONCE_SCOPE_PREFIX, VaultUseKind.BROWSER),
    ]

    shown = with_consents(card, consents)

    assert [detail.value for detail in shown.details] == [
        "GitHub on github.com",
        "OpenAI in this command only",
        "Codes for this task only",
    ]
    assert shown.covers_call is False


def test_a_browser_use_that_names_no_item_reads_as_an_empty_reference() -> None:
    uses = vault_uses("browser_task", {"secrets": {"gh": {"site": "github.com"}}})

    assert uses == [VaultUse("", VaultUseKind.BROWSER, "github.com")]


def test_a_refusal_lists_every_host_the_item_is_bound_to() -> None:
    item = _item(VaultItemKind.API_KEY, ["a.com", "b.com"])

    with pytest.raises(VaultUseRefusedError) as in_sandbox:
        scope_for(item, SANDBOX)
    with pytest.raises(VaultUseRefusedError) as on_other_site:
        scope_for(item, _browser("c.com"))
    with pytest.raises(VaultUseRefusedError) as on_no_site:
        scope_for(item, _browser(None))

    assert str(in_sandbox.value) == (
        "'GitHub' is bound to a.com, b.com, so it is only typed on those "
        "sites; the sandbox cannot be held to a host."
    )
    assert str(on_other_site.value) == "'GitHub' is used only on a.com, b.com, not c.com."
    assert str(on_no_site.value) == "'GitHub' is used only on a.com, b.com, not no site."


async def test_the_first_use_that_can_never_go_ahead_is_named_and_none_means_all_can(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = {"GitHub": _item(VaultItemKind.LOGIN, ["github.com"])}
    asked: list[tuple[str, str]] = []

    async def fake_find(user_id: str, ref: str) -> VaultItem | None:
        asked.append((user_id, ref))
        return items.get(ref)

    monkeypatch.setattr(consent_module, "find_item", fake_find)

    assert await first_refusal("u1", [_browser("github.com")]) is None
    assert await first_refusal("u1", [VaultUse("Nope", VaultUseKind.BROWSER, "github.com")]) == (
        "no vault item is named 'Nope'. Check list_vault_items, or ask the "
        "user to save it with request_secret."
    )
    assert await first_refusal("u1", [_browser("github.com"), _browser("evil.io")]) == (
        "'GitHub' is used only on github.com, not evil.io."
    )
    assert await first_refusal("u1", [SANDBOX]) == (
        "'GitHub' is a login: it is only typed into its own site, never set in the sandbox."
    )
    assert {user_id for user_id, _ in asked} == {"u1"}
    assert {ref for _, ref in asked} == {"GitHub", "Nope"}


async def test_a_use_needs_consent_unless_its_scope_already_has_a_grant_and_is_not_one_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = {
        "GitHub": _item(VaultItemKind.LOGIN, ["github.com"]),
        "Notes": VaultItem(
            id="note-1", user_id="u", name="Notes", kind=VaultItemKind.NOTE, hosts=[], secret="v"
        ),
    }
    found: list[tuple[str, str]] = []
    granted: list[tuple[str, str]] = []

    async def fake_find(user_id: str, ref: str) -> VaultItem | None:
        found.append((user_id, ref))
        return items.get(ref)

    async def fake_has_grant(item_id: str, scope: str) -> bool:
        granted.append((item_id, scope))
        return True

    monkeypatch.setattr(consent_module, "find_item", fake_find)
    monkeypatch.setattr(consent_module, "_has_grant", fake_has_grant)
    args = {
        "secrets": {
            "a": {"item": "Missing", "site": "github.com"},
            "b": {"item": "GitHub", "site": "evil.io"},
            "c": {"item": "GitHub", "site": "github.com"},
            "d": {"item": "Notes", "site": "any.io"},
        }
    }

    owed = await missing_consents("u1", "browser_task", args)

    assert owed == [
        Consent("note-1", "Notes", VaultItemKind.NOTE, ONCE_SCOPE_PREFIX, VaultUseKind.BROWSER)
    ]
    assert found == [("u1", "Missing"), ("u1", "GitHub"), ("u1", "GitHub"), ("u1", "Notes")]
    assert granted == [("item-1", "github.com")]


async def test_a_use_with_no_grant_is_owed_and_a_use_never_allowed_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login = _item(VaultItemKind.LOGIN, ["github.com"])

    async def fake_find(user_id: str, ref: str) -> VaultItem | None:
        return login

    async def no_grant(item_id: str, scope: str) -> bool:
        return False

    monkeypatch.setattr(consent_module, "find_item", fake_find)
    monkeypatch.setattr(consent_module, "_has_grant", no_grant)

    assert await missing_consents(
        "u1", "browser_task", {"secrets": {"a": {"item": "GitHub", "site": "github.com"}}}
    ) == [Consent("item-1", "GitHub", VaultItemKind.LOGIN, "github.com", VaultUseKind.BROWSER)]
    assert await missing_consents("u1", "bash", {"secrets": {"A": "GitHub"}}) == []
    assert await missing_consents("u1", "send_email", {"to": "b@x"}) == []


def test_the_consent_detail_is_labelled_and_the_card_no_longer_stands_for_the_whole_call() -> None:
    card = ApprovalDescription(
        action="Start a browser task",
        headline="Sign in",
        confirm="start it",
        details=[],
        covers_call=True,
    )

    shown = with_consents(
        card, [Consent("i1", "GitHub", VaultItemKind.LOGIN, "github.com", VaultUseKind.BROWSER)]
    )

    assert [(d.label, d.value) for d in shown.details] == [
        ("Uses your saved", "GitHub on github.com")
    ]
    assert shown.covers_call is False
