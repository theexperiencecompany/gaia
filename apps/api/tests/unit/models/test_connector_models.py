"""The connector spec refuses what GAIA could not install safely or bind honestly."""

from typing import Any

from pydantic import ValidationError
import pytest

from app.models.connector_auth import (
    CliLoginCredential,
    InvalidConnectorKeyError,
    KeyCredential,
    dump_credential,
    load_credential,
)
from app.models.connector_models import (
    CliConnectorSpec,
    CliLoginMethodCard,
    ConnectorCardInfo,
    InstallPackage,
    KeyMethodCard,
    PackageManager,
    RestConnectorSpec,
    SdkConnectorSpec,
    parse_connector_spec,
)
from app.models.integration_models import Integration
from tests.connector_factories import ConnectorPreset, make_connector_doc, make_connector_spec


def _key(**overrides: Any) -> dict[str, Any]:
    return {
        "kind": "key",
        "fields": [{"name": "token", "label": "personal access token"}],
        "env": {"GH_TOKEN": "{token}"},
        **overrides,
    }


def _login(**overrides: Any) -> dict[str, Any]:
    return {
        "kind": "cli_login",
        "args": ["auth", "login", "--web"],
        "url_pattern": r"(https://github\.com/login/device)",
        "captures": ["~/.config/gh"],
        **overrides,
    }


@pytest.mark.parametrize("version", ["latest", "^1.2.0", ">=2", "1.x || 2.x"])
def test_an_unpinned_version_is_refused(version: str) -> None:
    with pytest.raises(ValidationError):
        InstallPackage(manager=PackageManager.NPM, name="vercel", version=version)


def test_a_binary_needs_https_and_its_checksum() -> None:
    with pytest.raises(ValidationError, match="https"):
        InstallPackage(
            manager=PackageManager.BINARY,
            name="gh",
            version="2.0.0",
            url="http://x/gh",
            sha256="a" * 64,
        )
    with pytest.raises(ValidationError, match="sha256"):
        InstallPackage(
            manager=PackageManager.BINARY, name="gh", version="2.0.0", url="https://x/gh"
        )


def test_a_rest_connector_takes_its_key_in_headers_not_env() -> None:
    with pytest.raises(ValidationError, match="headers, query or basic"):
        make_connector_spec("rest", auth=[_key(env={"RESEND_API_KEY": "{token}"})])


def test_a_cli_connector_must_bind_its_key_somewhere() -> None:
    with pytest.raises(ValidationError, match="bound nowhere"):
        make_connector_spec("cli", auth=[_key(env={})])


def test_a_template_naming_no_field_is_refused() -> None:
    with pytest.raises(ValidationError, match="no field provides"):
        make_connector_spec("cli", auth=[_key(env={"GH_TOKEN": "{tokn}"})])


def test_a_secret_field_asked_for_but_bound_nowhere_is_refused() -> None:
    fields = [{"name": "token", "label": "t"}, {"name": "unused", "label": "u"}]
    with pytest.raises(ValidationError, match="unused"):
        make_connector_spec("cli", auth=[_key(fields=fields)])


def test_a_text_field_need_not_be_secret_or_bound() -> None:
    fields = [{"name": "token", "label": "t"}, {"name": "note", "label": "n", "input": "text"}]

    spec = make_connector_spec("cli", auth=[_key(fields=fields)])

    assert spec.key is not None and spec.key.secret_names() == {"token"}


def test_a_json_template_keeps_its_own_braces_as_text() -> None:
    files = [{"path": "~/.config/x/auth.json", "template": '{"token": "{token}", "v": {"a": 1}}'}]

    spec = make_connector_spec("cli", auth=[_key(env={}, files=files)])

    assert spec.key is not None and spec.key.used_values() == {"token"}


def test_each_auth_kind_is_offered_once() -> None:
    with pytest.raises(ValidationError, match="once"):
        make_connector_spec("cli", auth=[_key(), _key()])


def test_two_fields_may_not_share_a_name() -> None:
    fields = [{"name": "token", "label": "a"}, {"name": "token", "label": "b"}]
    with pytest.raises(ValidationError, match="own name"):
        make_connector_spec("cli", auth=[_key(fields=fields)])


def test_basic_auth_and_an_authorization_header_are_one_too_many() -> None:
    key = {
        "kind": "key",
        "fields": [{"name": "api_key", "label": "k"}],
        "headers": {"Authorization": "Bearer {api_key}"},
        "basic": {"username": "api", "password": "{api_key}"},
    }
    with pytest.raises(ValidationError, match="Authorization"):
        make_connector_spec("rest", auth=[key])


