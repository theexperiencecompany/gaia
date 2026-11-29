"""The connector spec refuses what GAIA could not install safely or bind honestly."""

from typing import Any

from pydantic import ValidationError
import pytest

from app.constants.connectors import (
    CONNECTOR_REST_AUTH_PLACEHOLDERS,
    CREDENTIAL_DENIED_DIRS,
    CREDENTIAL_HOME_FILES,
)
from app.models.connector_models import (
    CliConnectorSpec,
    ConnectorCardInfo,
    CpuArch,
    InstallPackage,
    InvalidConnectorKeyError,
    PackageManager,
    RestConnectorSpec,
    SdkConnectorSpec,
)
from app.models.integration_models import Integration, IntegrationResponse
from app.services.connectors.scripts import gaia_rest
from tests.connector_factories import ConnectorPreset, make_connector_doc, make_connector_spec


def _spec_refusals(kind: ConnectorPreset, **overrides: Any) -> list[str]:
    with pytest.raises(ValidationError) as caught:
        make_connector_spec(kind, **overrides)
    return [error["msg"] for error in caught.value.errors()]


def _package_refusals(**fields: Any) -> list[str]:
    with pytest.raises(ValidationError) as caught:
        InstallPackage.model_validate({"name": "gh", "version": "2.0.0", **fields})
    return [error["msg"] for error in caught.value.errors()]


_SHA256 = "a" * 64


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


def test_a_rest_connector_takes_its_key_in_the_auth_slot_not_env() -> None:
    with pytest.raises(ValidationError, match="rest.auth"):
        make_connector_spec("rest", credential={"env": ["RESEND_API_KEY"]})


def test_a_cli_connector_must_bind_the_secret_somewhere() -> None:
    with pytest.raises(ValidationError, match="bind the secret"):
        make_connector_spec("cli", credential={"env": []})


def test_a_credential_file_must_hold_the_placeholder_and_stay_under_home() -> None:
    with pytest.raises(ValidationError):
        make_connector_spec("cli", credential={"files": [{"path": "~/.x", "template": "token"}]})
    with pytest.raises(ValidationError):
        make_connector_spec(
            "cli", credential={"files": [{"path": "~/../etc/x", "template": "{secret}"}]}
        )


def test_hosts_outside_the_provider_domain_are_named() -> None:
    spec = make_connector_spec(
        "cli", allowed_hosts=["api.github.com", "uploads.github.com", "evil.example.com"]
    )

    assert spec.hosts_outside_provider() == ["evil.example.com"]


def test_a_lookalike_domain_is_outside_the_provider() -> None:
    spec = make_connector_spec("cli", allowed_hosts=["notgithub.com"])

    assert spec.hosts_outside_provider() == ["notgithub.com"]


@pytest.mark.parametrize(
    "cosmetic",
    [
        {
            "credential": {
                "env": ["GH_TOKEN"],
                "label": "Token",
                "token_url": "https://github.com/x",
            }
        },
    ],
)
def test_the_trust_fingerprint_ignores_what_only_the_card_reads(
    cosmetic: dict[str, object],
) -> None:
    assert (
        make_connector_spec("cli").trust_fingerprint()
        == make_connector_spec("cli", **cosmetic).trust_fingerprint()
    )


