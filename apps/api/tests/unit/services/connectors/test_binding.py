"""A credential lands exactly where its method says: env, files, request headers, or the files a CLI wrote."""

import base64
import json
from pathlib import Path
import sqlite3
from typing import Any

import pytest

from app.constants.connectors import CONNECTOR_REDACTION
from app.models.connector_auth import (
    InvalidConnectorKeyError,
)
from app.models.connector_credentials import (
    CliLoginCredential,
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec
from app.services.connectors.binding import (
    CredentialMismatchError,
    bind,
    refreshed_login,
    secrets_in_file,
)
from app.services.connectors.scripts.gaia_rest import AUTH_ENV, BASE_URL_ENV
from app.services.connectors.scrub import scrub, secret_pattern
from app.services.connectors.service import build_run_request
from tests.connector_factories import make_connector_spec

TOKEN = "ghp_0123456789abcdefABCDEF0123456789"  # pragma: allowlist secret
_AWS_ID = "AKIAIOSFODNN7EXAMPLE"
_AWS_SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"  # pragma: allowlist secret
_NPM = "npm_0123456789abcdefABCDEF01234567"  # pragma: allowlist secret
_SLASH_B64 = "/9j4AAQSkZJRgABAQAAAQABAAD+2wBDAAg="  # pragma: allowlist secret
# Lowercase and digits only: two character classes is enough to read as a token.
_HEX = "9f86d081884c7d659a2feaa0c55ad015"  # pragma: allowlist secret


def _aws() -> ConnectorSpec:
    key: dict[str, Any] = {
        "kind": "key",
        "fields": [
            {"name": "access_key_id", "label": "Access key ID"},
            {"name": "secret_access_key", "label": "Secret access key"},
            {"name": "region", "label": "Region", "input": "text"},
        ],
        "files": [
            {
                "path": "~/.aws/credentials",
                "template": "[default]\nid = {access_key_id}\nsecret = {secret_access_key}\n",
            },
            {"path": "~/.aws/config", "template": "[default]\nregion = {region}\n"},
        ],
    }
    return make_connector_spec("cli", auth=[key])


def test_a_cli_key_goes_only_into_the_env_its_method_names() -> None:
    bound = bind(make_connector_spec("cli"), KeyCredential(values={"token": TOKEN}))

    assert bound.env == {"GH_TOKEN": TOKEN}
    assert bound.files == ()
    assert bound.capture_paths == ()
    assert bound.secrets == (TOKEN,)


def test_each_field_fills_its_own_place_in_each_file() -> None:
    values = {"access_key_id": _AWS_ID, "secret_access_key": _AWS_SECRET, "region": "eu-west-1"}

    bound = bind(_aws(), KeyCredential(values=values))

    files = {f.path: f.content.decode() for f in bound.files}
    assert files == {
        "~/.aws/credentials": f"[default]\nid = {_AWS_ID}\nsecret = {_AWS_SECRET}\n",
        "~/.aws/config": "[default]\nregion = eu-west-1\n",
    }
    assert set(bound.secrets) == {_AWS_ID, _AWS_SECRET}


def test_a_rest_key_reaches_the_helper_rendered_with_its_base_url() -> None:
    bound = bind(make_connector_spec("rest"), KeyCredential(values={"api_key": TOKEN}))

    assert bound.env[BASE_URL_ENV] == "https://api.resend.com"
    assert json.loads(bound.env[AUTH_ENV]) == {
        "headers": {"Authorization": f"Bearer {TOKEN}"},
        "query": {},
    }
    assert (bound.files, bound.capture_paths) == ((), ())
    assert bound.secrets == (TOKEN, f"Bearer {TOKEN}")


def test_http_basic_is_rendered_from_its_two_templates() -> None:
    spec = make_connector_spec(
        "rest",
        auth=[
            {
                "kind": "key",
                "fields": [{"name": "api_key", "label": "k"}],
                "basic": {"username": "api", "password": "{api_key}"},
            }
        ],
    )

    bound = bind(spec, KeyCredential(values={"api_key": TOKEN}))

    expected = base64.b64encode(f"api:{TOKEN}".encode()).decode()
    assert json.loads(bound.env[AUTH_ENV])["headers"] == {"Authorization": f"Basic {expected}"}
    assert f"Basic {expected}" in bound.secrets


def test_a_templated_host_resolves_to_the_text_field_and_leaves_it_unscrubbed() -> None:
    values = {"app_id": "LATENCY", "api_key": TOKEN}

    bound = bind(make_connector_spec("rest_account"), KeyCredential(values=values))

    assert bound.env[BASE_URL_ENV] == "https://latency-dsn.algolia.net/1"
    assert "LATENCY" not in bound.secrets
    assert TOKEN in bound.secrets


def test_a_text_field_that_cannot_name_a_host_never_becomes_one() -> None:
    values = {"app_id": "evil.com/x", "api_key": TOKEN}

    with pytest.raises(InvalidConnectorKeyError):
        bind(make_connector_spec("rest_account"), KeyCredential(values=values))


def test_the_key_material_inside_a_pasted_config_file_is_scrubbed_on_its_own() -> None:
    spec = make_connector_spec(
        "cli",
        auth=[
            {
                "kind": "key",
                "fields": [{"name": "kubeconfig", "label": "kubeconfig", "input": "file"}],
                "files": [{"path": "~/.kube/config", "template": "{kubeconfig}"}],
            }
        ],
    )
    kubeconfig = f"apiVersion: v1\nusers:\n- name: me\n  user:\n    token: {TOKEN}\n"

    bound = bind(spec, KeyCredential(values={"kubeconfig": kubeconfig}))

    assert bound.files[0].content == kubeconfig.encode()
    assert TOKEN in bound.secrets


def test_a_logins_plain_env_reaches_every_call_made_with_it() -> None:
    method = make_connector_spec("cli_login").cli_login
    assert method is not None
    quiet = method.model_copy(update={"env": {"GH_SEND_TELEMETRY": "false"}})

    bound = bind(
        make_connector_spec("cli_login", auth=[quiet]),
        CliLoginCredential(files={"~/.config/gh/hosts.yml": b"oauth_token: x"}),
    )

    assert bound.env == {"GH_SEND_TELEMETRY": "false"}


def test_a_cli_login_restores_the_files_its_cli_wrote_and_reads_them_back() -> None:
    hosts = f"github.com:\n    oauth_token: {TOKEN}\n    user: octocat\n".encode()
    credential = CliLoginCredential(files={"~/.config/gh/hosts.yml": hosts})

    bound = bind(make_connector_spec("cli_login"), credential)

    assert [(f.path, f.content) for f in bound.files] == [("~/.config/gh/hosts.yml", hosts)]
    assert bound.env == {}
    assert bound.capture_paths == ("~/.config/gh",)
    assert TOKEN in bound.secrets
    assert "octocat" not in bound.secrets


def test_a_binding_never_shows_the_values_it_carries_in_a_repr() -> None:
    hosts = f"github.com:\n    oauth_token: {TOKEN}\n".encode()

    for bound in (
        bind(make_connector_spec("cli"), KeyCredential(values={"token": TOKEN})),
        bind(make_connector_spec("cli_login"), CliLoginCredential(files={"~/.gh": hosts})),
    ):
        request = build_run_request(make_connector_spec("cli"), ("api", "user"), bound, 30)
        assert TOKEN not in repr(bound)
        assert TOKEN not in repr(request)


def test_a_credential_of_a_kind_the_spec_no_longer_offers_is_refused() -> None:
    login_only = make_connector_spec(
        "cli",
        auth=[
            {
                "kind": "cli_login",
                "args": ["auth", "login"],
                "url_pattern": r"(https://github\.com/login/device)",
                "captures": ["~/.config/gh"],
            }
        ],
    )

    with pytest.raises(CredentialMismatchError) as no_login:
        bind(make_connector_spec("cli"), CliLoginCredential(files={"~/.config/gh/x": b"t"}))
    with pytest.raises(CredentialMismatchError) as no_key:
        bind(login_only, KeyCredential(values={"token": TOKEN}))

    assert str(no_login.value) == "the spec no longer offers a CLI login"
    assert str(no_key.value) == "the spec no longer offers a key"


@pytest.mark.parametrize(
    ("text", "found"),
    [
        (f"oauth_token: {TOKEN}", [TOKEN]),
        ("path: /home/user/.config/gh/hosts.yml and api.github.com", []),
        ("refresh = 1//0gXyZabcDEF123456789-_ghijkl", ["1//0gXyZabcDEF123456789-_ghijkl"]),
        ("version: 2.106.0 short", []),
        (f"//registry.npmjs.org/:_authToken={_NPM}", [_NPM]),
        (f"API_KEY={_NPM}\n", [_NPM]),
        (f"secret: {_SLASH_B64}", [_SLASH_B64]),
        (f"token: {_HEX}", [_HEX]),
        ("dir: /home/User/Config0123456789abcdef", ["/home/User/Config0123456789abcdef"]),
        ("key: abcdef0123456789abcdef0123", ["abcdef0123456789abcdef0123"]),
        ("abcdefghijklmnopqrstuvwxyzabcd", []),
    ],
)
def test_token_shaped_runs_in_a_config_file_are_secrets_and_paths_are_not(
    text: str, found: list[str]
) -> None:
    assert secrets_in_file(text.encode()) == found


def _gcloud_token_db(access: str, rapt: str) -> bytes:
    """Build a token cache shaped like gcloud's access_tokens.db: tokens in adjacent text columns."""
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE access_tokens (account_id TEXT PRIMARY KEY, access_token TEXT, "
        "token_expiry TIMESTAMP, rapt_token TEXT, id_token TEXT)"
    )
    db.execute("INSERT INTO access_tokens VALUES (?, ?, NULL, ?, NULL)", ("me@x.dev", access, rapt))
    db.commit()
    return db.serialize()


def test_each_token_in_a_sqlite_login_file_is_a_secret_of_its_own() -> None:
    access = "ya29.a0AfB_byC1x2Y3z4AbCdEfGhIjKlMnOpQrStUv"  # pragma: allowlist secret
    rapt = "AEjHL4MnOpQrStUvWxYz0123456789AbCd"  # pragma: allowlist secret
    pattern = secret_pattern(secrets_in_file(_gcloud_token_db(access, rapt)))

    assert scrub(f"token {access}\nrapt {rapt}\n", pattern) == (
        f"token {CONNECTOR_REDACTION}\nrapt {CONNECTOR_REDACTION}\n"
    )


def _two_cell_db(table: str, first: str | bytes, second: str) -> bytes:
    db = sqlite3.connect(":memory:")
    quoted = table.replace('"', '""')
    db.execute(f'CREATE TABLE "{quoted}" (a, b)')
    insert = f'INSERT INTO "{quoted}" VALUES (?, ?)'  # noqa: S608 — the test's own table name
    db.execute(insert, (first, second))
    db.commit()
    return db.serialize()


def test_a_sqlite_table_whose_name_holds_a_quote_is_still_read_cell_by_cell() -> None:
    access = "ya29.a0AfB_byC1x2Y3z4AbCdEfGhIjKlMnOpQrStUv"  # pragma: allowlist secret
    rapt = "AEjHL4MnOpQrStUvWxYz0123456789AbCd"  # pragma: allowlist secret

    found = secrets_in_file(_two_cell_db('tok"ens', access, rapt))

    assert {access, rapt} <= set(found)


def test_a_blob_cell_that_is_not_utf8_still_gives_up_its_token() -> None:
    access = "ya29.a0AfB_byC1x2Y3z4AbCdEfGhIjKlMnOpQrStUv"  # pragma: allowlist secret
    rapt = "AEjHL4MnOpQrStUvWxYz0123456789AbCd"  # pragma: allowlist secret

    found = secrets_in_file(_two_cell_db("tokens", b"\xff" + access.encode(), rapt))

    assert {access, rapt} <= set(found)


def test_reading_a_sqlite_login_file_writes_nothing_to_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    secrets_in_file(_two_cell_db("tokens", TOKEN, _NPM))

    assert list(tmp_path.iterdir()) == []


def test_a_sqlite_file_that_does_not_open_still_gives_up_its_token_runs() -> None:
    torn = b"SQLite format 3\x00" + b"\x00" * 84 + f" {TOKEN} ".encode()

    assert TOKEN in secrets_in_file(torn)


def test_a_config_file_that_is_not_utf8_still_gives_up_its_token() -> None:
    assert secrets_in_file(b"\xff\xfe" + f"token: {TOKEN}".encode()) == [TOKEN]


def test_a_login_is_written_back_only_when_the_cli_changed_it() -> None:
    stored = CliLoginCredential(files={"~/.fly/config.yml": b"access_token: old"})

    assert refreshed_login(stored, {"~/.fly/config.yml": b"access_token: old"}) is None
    assert refreshed_login(stored, {}) is None
    assert refreshed_login(stored, None) is None
    assert refreshed_login(KeyCredential(values={"token": "t"}), {"~/x/y": b"z"}) is None
    refreshed = refreshed_login(stored, {"~/.fly/config.yml": b"access_token: new"})
    assert refreshed == CliLoginCredential(files={"~/.fly/config.yml": b"access_token: new"})


def test_a_binding_carries_the_users_own_host_and_only_a_key_has_one() -> None:
    hosted = bind(
        make_connector_spec("cli_hosted"),
        KeyCredential(values={"host": "gitlab.mycompany.com", "token": TOKEN}),
    )
    plain = bind(make_connector_spec("cli"), KeyCredential(values={"token": TOKEN}))

    assert hosted.user_hosts == ("gitlab.mycompany.com",)
    assert plain.user_hosts == ()
    assert "gitlab.mycompany.com" not in hosted.secrets