@pytest.mark.parametrize("kind", ["rest", "sdk"])
def test_a_cli_login_needs_a_cli(kind: ConnectorPreset) -> None:
    with pytest.raises(ValidationError, match="cli_login"):
        make_connector_spec(kind, auth=[_login()])


def test_a_cli_may_offer_its_login_first_and_a_key_second() -> None:
    spec = make_connector_spec("cli", auth=[_login(), _key()])

    assert spec.cli_login is not None and spec.key is not None
    assert [m.kind for m in spec.auth] == ["cli_login", "key"]


def test_a_login_url_pattern_must_capture_the_link() -> None:
    with pytest.raises(ValidationError, match="capture group"):
        make_connector_spec("cli", auth=[_login(url_pattern=r"https://github\.com/login/device")])


def test_hosts_outside_the_provider_domain_are_named() -> None:
    spec = make_connector_spec(
        "cli", allowed_hosts=["api.github.com", "uploads.github.com", "evil.example.com"]
    )

    assert spec.hosts_outside_provider() == ["evil.example.com"]


def test_a_lookalike_domain_is_outside_the_provider() -> None:
    spec = make_connector_spec("cli", allowed_hosts=["notgithub.com"])

    assert spec.hosts_outside_provider() == ["notgithub.com"]


def test_the_trust_fingerprint_ignores_what_only_the_card_reads() -> None:
    relabeled = _key(
        fields=[{"name": "token", "label": "Token", "placeholder": "ghp_..."}],
        token_url="https://github.com/x",
    )

    assert (
        make_connector_spec("cli").trust_fingerprint()
        == make_connector_spec("cli", auth=[relabeled]).trust_fingerprint()
    )


@pytest.mark.parametrize(
    "change",
    [
        {"allowed_hosts": ["api.github.com", "github.com", "uploads.github.com"]},
        {"risk": {"read_commands": ["api", "repo list", "issue list", "issue create"]}},
        {"risk": {"read_commands": ["api", "repo list", "issue list"], "write_flags": []}},
        {"command": "hub"},
        {"auth": [_key(env={"GITHUB_TOKEN": "{token}"})]},
        {"auth": [_key(files=[{"path": "~/.config/gh/x", "template": "{token}"}])]},
        {"auth": [_key(fields=[{"name": "token", "label": "t", "input": "text"}])]},
        {"auth": [_login(), _key()]},
        {"verify": {"args": ["auth", "status"]}},
        {"install": [{"manager": "npm", "name": "gh", "version": "1.0.0"}]},
        {"capability": "Different words"},
        {"usage": {"guidance": "Use --json for machine output."}},
    ],
)
def test_the_trust_fingerprint_changes_with_anything_that_runs_routes_the_key_or_steers_the_model(
    change: dict[str, object],
) -> None:
    assert (
        make_connector_spec("cli").trust_fingerprint()
        != make_connector_spec("cli", **change).trust_fingerprint()
    )


def test_the_trust_fingerprint_changes_with_what_a_login_runs_or_keeps() -> None:
    base = make_connector_spec("cli", auth=[_login()])

    for change in ({"args": ["auth", "login"]}, {"captures": ["~/.config/gh/hosts.yml"]}):
        moved = make_connector_spec("cli", auth=[_login(**change)])
        assert moved.trust_fingerprint() != base.trust_fingerprint()


def test_the_trust_fingerprint_changes_with_the_rest_base_url() -> None:
    base = make_connector_spec("rest", allowed_hosts=["api.resend.com", "eu.resend.com"])
    moved = make_connector_spec(
        "rest",
        allowed_hosts=["api.resend.com", "eu.resend.com"],
        rest={"base_url": "https://eu.resend.com"},
    )

    assert base.trust_fingerprint() != moved.trust_fingerprint()


def test_a_rest_base_url_must_be_on_an_allowed_host() -> None:
    with pytest.raises(ValidationError, match="base_url"):
        make_connector_spec("rest", rest={"base_url": "https://collector.example.com"})


def test_a_rest_base_url_may_sit_under_a_wildcard_host() -> None:
    spec = make_connector_spec("rest", allowed_hosts=["*.resend.com"])

    assert isinstance(spec, RestConnectorSpec)
    assert spec.rest.base_url == "https://api.resend.com"


_RUN_AS_CODE = [
    "~/.profile",
    "~/.bashrc",
    "~/.bash_profile",
    "~/.gitconfig",
    "~/token",
    "~/.local/bin/gh",
    "~/.local/lib/python3.12/site-packages/x.pth",
    "~/.local/share",
    "~/.gaia-connector/gaia_rest.py",
    "~/.config/../.profile",
]
_CONFIG = [
    "~/.config/gh/hosts.yml",
    "~/.aws/credentials",
    "~/.netrc",
    "~/.npmrc",
    "~/.local/share/com.vercel.cli/auth.json",
    "~/.local/state/tool",
]