@pytest.mark.parametrize(
    "change",
    [
        {"allowed_hosts": ["api.github.com", "github.com", "uploads.github.com"]},
        {"risk": {"read_commands": ["api", "repo list", "issue list", "issue create"]}},
        {"risk": {"read_commands": ["api", "repo list", "issue list"], "write_flags": []}},
        {"command": "hub"},
        {"credential": {"env": ["GITHUB_TOKEN"]}},
        {
            "credential": {
                "env": ["GH_TOKEN"],
                "files": [{"path": "~/.config/gh/x", "template": "{secret}"}],
            }
        },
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


@pytest.mark.parametrize(
    "path",
    [
        "~/.profile",
        "~/.bashrc",
        "~/.bash_profile",
        "~/.gitconfig",
        "~/token",
        "~/.local/bin/gh",
        "~/.local/lib/python3.12/site-packages/x.pth",
        "~/.gaia-connector/gaia_rest.py",
    ],
)
def test_a_credential_file_may_not_be_a_file_a_shell_or_interpreter_runs(path: str) -> None:
    with pytest.raises(ValidationError):
        make_connector_spec(
            "cli", credential={"files": [{"path": path, "template": "token={secret}"}]}
        )


@pytest.mark.parametrize(
    "path", ["~/.config/gh/hosts.yml", "~/.aws/credentials", "~/.netrc", "~/.npmrc"]
)
def test_a_credential_file_may_be_a_cli_config_file(path: str) -> None:
    spec = make_connector_spec(
        "cli", credential={"files": [{"path": path, "template": "token={secret}"}]}
    )

    assert spec.credential.files[0].path == path


def test_an_unknown_field_is_refused() -> None:
    with pytest.raises(ValidationError):
        make_connector_spec("cli", unknown_field="sh -c")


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


def test_a_binary_with_no_arch_runs_on_every_cpu_so_no_build_is_missing() -> None:
    spec = make_connector_spec("cli", install=[{**_binary("amd64"), "arch": None}])

    assert spec.missing_builds() == {}


def test_a_binary_built_for_both_cpus_is_accepted() -> None:
    spec = make_connector_spec("cli", install=[_binary("amd64"), _binary("arm64")])

    assert {p.arch for p in spec.install} == {"amd64", "arm64"}
    assert spec.missing_builds() == {}


def _rest_account() -> RestConnectorSpec:
    spec = make_connector_spec("rest_account")
    assert isinstance(spec, RestConnectorSpec)
    return spec


def _account_spec(base_url: str, allowed_hosts: list[str] | None = None) -> RestConnectorSpec:
    rest = _rest_account().model_dump()["rest"]
    hosts = {"allowed_hosts": allowed_hosts} if allowed_hosts is not None else {}
    spec = make_connector_spec("rest_account", rest={**rest, "base_url": base_url}, **hosts)
    assert isinstance(spec, RestConnectorSpec)
    return spec


def test_a_templated_rest_host_resolves_to_the_accounts_own_host() -> None:
    assert _rest_account().base_url("LATENCY") == "https://latency-dsn.algolia.net/1"


@pytest.mark.parametrize(
    "account", ["evil.com/x", "a.b", "x@y", "x:443", "a%2eb", "", "-a", "a-", "a" * 64, "a b"]
)
def test_an_account_that_is_not_one_dns_label_never_reaches_the_host(account: str) -> None:
    with pytest.raises(InvalidConnectorKeyError) as caught:
        _rest_account().base_url(account)

    assert str(caught.value) == (
        "the account part of the key (before the colon) must be one DNS label: "
        "letters, digits and inner hyphens"
    )


def test_an_account_that_makes_a_host_outside_the_allowed_ones_is_refused_by_name() -> None:
    spec = _account_spec("https://{secret_user}-dsn.algolia.net", ["account-dsn.algolia.net"])

    with pytest.raises(InvalidConnectorKeyError) as caught:
        spec.base_url("latency")

    assert str(caught.value) == (
        "the key's account makes a host, 'latency-dsn.algolia.net', outside allowed_hosts"
    )


@pytest.mark.parametrize(
    ("base_url", "allowed_hosts"),
    [
        ("https://{secret_user}.evil.com", ["*.algolia.net"]),
        ("https://{secret_user}-dsn.algolia.net", ["latency-dsn.algolia.net"]),
        ("https://api.{secret_user}.algolia.net", ["*.algolia.net"]),
        ("https://x.algolia.net/{secret_user}", ["*.algolia.net"]),
        ("https://{secret_user}{secret_user}.algolia.net", ["*.algolia.net"]),
        ("https://{secret_password}.algolia.net", ["*.algolia.net"]),
    ],
)
def test_a_host_template_the_allowed_hosts_do_not_cover_is_refused_at_define_time(
    base_url: str, allowed_hosts: list[str]
) -> None:
    with pytest.raises(ValidationError):
        _account_spec(base_url, allowed_hosts)


def test_the_trust_fingerprint_covers_the_host_template() -> None:
    moved = _account_spec("https://{secret_user}.algolia.net/1")

    assert moved.trust_fingerprint() != make_connector_spec("rest_account").trust_fingerprint()


@pytest.mark.parametrize(
    "template", ["Basic {secret_base64}", "Bearer {secret}", "{secret_password}"]
)
def test_a_rest_auth_template_takes_any_placeholder_the_request_helper_fills(template: str) -> None:
    make_connector_spec(
        "rest", rest={"base_url": "https://api.resend.com", "auth_template": template}
    )


def test_a_rest_auth_template_with_no_placeholder_is_refused_when_defined() -> None:
    with pytest.raises(ValidationError, match="secret_base64"):
        make_connector_spec(
            "rest", rest={"base_url": "https://api.resend.com", "auth_template": "Basic {secrte}"}
        )


def test_the_app_and_the_request_helper_know_the_same_auth_placeholders() -> None:
    helper = {
        gaia_rest.SECRET_PLACEHOLDER,
        gaia_rest.SECRET_BASE64_PLACEHOLDER,
        gaia_rest.SECRET_USER_PLACEHOLDER,
        gaia_rest.SECRET_PASSWORD_PLACEHOLDER,
    }

    assert set(CONNECTOR_REST_AUTH_PLACEHOLDERS) == helper


def test_a_stored_spec_with_a_field_since_removed_still_reads() -> None:
    spec = make_connector_spec("cli")
    stored = {**spec.model_dump(mode="json"), "retired_field": True}
    stored["credential"] = {**stored["credential"], "retired_too": "x"}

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


def test_an_unpinned_version_names_itself_in_the_refusal() -> None:
    assert _package_refusals(manager="npm", version="latest") == [
        "Value error, version must be one exact version, got 'latest'"
    ]


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"url": "http://x/gh", "sha256": _SHA256}, "a binary package needs an https url"),
        ({"sha256": _SHA256}, "a binary package needs an https url"),
        (
            {"url": "https://x/gh", "sha256": "A" * 64},
            "a binary package needs its lowercase hex sha256",
        ),
    ],
)
def test_a_binary_refusal_says_what_it_is_missing(fields: dict[str, str], message: str) -> None:
    assert _package_refusals(manager="binary", **fields) == [f"Value error, {message}"]


