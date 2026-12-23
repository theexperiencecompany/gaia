"""Overwrite every string a policy does not keep with fake text, deterministically per run.

Equal inputs map to equal outputs within one run (one random key, never stored), so unique
indexes and cross-collection references still hold. Output length equals input length, so
document and index sizes stay realistic. A kept string or object key the PII guard flags is
replaced like any other string and counted by path, so a personal value never reaches the writer.
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import hmac
import random
import re
import secrets
import string
from typing import Any, cast

from faker.providers.lorem.en_US import Provider as LoremProvider

from app.config.oauth_config import OAUTH_INTEGRATIONS
from gaia_db_migration.model_policy import CollectionPolicy, Rule, StringRule
from gaia_db_migration.paths import ARRAY_MARKER
from gaia_db_migration.pii import PiiGuard, is_opaque_id

WORDS: tuple[str, ...] = tuple(LoremProvider.word_list)
FAKE_EMAIL_DOMAIN = "example.org"
TOKEN_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
KEYS_PATH = "<object key>"


#: A key repeated this often at one path across prod is schema, not personal data.
SCHEMA_KEY_MIN_OCCURRENCES = 20
IDENTIFIER_SHAPED_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def schema_keys(inventory: Mapping[str, Any]) -> frozenset[tuple[str, str, str]]:
    """Return (collection, parent path, key) for every identifier-shaped key prod repeats at its path."""
    found: set[tuple[str, str, str]] = set()
    for collection, profile in inventory["collections"].items():
        for path, stats in profile["paths"].items():
            parent, _, key = path.rpartition(".")
            if stats["present"] >= SCHEMA_KEY_MIN_OCCURRENCES and IDENTIFIER_SHAPED_KEY.fullmatch(
                key
            ):
                found.add((collection, parent, key))
    return frozenset(found)


#: Ids the code itself defines (a platform integration such as "gmail", or a retired spelling of
#: one): they name code, never a person, and a snapshot that fakes them holds no user of any
#: real integration.
CODE_DEFINED_IDS = frozenset(
    spelling
    for integration in OAUTH_INTEGRATIONS
    for spelling in (integration.id, *integration.legacy_ids)
)


@dataclass
class Anonymiser:
    """One run's key, its PII guard, and the paths where the guard replaced a kept value."""

    guard: PiiGuard
    schema: frozenset[tuple[str, str, str]]
    collection: str = ""
    key: bytes = field(default_factory=lambda: secrets.token_bytes(32))
    replaced: Counter[str] = field(default_factory=Counter)

    def document(self, document: Mapping[str, Any], policy: CollectionPolicy) -> dict[str, Any]:
        return {
            self._key(key, "", policy): self._value(value, key, policy)
            for key, value in document.items()
        }

    def _value(self, value: object, path: str, policy: CollectionPolicy) -> object:
        if isinstance(value, str):
            return self._string(value, path, policy.rule(path))
        if isinstance(value, Mapping):
            return {
                self._key(key, path, policy): self._value(child, f"{path}.{key}", policy)
                for key, child in cast("Mapping[str, object]", value).items()
            }
        if isinstance(value, list):
            element_path = f"{path}{ARRAY_MARKER}"
            return [self._value(element, element_path, policy) for element in value]
        return value

    def _key(self, key: str, path: str, policy: CollectionPolicy) -> str:
        if (
            policy.declares(f"{path}.{key}" if path else key)
            or (self.collection, path, key) in self.schema
            or not self.guard.is_personal(key)
        ):
            return key
        self.replaced[f"{path}.{KEYS_PATH}"] += 1
        return fake_token(self._seed(key), len(key))

    def _seed(self, value: str) -> bytes:
        return hmac.new(self.key, value.encode(), hashlib.sha256).digest()

    def _string(self, value: str, path: str, rule: Rule | None) -> str:
        if isinstance(rule, frozenset):
            if value in rule:
                return value
            rule = None
        if rule is StringRule.IDENTIFIER and (is_opaque_id(value) or value in CODE_DEFINED_IDS):
            return value
        if rule is StringRule.KEEP:
            if not self.guard.is_personal(value):
                return value
            self.replaced[path] += 1
        if rule is None and is_timestamp(value):
            return value
        seed = self._seed(value)
        if rule is StringRule.FAKE_EMAIL:
            return f"user-{seed[:8].hex()}@{FAKE_EMAIL_DOMAIN}"
        if rule is StringRule.IDENTIFIER:
            return fake_token(seed, len(value))
        if not any(char.isspace() for char in value):
            return fake_like(seed, value)
        return fake_words(seed, len(value))


def is_timestamp(value: str) -> bool:
    """Whether a string is an ISO-8601 date or time, which holds no personal text to hide."""
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def fake_token(seed: bytes, length: int) -> str:
    """Return a base-36 token of exactly length characters; distinct seeds give distinct tokens."""
    number = int.from_bytes(seed)
    chars: list[str] = []
    while len(chars) < length:
        if number == 0:
            seed = hashlib.sha256(seed).digest()
            number = int.from_bytes(seed)
        number, digit = divmod(number, len(TOKEN_ALPHABET))
        chars.append(TOKEN_ALPHABET[digit])
    return "".join(chars)


def fake_like(seed: bytes, value: str) -> str:
    """Return a fake of value's shape: each letter a letter of its case, each digit a digit, the rest kept.

    One-word free text keeps passing the validators that read its shape ("one line of words").
    """
    rng = random.Random(seed)
    return "".join(
        rng.choice(string.ascii_uppercase if char.isupper() else string.ascii_lowercase)
        if char.isalpha()
        else rng.choice(string.digits)
        if char.isdigit()
        else char
        for char in value
    )


def fake_words(seed: bytes, length: int) -> str:
    """Return lorem words of exactly length characters, chosen by seed."""
    rng = random.Random(seed)
    parts: list[str] = []
    size = 0
    while size <= length:
        word = rng.choice(WORDS)
        parts.append(word)
        size += len(word) + 1
    cut = " ".join(parts)[:length]
    # A cut on a space would end on whitespace that a one-line validator strips.
    return cut[:-1] + rng.choice(string.ascii_lowercase) if cut.endswith(" ") else cut
