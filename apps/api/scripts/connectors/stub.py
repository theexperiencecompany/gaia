"""Run any connector with a made-up credential and see every request its tool sends, with no account.

Run: mise connectors:stub [--answer 'GET /v1/me={"name": "x"}'] [--host name]
<catalog id | spec.json> [the tool's own args]. Without args it runs the spec's verify call. The tool installs and runs
in the real docker runner; the provider's hosts are answered by tools/provider-sim as a stub that
takes any credential, so nothing reaches the provider. It prints what the approval gate would do,
what the tool printed, and each request with the place the credential travelled in. An unscripted
request is answered with {}, so a tool that needs more to go on takes it from --answer. A stub
proves what GAIA sends, not that the provider accepts it: connectors:conformance does that. Needs
Docker. Exits 1 when the tool sent nothing, or sent nothing carrying the credential.
"""

import tests.offline_env  # isort: skip  # noqa: F401 -- fake settings, before any app import

import argparse
import asyncio
import base64
import binascii
from collections.abc import Mapping
import json
from pathlib import Path
import sys

from tests.e2e.connectors.provider_sim import build_runner_image, running_sim

from app.config.connector_catalog import CONNECTOR_CATALOG
from app.config.settings import settings
from app.models.connector_auth import FieldInput
from app.models.connector_credentials import KeyCredential
from app.models.connector_models import ConnectorSpec, RestConnectorSpec, parse_connector_spec
from app.services.connectors.docker_runner import DockerConnectorRunner
from app.services.connectors.self_check import bad_credential
from app.services.connectors.service import run_with_credential
from app.utils.narrowing import is_json_object

_STUB_KEY = "gaia_stub_key_0123456789abcdef"
_BODY_CHARS = 300


def load_spec(source: str) -> ConnectorSpec:
    """Read a catalog connector's spec by id, or a drafted one from a JSON file."""
    for entry in CONNECTOR_CATALOG:
        if entry.id == source and entry.connector_config is not None:
            return entry.connector_config
    path = Path(source)
    if not path.is_file():
        raise SystemExit(f"{source} is neither a catalog connector nor a spec file")
    return parse_connector_spec(json.loads(path.read_text()))


def stub_hosts(spec: ConnectorSpec, credential: KeyCredential, named: list[str]) -> list[str]:
    """Return every host the stub must answer; a wildcard stands for no name, so it needs --host."""
    hosts = {host for host in spec.allowed_hosts if not host.startswith("*")}
    hosts |= {*named, *spec.user_hosts(credential)}
    if isinstance(spec, RestConnectorSpec):
        hosts.add(spec.base_url(credential.values).removeprefix("https://").partition("/")[0])
    return sorted(hosts)


def _readable(value: str) -> str:
    """Return a header value with its Basic pair decoded, so a secret inside one is found."""
    scheme, _, encoded = value.partition(" ")
    if scheme.lower() != "basic":
        return value
    try:
        return base64.b64decode(encoded, validate=True).decode()
    except (binascii.Error, UnicodeDecodeError):
        return value


def credential_places(request: Mapping[str, object], secrets: set[str]) -> list[str]:
    """Name where a recorded request carries a secret: its headers, query values or body."""
    headers, query = request["headers"], request["query"]
    assert is_json_object(headers) and is_json_object(query)
    places = [
        f"header {name}"
        for name, value in headers.items()
        if any(secret in _readable(str(value)) for secret in secrets)
    ]
    places += [
        f"query {name}" for name, value in query.items() if any(s in str(value) for s in secrets)
    ]
    if any(secret in str(request["body"]) for secret in secrets):
        places.append("body")
    return places


def _print_request(request: Mapping[str, object], places: list[str]) -> None:
    query = request["query"]
    assert isinstance(query, dict)
    suffix = "?" + "&".join(f"{k}={v}" for k, v in query.items()) if query else ""
    print(f"  {request['method']} https://{request['host']}{request['path']}{suffix}")
    print(f"      credential in {', '.join(places) or 'no part of it'}")
    if body := str(request["body"]):
        print(f"      body {body[:_BODY_CHARS]}")


async def stub_call(args: argparse.Namespace) -> bool:
    """Run one call against the stub and print it; False when no request carried the credential."""
    spec = load_spec(args.connector)
    if spec.key is None:
        raise SystemExit(f"{args.connector} connects only by signing in: there is no key to stub")
    credential = bad_credential(spec, args.key)
    credential.values.update(args.field)
    secrets = {credential.values[f.name] for f in spec.key.fields if f.input is not FieldInput.TEXT}
    hosts = stub_hosts(spec, credential, args.host)
    print(f"Installing {args.connector}'s tools" if spec.install else "Nothing to install")
    await build_runner_image(spec)
    with running_sim(hosts, dict(args.answer)) as sim, sim.impersonating():
        settings.CONNECTOR_SIM_CA_PATH = sim.ca_path
        settings.CONNECTOR_SIM_ADDRESS = sim.address
        result = await run_with_credential(
            spec, args.argv or spec.verify.args, credential, runner=DockerConnectorRunner()
        )
        requests = sim.requests()
    print(f"\n$ {result.command}")
    print(f"exit {result.exit_code}; GAIA {'asks first' if result.is_write else 'runs it freely'}")
    print(result.stdout + result.stderr)
    print(f"{len(requests)} request(s)")
    carried = [credential_places(request, secrets) for request in requests]
    for request, places in zip(requests, carried, strict=True):
        _print_request(request, places)
    return any(carried)


def _pair(text: str) -> tuple[str, str]:
    name, found, value = text.partition("=")
    if not found:
        raise argparse.ArgumentTypeError(f"{text!r} is not NAME=VALUE")
    return name, value


def _answer(text: str) -> tuple[str, object]:
    name, value = _pair(text)
    return name, json.loads(value)


def build_parser() -> argparse.ArgumentParser:
    """Read the stub's own options first; everything after the connector belongs to the tool."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connector", help="a catalog connector id, or a JSON spec file")
    parser.add_argument("argv", nargs=argparse.REMAINDER, help="the tool's own args")
    parser.add_argument("--key", default=_STUB_KEY, help="a made-up key shaped like the real one")
    parser.add_argument("--field", type=_pair, action="append", default=[], help="NAME=VALUE")
    parser.add_argument("--answer", type=_answer, action="append", default=[])
    parser.add_argument("--host", action="append", default=[], help="a name under a wildcard host")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if not asyncio.run(stub_call(args)):
        print("No request carried the credential.", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