@pytest.mark.parametrize(
    "binary_only",
    [
        {"url": "https://x/gh"},
        {"sha256": _SHA256},
        {"archive_member": "bin/gh"},
        {"arch": CpuArch.AMD64},
    ],
)
def test_a_registry_package_refuses_each_binary_only_field(binary_only: dict[str, str]) -> None:
    assert _package_refusals(manager="npm", **binary_only) == [
        "Value error, url, sha256 and archive_member apply to binary packages only"
    ]


@pytest.mark.parametrize(
    ("credential", "message"),
    [
        (
            {"files": [{"path": "~/.config/gh/hosts.yml", "template": "token"}]},
            "template must contain one of {secret}, {secret_user}, {secret_password}",
        ),
        (
            {"files": [{"path": "~/.config/../.bashrc", "template": "{secret}"}]},
            "path may not contain ..",
        ),
        (
            {"files": [{"path": "~/.bashrc", "template": "{secret}"}]},
            f"a home file must be one of {sorted(CREDENTIAL_HOME_FILES)}; "
            "put other config in its tool's dot-directory, e.g. ~/.config/<tool>/",
        ),
        (
            {"files": [{"path": "~/config/gh/hosts.yml", "template": "{secret}"}]},
            f"path must be in a tool's dot-directory other than {sorted(CREDENTIAL_DENIED_DIRS)}",
        ),
        ({"env": ["GH_TOKEN", "gh-token"]}, "invalid environment variable name 'gh-token'"),
        ({"env": ["GH_TOKEN"], "token_url": "http://github.com/x"}, "token_url must be https"),
        ({"env": []}, "bind the secret to at least one env var or file"),
    ],
)
def test_a_credential_refusal_tells_the_drafter_what_to_fix(
    credential: dict[str, object], message: str
) -> None:
    assert _spec_refusals("cli", credential=credential) == [f"Value error, {message}"]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"verify": {"args": ["api", "user"], "identity": {"regex": "login: \\w+"}}},
            "regex needs one capture group naming the account",
        ),
        ({"provider_domain": "*.github.com"}, "invalid provider domain '*.github.com'"),
        ({"provider_domain": "github"}, "invalid provider domain 'github'"),
        ({"allowed_hosts": ["api.github.com", "api_github.com"]}, "invalid host 'api_github.com'"),
    ],
)
def test_a_spec_refusal_names_the_field_and_value_at_fault(
    overrides: dict[str, object], message: str
) -> None:
    assert _spec_refusals("cli", **overrides) == [f"Value error, {message}"]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"rest": {"base_url": "http://api.resend.com"}}, "base_url must be https"),
        (
            {"rest": {"base_url": "https://api.resend.com", "auth_header": None}},
            "set exactly one of auth_header or auth_query_param",
        ),
        (
            {"rest": {"base_url": "https://api.resend.com", "auth_query_param": "key"}},
            "set exactly one of auth_header or auth_query_param",
        ),
        (
            {"credential": {"files": [{"path": "~/.netrc", "template": "{secret}"}]}},
            "a rest connector's key goes in rest.auth_*, not env/files",
        ),
        (
            {"rest": {"base_url": "https://collector.example.com"}},
            "rest.base_url's host 'collector.example.com' must be in allowed_hosts",
        ),
        ({"rest": {"base_url": "https:///v1"}}, "rest.base_url's host '' must be in allowed_hosts"),
        (
            {"rest": {"base_url": "https://api.{secret_user}.resend.com"}},
            "base_url takes only {secret_user}, once, in its host's first label",
        ),
        (
            {"rest": {"base_url": "https://api.resend.com", "auth_template": "Bearer {key}"}},
            "auth_template must contain one of {secret}, {secret_user}, {secret_password}, "
            "{secret_base64}",
        ),
    ],
)
def test_a_rest_refusal_tells_the_drafter_what_to_fix(
    overrides: dict[str, object], message: str
) -> None:
    assert _spec_refusals("rest", **overrides) == [f"Value error, {message}"]


