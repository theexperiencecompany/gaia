"""Every form a secret takes in text a person or a model reads, so whatever hides it hides them all.

Raw, URL-encoded, JSON-escaped, hex, and base64 (standard and URL-safe, at every
byte alignment, so it is caught inside a larger encoded blob such as a basic-auth
header). The connector scrubber and the browser run's secret masking both read this.
"""

import base64
import json
from urllib.parse import quote, quote_plus

# Below this an encoded fragment is too short to be the secret rather than noise.
_MIN_VARIANT_CHARS = 8
_BASE64_GROUP_BYTES = 3
_BASE64_GROUP_CHARS = 4
# Characters of a base64 alignment's prefix that the padding bytes touch.
_PAD_CHARS = {0: 0, 1: 2, 2: 3}


def _base64_cores(secret: bytes) -> set[str]:
    """Return the base64 text the secret encodes to wherever it sits in a larger stream."""
    cores: set[str] = set()
    for offset in range(_BASE64_GROUP_BYTES):
        padded = b"\0" * offset + secret
        whole = len(padded) // _BASE64_GROUP_BYTES * _BASE64_GROUP_CHARS
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            core = encode(padded).decode()[_PAD_CHARS[offset] : whole]
            if len(core) >= _MIN_VARIANT_CHARS:
                cores.add(core)
    return cores


def secret_variants(secret: str) -> set[str]:
    """Return every form of the secret a scrubber or mask has to look for."""
    raw = secret.encode()
    variants = {
        secret,
        # As a URL path keeps it (slashes bare), and as a query value encodes it.
        quote(secret),
        quote(secret, safe=""),  # pragma: no mutate — unreserved X is never encoded
        quote_plus(secret),
        json.dumps(secret)[1:-1],
        raw.hex(),
        raw.hex().upper(),
        *_base64_cores(raw),
    }
    return {variant for variant in variants if variant}
