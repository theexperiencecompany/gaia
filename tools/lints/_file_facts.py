"""What a rule extracts from one file, kept on disk by the file's content.

A rule that reads the whole app to judge one change re-parsed about 4,000 unchanged files on
every run. Split into an extraction that reads one file and a verdict over every file's facts,
it parses only what changed since any run on this machine, in any worktree. A fact is keyed by
the file's path and bytes and by the source of the lints, so an edit to either extracts it again.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ProcessPoolExecutor
import contextlib
from dataclasses import dataclass
import functools
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import sys
import time
from typing import Generic, TypeVar, cast

_HERE = Path(__file__).resolve().parent
#: Names another cache directory; the tests keep theirs apart with it.
CACHE_ENV = "GAIA_LINT_CACHE"
_KEPT_SECONDS = 14 * 24 * 3600
#: Past this many times the entries one run reads, the ones it did not read are dropped.
_KEPT_FACTOR = 4
_MIN_FILES_FOR_PARALLEL = 200
_CHUNK = 32

#: What an extraction returns: a value json gives back unchanged (dict, list, str, int, bool, None).
FactT = TypeVar("FactT")


def _cache_dir() -> Path:
    named = os.environ.get(CACHE_ENV)
    if named:
        return Path(named)
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "gaia-lints"


@functools.cache
def lint_version(sources: Path) -> str:
    """Digest the interpreter and every module the extraction may run: any of them shapes a fact."""
    digest = hashlib.sha256(sys.version.encode())
    for directory in sorted({_HERE, sources}):
        for source in sorted(directory.glob("*.py")):
            digest.update(source.read_bytes())
    return digest.hexdigest()[:16]


def _key(path: Path, prefix: str, context: str) -> str:
    # String work: pathlib's relative_to took half the time of a run that extracts nothing.
    named = str(path).removeprefix(prefix)
    return hashlib.sha256(f"{context}\0{named}\0".encode() + path.read_bytes()).hexdigest()


class FactStore:
    """Facts by key, in one file per name and version, shared by every checkout on this machine."""

    def __init__(self, name: str, version: str) -> None:
        self._path = _cache_dir() / f"{name}-{version}.json"
        self.facts: dict[str, object] = self._read()

    def _read(self) -> dict[str, object]:
        try:
            stored = json.loads(self._path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            # Absent, or half-written by a killed run: every fact is extracted again.
            return {}
        return cast("dict[str, object]", stored) if isinstance(stored, dict) else {}

    def save(self, used: Collection[str]) -> None:
        """Write the facts, dropping the ones no recent run used once they outnumber these."""
        if len(self.facts) > _KEPT_FACTOR * len(used):
            self.facts = {key: self.facts[key] for key in used}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        partial = self._path.with_suffix(f".{os.getpid()}.tmp")
        partial.write_text(json.dumps(self.facts, separators=(",", ":")), encoding="utf-8")
        partial.replace(self._path)
        for old in self._path.parent.glob("*.json"):
            # Another run may delete the same old file first.
            with contextlib.suppress(FileNotFoundError):
                if time.time() - old.stat().st_mtime > _KEPT_SECONDS:
                    old.unlink()


def _extract_all(extract: Callable[[Path], FactT], paths: list[Path], workers: int) -> list[FactT]:
    if workers < 2 or len(paths) < _MIN_FILES_FOR_PARALLEL:
        return [extract(path) for path in paths]
    if "fork" not in multiprocessing.get_all_start_methods():
        return [extract(path) for path in paths]
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("fork")) as pool:
        return list(pool.map(extract, paths, chunksize=_CHUNK))


@dataclass(frozen=True)
class Extraction(Generic[FactT]):
    """One rule's reading of one file, and all else its answer depends on."""

    #: The cache's file name.
    name: str
    #: Reads the file it is given, context, and nothing else.
    extract: Callable[[Path], FactT]
    #: What else shapes a fact: another context extracts every file again.
    context: str = ""
    #: The directory of the modules extract runs, when it is not this one.
    sources: Path = _HERE


def file_facts(
    extraction: Extraction[FactT], files: Sequence[Path], root: Path, *, workers: int = 1
) -> dict[Path, FactT]:
    """Return the extraction's answer for each file, running it only on content new to this machine.

    Args:
        root: Paths are keyed relative to it, so every checkout shares its facts.
        workers: Processes to extract with when many files are new.
    """
    store = FactStore(extraction.name, lint_version(extraction.sources))
    prefix = f"{root}{os.sep}"
    keys = {path: _key(path, prefix, extraction.context) for path in files}
    new = [path for path, key in keys.items() if key not in store.facts]
    fresh: dict[Path, FactT] = {}
    if new:
        fresh = dict(zip(new, _extract_all(extraction.extract, new, workers), strict=True))
        # A file saved between its hash and its reading gave a fact of content the key does not name.
        kept = {
            keys[path]: fact
            for path, fact in fresh.items()
            if path.is_file() and _key(path, prefix, extraction.context) == keys[path]
        }
        store.facts.update(kept)
        store.save([key for key in keys.values() if key in store.facts])
    return {
        path: fresh[path] if path in fresh else cast("FactT", store.facts[key])
        for path, key in keys.items()
    }