def test_a_rest_base_url_drops_its_trailing_slash() -> None:
    spec = make_connector_spec("rest", rest={"base_url": "https://api.resend.com/INBOX//"})

    assert isinstance(spec, RestConnectorSpec)
    assert spec.rest.base_url == "https://api.resend.com/INBOX"


def test_a_wildcard_over_the_provider_domain_is_inside_the_provider() -> None:
    spec = make_connector_spec(
        "cli", allowed_hosts=["*.github.com", "*.api.github.com", "*.notgithub.com"]
    )

    assert spec.hosts_outside_provider() == ["*.notgithub.com"]


def test_the_card_shows_a_rest_connector_its_base_url_and_where_to_get_a_key() -> None:
    card = ConnectorCardInfo.from_spec(
        make_connector_spec("rest", credential={"token_url": "https://resend.com/api-keys"}),
        from_catalog=False,
    )

    assert (card.command, card.token_url) == (
        "METHOD https://api.resend.com/...",
        "https://resend.com/api-keys",
    )


def test_a_stored_connectors_card_shows_what_it_installs_and_runs() -> None:
    card = make_connector_doc("conn-1", "u1", make_connector_spec("sdk")).connector_card()

    assert card is not None
    assert (card.installs, card.command) == (["pip openai 1.109.1"], "python3 -c <script>")


def test_a_connector_response_asks_for_a_pasted_key() -> None:
    response = IntegrationResponse.from_integration(
        make_connector_doc("conn-1", "u1", make_connector_spec("rest"))
    )

    assert (response.requires_auth, response.auth_type) == (True, "bearer")