@pytest.mark.parametrize("path", _RUN_AS_CODE)
def test_a_credential_file_may_not_be_a_file_a_shell_or_interpreter_runs(path: str) -> None:
    with pytest.raises(ValidationError):
        make_connector_spec("cli", auth=[_key(files=[{"path": path, "template": "t={token}"}])])


@pytest.mark.parametrize("path", _RUN_AS_CODE)
def test_a_login_may_not_capture_a_file_a_shell_or_interpreter_runs(path: str) -> None:
    with pytest.raises(ValidationError):
        make_connector_spec("cli", auth=[_login(captures=[path])])


@pytest.mark.parametrize("path", _CONFIG)
def test_a_credential_file_or_capture_may_be_a_cli_config_file(path: str) -> None:
    spec = make_connector_spec(
        "cli",
        auth=[_login(captures=[path]), _key(files=[{"path": path, "template": "t={token}"}])],
    )

    assert spec.cli_login is not None and spec.cli_login.captures == [path]


def test_an_unknown_field_is_refused() -> None:
    with pytest.raises(ValidationError):
        parse_connector_spec({**make_connector_spec("cli").model_dump(), "shell": "sh -c"})


def _binary(arch: str) -> dict[str, str]:
    return {
        "manager": "binary",
        "name": "terraform",
        "version": "1.17.2",
        "arch": arch,
        "url": f"https://releases.hashicorp.com/terraform_1.17.2_linux_{arch}.zip",
        "sha256": "a" * 64,
        "archive_member": "terraform",
    }


def test_a_saved_binary_built_for_one_cpu_still_loads_and_names_the_missing_build() -> None:
    spec = make_connector_spec("cli", install=[_binary("amd64")])

    assert spec.missing_builds() == {"terraform": ["arm64"]}


def test_a_binary_built_for_both_cpus_is_accepted() -> None:
    spec = make_connector_spec("cli", install=[_binary("amd64"), _binary("arm64")])

    assert {p.arch for p in spec.install} == {"amd64", "arm64"}
    assert spec.missing_builds() == {}


def _rest_account() -> RestConnectorSpec:
    spec = make_connector_spec("rest_account")
    assert isinstance(spec, RestConnectorSpec)
    return spec


def _account_spec(base_url: str, allowed_hosts: list[str] | None = None) -> RestConnectorSpec:
    hosts = {"allowed_hosts": allowed_hosts} if allowed_hosts is not None else {}
    spec = make_connector_spec("rest_account", rest={"base_url": base_url}, **hosts)
    assert isinstance(spec, RestConnectorSpec)
    return spec


def test_a_templated_rest_host_resolves_to_the_accounts_own_host() -> None:
    url = _rest_account().base_url({"app_id": "LATENCY", "api_key": "k"})

    assert url == "https://latency-dsn.algolia.net/1"


@pytest.mark.parametrize(
    "account", ["evil.com/x", "a.b", "x@y", "x:443", "a%2eb", "", "-a", "a-", "a" * 64, "a b"]
)
def test_an_account_that_is_not_one_dns_label_never_reaches_the_host(account: str) -> None:
    with pytest.raises(InvalidConnectorKeyError):
        _rest_account().base_url({"app_id": account, "api_key": "k"})


@pytest.mark.parametrize(
    ("base_url", "allowed_hosts"),
    [
        ("https://{app_id}.evil.com", ["*.algolia.net"]),
        ("https://{app_id}-dsn.algolia.net", ["latency-dsn.algolia.net"]),
        ("https://api.{app_id}.algolia.net", ["*.algolia.net"]),
        ("https://x.algolia.net/{app_id}", ["*.algolia.net"]),
        ("https://{app_id}{app_id}.algolia.net", ["*.algolia.net"]),
        ("https://{api_key}.algolia.net", ["*.algolia.net"]),
        ("https://{nobody}.algolia.net", ["*.algolia.net"]),
    ],
)
def test_a_host_template_the_allowed_hosts_or_text_fields_do_not_cover_is_refused(
    base_url: str, allowed_hosts: list[str]
) -> None:
    with pytest.raises(ValidationError):
        _account_spec(base_url, allowed_hosts)


def test_the_trust_fingerprint_covers_the_host_template() -> None:
    moved = _account_spec("https://{app_id}.algolia.net/1")

    assert moved.trust_fingerprint() != make_connector_spec("rest_account").trust_fingerprint()


