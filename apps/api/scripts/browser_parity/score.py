"""Score one engine's page against Chrome's, and group failures by cause across sites."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
import re

#: Share of Chrome's words or controls an engine must show to count as matching it.
MIN_RECALL = 0.9
#: Under this share of Chrome's words the page is as good as blank.
BLANK_RECALL = 0.1
#: How far an engine's share of clickable controls may sit under Chrome's.
MAX_HIT_DROP = 0.15
#: How many missing controls and words to name per site.
SAMPLE = 8
#: Chrome showing fewer words than this got a wall or a shell, not a site.
MIN_WORDS = 20

_URL = re.compile(r"(https?|blob|data):\S+")
_NUMBER = re.compile(r"\b[0-9a-f]*\d[0-9a-f]*\b")


class Failure(StrEnum):
    """What a person using the page would notice first."""

    LOAD = "load failed"
    BLANK = "blank page"
    TEXT = "missing text"
    CONTROLS = "missing controls"
    CLICK = "clicks land elsewhere"
    TYPING = "typing does nothing"


@dataclass
class Page:
    """What one engine made of one recorded site."""

    text: str = ""
    controls: list[str] = field(default_factory=list)
    in_view: int = 0
    hit: int = 0
    #: Whether text typed into the first text field arrived; None when there was no field.
    typed: bool | None = None
    errors: list[str] = field(default_factory=list)
    failure: str | None = None
    seconds: float = 0.0
    peak_mb: float = 0.0


@dataclass
class Verdict:
    """How an engine compares with Chrome on one site."""

    text_recall: float
    control_recall: float
    failures: list[Failure]
    #: A few of the words and controls Chrome showed and the engine did not, and the reverse.
    missing: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)


def _recall(expected: Counter[str], seen: Counter[str]) -> float:
    total = expected.total()
    return 1.0 if total == 0 else (expected & seen).total() / total


def _words(page: Page) -> Counter[str]:
    return Counter(re.findall(r"\w+", page.text.lower()))


def is_site(chrome: Page) -> bool:
    """Whether Chrome got a page worth comparing, rather than a wall or an empty shell."""
    return chrome.failure is None and _words(chrome).total() >= MIN_WORDS


def compare(page: Page, chrome: Page) -> Verdict:
    """Compare a page with Chrome's load of the same recording."""
    if page.failure is not None:
        return Verdict(0.0, 0.0, [Failure.LOAD])
    text = _recall(_words(chrome), _words(page))
    controls = _recall(Counter(chrome.controls), Counter(page.controls))
    failures: list[Failure] = []
    if text < BLANK_RECALL:
        failures.append(Failure.BLANK)
    elif text < MIN_RECALL:
        failures.append(Failure.TEXT)
    if controls < MIN_RECALL:
        failures.append(Failure.CONTROLS)
    if chrome.in_view and page.in_view:
        if page.hit / page.in_view < chrome.hit / chrome.in_view - MAX_HIT_DROP:
            failures.append(Failure.CLICK)
    if chrome.typed and not page.typed:
        failures.append(Failure.TYPING)
    return Verdict(
        round(text, 3),
        round(controls, 3),
        failures,
        missing=_sample(chrome, page) if failures else [],
        extra=_sample(page, chrome) if failures else [],
    )


def _sample(shown: Page, other: Page) -> list[str]:
    """Up to SAMPLE controls and SAMPLE words on shown that other lacks."""
    controls = Counter(shown.controls) - Counter(other.controls)
    words = _words(shown) - _words(other)
    return [*list(controls)[:SAMPLE], *(f"word:{word}" for word in list(words)[:SAMPLE])]


def error_shape(error: str) -> str:
    """An error with its URLs and numbers removed, so one cause reads the same on every site."""
    return _NUMBER.sub("N", _URL.sub("URL", error))[:160]


def causes(failing: dict[str, list[str]]) -> list[tuple[str, list[str]]]:
    """Error shapes seen on failing sites (site to errors Chrome did not throw), widest first."""
    sites: dict[str, set[str]] = defaultdict(set)
    for site, errors in failing.items():
        for error in errors:
            sites[error_shape(error)].add(site)
    return sorted(((shape, sorted(on)) for shape, on in sites.items()), key=lambda c: -len(c[1]))
