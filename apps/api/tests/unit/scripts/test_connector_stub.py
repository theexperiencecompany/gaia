"""The connector stub's report: which hosts it answers and where a request carried the credential."""

import base64

import pytest
from scripts.connectors.stub import build_parser, credential_places, load_spec, stub_hosts

from app.services.connectors.self_check import bad_credential

_SECRET = "gaia_stub_key"  # pragma: allowlist secret


def _request(
    headers: dict[str, str] | None = None, query: dict[str, str] | None = None, body: str = ""
) -> dict[str, object]:
    return {"headers": headers or {}, "query": query or {}, "body": body}


@pytest.mark.parametrize(
    ("request_", "places"),
    [
        (_request({"authorization": f"Bearer {_SECRET}", "host": "x"}), ["header authorization"]),
        (
            _request(
                {"authorization": "Basic " + base64.b64encode(f"{_SECRET}:X".encode()).decode()}
            ),
            ["header authorization"],
        ),
        (_request(query={"api_key": _SECRET, "page": "1"}), ["query api_key"]),
        (_request(body=f'{{"key": "{_SECRET}"}}'), ["body"]),
        (_request({"authorization": "Basic not-base64"}), []),
    ],
)
def test_the_credential_is_found_wherever_it_travels(
    request_: dict[str, object], places: list[str]
) -> None:
    assert credential_places(request_, {_SECRET}) == places


def test_the_tools_own_flags_reach_the_tool() -> None:
    args = build_parser().parse_args(
        ["--host", "a.example.com", "github-cli", "repo", "list", "--json", "name", "--host", "x"]
    )

    assert args.connector == "github-cli"
    assert args.argv == ["repo", "list", "--json", "name", "--host", "x"]
    assert args.host == ["a.example.com"]


@pytest.mark.parametrize(
    ("connector_id", "hosts"),
    [
        ("mailchimp-api", ["us19.api.mailchimp.com"]),
        ("datadog-api", ["api.datadoghq.com"]),
        ("github-cli", ["api.github.com", "github.com", "uploads.github.com"]),
    ],
)
def test_the_stub_answers_the_hosts_a_call_reaches(connector_id: str, hosts: list[str]) -> None:
    spec = load_spec(connector_id)

    assert stub_hosts(spec, bad_credential(spec, _SECRET), []) == hosts