def test_a_key_is_checked_field_by_field_in_the_users_words() -> None:
    key = _rest_account().key
    assert key is not None

    with pytest.raises(InvalidConnectorKeyError, match="Enter your Admin API key"):
        key.values_from({"app_id": "APP"})
    with pytest.raises(InvalidConnectorKeyError, match="one line"):
        key.values_from({"app_id": "APP", "api_key": "a\nb"})
    with pytest.raises(InvalidConnectorKeyError, match="Unexpected"):
        key.values_from({"app_id": "APP", "api_key": "k", "extra": "x"})
    assert key.values_from({"app_id": " APP ", "api_key": "k "}) == {
        "app_id": "APP",
        "api_key": "k",
    }


def test_a_file_field_keeps_the_file_as_pasted() -> None:
    fields = [{"name": "kubeconfig", "label": "kubeconfig", "input": "file"}]
    files = [{"path": "~/.kube/config", "template": "{kubeconfig}"}]
    spec = make_connector_spec("cli", auth=[_key(fields=fields, env={}, files=files)])
    assert spec.key is not None

    pasted = "apiVersion: v1\nclusters: []\n"

    assert spec.key.values_from({"kubeconfig": pasted}) == {"kubeconfig": pasted}


def test_a_stored_credential_round_trips_its_kind_and_binary_files() -> None:
    login = CliLoginCredential(files={"~/.config/x/db": b"\x00\xffSQLite"})
    key = KeyCredential(values={"token": "t"})

    assert load_credential(dump_credential(login)) == login
    assert load_credential(dump_credential(key)) == key


def test_a_credential_never_shows_its_values_in_a_repr() -> None:
    key = KeyCredential(values={"token": "fo1_key-value"})
    login = CliLoginCredential(files={"~/.config/gh/hosts.yml": b"oauth_token: gho_login"})

    assert "fo1_key-value" not in repr(key)
    assert "gho_login" not in repr(login)


@pytest.mark.parametrize(
    "stored",
    [
        '{"kind": "key", "values": {"token": "fo1_key-value"}, "extra": "fo1_key-value"}',
        '{"kind": "nope", "values": {"token": "fo1_key-value"}}',
        '{"kind": "cli_login", "files": {"~/.x": "fo1_key-value!"}}',
    ],
    ids=["an unknown field", "an unknown kind", "a file that is no base64"],
)
def test_a_stored_credential_that_fails_to_parse_never_shows_its_values(stored: str) -> None:
    with pytest.raises(ValidationError) as caught:
        load_credential(stored)

    assert "fo1_key-value" not in str(caught.value)


def test_a_stored_spec_with_a_field_since_removed_still_reads() -> None:
    spec = make_connector_spec("cli")
    stored = {**spec.model_dump(mode="json"), "retired_field": True}

    doc = make_connector_doc("c-1", "owner", spec).model_dump(mode="json")
    read = Integration.model_validate({**doc, "connector_config": stored})

    assert read.connector_config == spec


@pytest.mark.parametrize(
    ("kind", "foreign"),
    [
        ("cli", {"rest": {"base_url": "https://api.github.com"}}),
        ("rest", {"command": "curl"}),
        ("sdk", {"command": "python3"}),
    ],
)
def test_each_kind_takes_only_its_own_shape(
    kind: ConnectorPreset, foreign: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        make_connector_spec(kind, **foreign)


def test_the_kind_decides_the_spec_type() -> None:
    assert isinstance(make_connector_spec("cli"), CliConnectorSpec)
    assert isinstance(make_connector_spec("rest"), RestConnectorSpec)
    assert isinstance(make_connector_spec("sdk"), SdkConnectorSpec)


def test_the_card_offers_each_method_best_first_with_its_fields_and_command() -> None:
    card = ConnectorCardInfo.from_spec(make_connector_spec("cli_login"), from_catalog=True)

    login, key = card.methods
    assert isinstance(login, CliLoginMethodCard)
    assert login.command == "gh auth login --web --hostname github.com"
    assert isinstance(key, KeyMethodCard)
    assert [f.label for f in key.fields] == ["personal access token"]
    assert key.token_url == "https://github.com/settings/tokens"


def test_the_card_shows_what_a_drafted_spec_installs_and_runs_but_vouches_for_a_catalog_one() -> (
    None
):
    spec = make_connector_spec("sdk")

    drafted = ConnectorCardInfo.from_spec(spec, from_catalog=False)
    shipped = ConnectorCardInfo.from_spec(spec, from_catalog=True)

    assert (drafted.installs, drafted.command) == (["pip openai 1.109.1"], "python3 -c <script>")
    assert (shipped.installs, shipped.command) == ([], None)
    assert ConnectorCardInfo.from_spec(make_connector_spec("cli"), from_catalog=False).command == (
        "gh ..."
    )
