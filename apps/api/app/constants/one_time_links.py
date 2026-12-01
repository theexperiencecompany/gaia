"""One-time links: the code length every kind shares, each kind's Redis prefix, page and lifetime."""

from enum import StrEnum
from typing import Final

#: 16 bytes -> 128 bits, unguessable online (every test is a request to a rate-limited route).
ONE_TIME_LINK_CODE_BYTES: Final = 16


class OneTimeLinkKind(StrEnum):
    """What a one-time link opens; the value is its Redis key prefix."""

    CONNECT = "connect_link"
    SECRET_REQUEST = "secret_request_code"  # nosec B105 -- a key prefix, not a secret


#: The web page each kind's link opens, as /<path>/<code>.
ONE_TIME_LINK_PATHS: Final[dict[OneTimeLinkKind, str]] = {
    OneTimeLinkKind.CONNECT: "/connect",
    OneTimeLinkKind.SECRET_REQUEST: "/secret",
}

#: A "click to connect now" link, not a saved bookmark: keeps the pool of live codes small.
CONNECT_LINK_TTL_SECONDS: Final = 60 * 60
