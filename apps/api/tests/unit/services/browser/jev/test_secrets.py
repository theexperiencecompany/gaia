"""A run's credentials: each typed only on its own site, never read back by a model or a person."""

import re

import pyotp
import pytest

from app.constants.browser import JEV_SECRET_MASK
from app.models.vault_db_models import VaultItemKind
from app.schemas.browser import BrowserSecretUse
from app.services.browser.jev.secrets import (
    RunSecrets,
    SecretWithheld,
    TypedSecret,
    typed_secrets,
)
from app.services.vault.resolve import ResolvedItem

pytestmark = pytest.mark.unit

PASSWORD = "p@ss word+1"


def _secrets(**values: str) -> RunSecrets:
    return RunSecrets(
        {name: TypedSecret(value=value, site="example.test") for name, value in values.items()}
    )


def test_each_placeholder_opens_its_value_only_on_its_own_site() -> None:
    secrets = RunSecrets(
        {
            "password": TypedSecret(value=PASSWORD, site="example.test"),
            "pin": TypedSecret(value="1234", site="bank.test"),
            "empty": TypedSecret(value="", site="example.test"),
        }
    )

    assert (
        secrets.value_for(
            "<secret>password</secret>", "https://example.test/login", "https://example.test/login"
        )
        == PASSWORD
    )
    assert (
        secrets.value_for(
            "<secret>password</secret>", "https://www.example.test/", "https://www.example.test/"
        )
        == PASSWORD
    )
    assert (
        secrets.value_for("<secret>pin</secret>", "https://bank.test/", "https://bank.test/")
        == "1234"
    )
    for placeholder, url in [
        ("<secret>password</secret>", "https://bank.test/"),
        ("<secret>pin</secret>", "https://example.test/"),
        ("<secret>password</secret>", "https://evil.test/example.test"),
        # The host alone unless the user chose its subdomains too.
        ("<secret>password</secret>", "https://sso.example.test/"),
        ("<secret>password</secret>", "about:blank"),
        # Browser-Use fills a secret on https only; Jev types on the same pages, no others.
        ("<secret>password</secret>", "http://example.test/login"),
        ("<secret>unknown</secret>", "https://example.test/"),
    ]:
        with pytest.raises(SecretWithheld, match=r"<secret>\w+</secret>"):
            secrets.value_for(placeholder, url, url)
    assert secrets.names == ["password", "pin"]


def test_a_use_keeps_the_sites_host_alone_and_one_naming_no_host_is_refused() -> None:
    assert BrowserSecretUse(item="github", site="https://www.Example.test/login").site == (
        "example.test"
    )
    with pytest.raises(ValueError, match="names no site"):
        BrowserSecretUse(item="github", site="https://")


def test_a_secret_with_no_site_is_typed_on_any_https_page_but_not_http() -> None:
    secrets = RunSecrets({"note": TypedSecret(value="n0te", site=None)})

    assert (
        secrets.value_for(
            "<secret>note</secret>", "https://anywhere.test/", "https://anywhere.test/"
        )
        == "n0te"
    )
    assert (
        secrets.value_for("<secret>note</secret>", "https://other.test/x", "https://other.test/x")
        == "n0te"
    )
    with pytest.raises(SecretWithheld, match="an https page"):
        secrets.value_for("<secret>note</secret>", "http://anywhere.test/", "http://anywhere.test/")
    assert secrets.sites == []
    assert secrets.sensitive_data() == {"https://*": {"note": "n0te"}}


def test_a_totp_seed_placeholder_types_the_code_it_makes_never_the_seed() -> None:
    seed = pyotp.random_base32()
    secrets = RunSecrets({"bank_bu_2fa_code": TypedSecret(seed, "bank.test", is_totp_seed=True)})

    typed = secrets.value_for(
        "<secret>bank_bu_2fa_code</secret>", "https://bank.test/", "https://bank.test/"
    )

    assert typed == pyotp.TOTP(seed).now()
    assert typed != seed
    assert re.fullmatch(r"\d{6}", typed)


def test_the_agent_fills_each_placeholder_only_on_its_own_site() -> None:
    secrets = RunSecrets(
        {
            "password": TypedSecret(value=PASSWORD, site="example.test"),
            "user": TypedSecret(value="ada", site="example.test"),
            "pin": TypedSecret(value="1234", site="bank.test"),
        }
    )

    assert secrets.sensitive_data() == {
        "https://example.test": {"password": PASSWORD, "user": "ada"},
        "https://www.example.test": {"password": PASSWORD, "user": "ada"},
        "https://bank.test": {"pin": "1234"},
        "https://www.bank.test": {"pin": "1234"},
    }
    assert RunSecrets({}).sensitive_data() == {}


def test_a_model_reads_the_placeholder_and_a_person_the_mask_in_every_form_a_url_carries() -> None:
    secrets = _secrets(password=PASSWORD)
    url = "https://example.test/done?pw=p%40ss+word%2B1&raw=p%40ss%20word%2B1"

    assert secrets.mask(f"typed {PASSWORD}") == "typed <secret>password</secret>"
    assert (
        secrets.redact(url)
        == f"https://example.test/done?pw={JEV_SECRET_MASK}&raw={JEV_SECRET_MASK}"
    )
    assert secrets.redact("<secret>password</secret>") == JEV_SECRET_MASK


