"""Request, response and routing types shared by the simulator server and its provider fixtures."""

import base64
from collections.abc import Callable
from dataclasses import dataclass, field
import re

Json = dict[str, "Json"] | list["Json"] | str | int | float | bool | None


@dataclass(frozen=True)
class Request:
    method: str
    host: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]
    body: bytes

    def basic(self) -> tuple[str, str] | None:
        scheme, _, value = self.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return None
        user, _, password = base64.b64decode(value).decode().partition(":")
        return user, password

    def credential(self) -> str:
        """Return the bearer, token or basic-user secret the request presents, or empty."""
        scheme, _, value = self.headers.get("authorization", "").partition(" ")
        if scheme.lower() in ("bearer", "token"):
            return value
        if (pair := self.basic()) is not None:
            return pair[0]
        return ""


@dataclass(frozen=True)
class Response:
    status: int = 200
    body: Json = None
    headers: dict[str, str] = field(default_factory=dict)
    raw: str | None = None


Handler = Callable[[Request], Response] | Response | dict[str, Json] | list[Json]


# Whether a request signs in with the one valid key.
Check = Callable[[Request, str], bool]


def bearer(req: Request, key: str) -> bool:
    """Take the key as a Bearer or token authorization, or as a Basic pair's user."""
    return req.credential() == key


def header(name: str, template: str = "{key}") -> Check:
    """Take the key in the named header, written as the template says."""
    return lambda req, key: req.headers.get(name.lower()) == template.format(key=key)


def basic(user: str, password: str) -> Check:
    """Take exactly this Basic pair, with {key} where the key goes."""
    return lambda req, key: req.basic() == (user.format(key=key), password.format(key=key))


def every(*checks: Check) -> Check:
    """Take a request only when each check does, for a provider that wants two headers."""
    return lambda req, key: all(check(req, key) for check in checks)


def ok(body: Json, status: int = 200) -> Response:
    return Response(status=status, body=body)


@dataclass(frozen=True)
class Route:
    method: str
    pattern: str
    handler: Handler
    # A route the provider serves before any credential (a device-code start).
    public: bool = False

    def matches(self, req: Request) -> bool:
        return self.method in (req.method, "*") and re.fullmatch(self.pattern, req.path) is not None

    def respond(self, req: Request) -> Response:
        if callable(self.handler):
            return self.handler(req)
        if isinstance(self.handler, Response):
            return self.handler
        return ok(self.handler)


@dataclass(frozen=True)
class Service:
    """One provider API: the hosts it answers on, what a valid credential is, and its routes."""

    name: str
    hosts: tuple[str, ...]
    # The one secret a connector connected with this provider presents.
    key: str
    authenticated: Check
    refusal: Response
    routes: tuple[Route, ...]