def test_masking_twice_leaves_a_placeholder_whole_even_when_it_holds_a_value() -> None:
    secrets = _secrets(admin="admin")

    once = secrets.mask("signed in as admin")

    assert secrets.mask(once) == once == "signed in as <secret>admin</secret>"


def test_a_text_cut_inside_a_value_keeps_no_prefix_of_it() -> None:
    secrets = _secrets(password="hunter2-secret")

    assert secrets.excerpt("welcome back hunter2-se", cut=True) == "welcome back "
    assert secrets.excerpt("welcome back h", cut=True) == "welcome back "
    assert secrets.excerpt("welcome back hunter2-secret", cut=True) == (
        "welcome back <secret>password</secret>"
    )
    assert secrets.excerpt("a hunter", cut=False) == "a hunter"
    assert RunSecrets({}).excerpt("a hunter", cut=True) == "a hunter"


def test_a_password_the_task_spelled_out_is_hidden_from_people_once_it_is_typed() -> None:
    secrets = RunSecrets({})
    landing = "submitted-form.html?my-text=Aryan&my-password=gaia-test-123"
    assert "gaia-test-123" in secrets.redact(landing)

    secrets.learn("gaia-test-123")

    assert (
        secrets.redact(landing)
        == f"submitted-form.html?my-text=Aryan&my-password={JEV_SECRET_MASK}"
    )


def test_learning_a_placeholder_or_nothing_changes_nothing() -> None:
    secrets = _secrets(password=PASSWORD)

    secrets.learn("<secret>password</secret>")
    secrets.learn("")

    assert secrets.redact("Aryan") == "Aryan"


def test_a_secret_inside_a_longer_one_never_splits_it() -> None:
    secrets = _secrets(password="a-secret-x", pin="secret")

    assert secrets.mask("typed a-secret-x") == "typed <secret>password</secret>"
    assert secrets.redact("typed a-secret-x") == f"typed {JEV_SECRET_MASK}"
    secrets.learn("b-a-secret-x-c")
    assert secrets.redact("typed b-a-secret-x-c") == f"typed {JEV_SECRET_MASK}"


def test_a_secret_that_starts_a_longer_one_never_cuts_it_short() -> None:
    secrets = _secrets(password="hunter2-long", pin="hunter2")

    assert secrets.mask("hunter2-long") == "<secret>password</secret>"
    assert secrets.redact("hunter2-long and hunter2") == f"{JEV_SECRET_MASK} and {JEV_SECRET_MASK}"


def test_a_login_spreads_over_its_password_username_and_2fa_placeholders_on_its_site() -> None:
    login = ResolvedItem(
        "i1",
        "GitHub",
        VaultItemKind.LOGIN,
        "github.com",
        True,
        "pw",
        username="me",
        totp_seed="SEED",
    )
    bare = ResolvedItem("i2", "Notes", VaultItemKind.NOTE, None, False, "text")

    assert typed_secrets({"gh": login, "note": bare}) == {
        "gh": TypedSecret("pw", "github.com", True),
        "gh_username": TypedSecret("me", "github.com", True),
        "gh_bu_2fa_code": TypedSecret("SEED", "github.com", True, is_totp_seed=True),
        "note": TypedSecret("text", None),
    }


def test_a_note_refused_on_http_says_it_is_typed_only_on_an_https_page() -> None:
    secrets = RunSecrets({"note": TypedSecret(value="n0te", site=None)})

    with pytest.raises(SecretWithheld) as withheld:
        secrets.value_for("<secret>note</secret>", "http://anywhere.test/", "http://anywhere.test/")

    assert str(withheld.value) == (
        "<secret>note</secret> is typed only on an https page; this page is not on it."
    )


def test_a_login_the_user_opened_to_subdomains_is_typed_and_filled_on_them() -> None:
    secrets = RunSecrets({"pw": TypedSecret(PASSWORD, "example.test", include_subdomains=True)})
    sso = "https://sso.example.test/login"

    assert secrets.value_for("<secret>pw</secret>", sso, sso) == PASSWORD
    assert secrets.sensitive_data() == {
        "https://example.test": {"pw": PASSWORD},
        "https://*.example.test": {"pw": PASSWORD},
    }
    with pytest.raises(SecretWithheld):
        secrets.value_for("<secret>pw</secret>", "https://example.test.evil/", sso)


@pytest.mark.parametrize(
    ("page", "field"),
    [
        ("https://example.test/login", "https://evil.test/frame"),
        ("https://evil.test/", "https://example.test/login"),
        ("https://example.test/login", "http://example.test/frame"),
    ],
    ids=["a field in another site's frame", "our frame on another site's page", "an http frame"],
)
def test_a_secret_is_typed_only_when_the_page_and_the_fields_frame_are_both_on_its_site(
    page: str, field: str
) -> None:
    secrets = _secrets(password=PASSWORD)

    with pytest.raises(SecretWithheld):
        secrets.value_for("<secret>password</secret>", page, field)


def test_a_typed_password_echoed_back_wrapped_across_lines_is_hidden_from_people() -> None:
    secrets = RunSecrets({})
    secrets.learn("correct-horse-battery")

    assert secrets.redact("You entered: correct-ho\nrse-battery") == (
        f"You entered: {JEV_SECRET_MASK}"
    )
