"""The brief's slots: every count, time and link its prose voices is filled in by code.

The model writes a slot where a figure or a link goes (the grammar is brief_slot_models) and
code parses it into a typed slot and renders it from the facts. Outside its slots the prose
holds no web address, no time, and no figure that is not as it stands in a fact's title, its
own words (a detail, a quote) or a count a slot renders, so it cannot invent a count, a time
or a link; a typed time is sent back naming its slot.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from itertools import zip_longest
import re
from typing import cast

from app.agents.prompts import brief_check_prompts as says
from app.constants.task_work import TaskCompleter
from app.models.brief_candidate_models import BriefCandidate
from app.models.brief_item_models import ItemState
from app.models.brief_pool_models import DataSeries, SeriesShape
from app.models.brief_slot_models import (
    SLOT_FORMS,
    CountName,
    CountSlot,
    FactField,
    FactSlot,
    SeriesField,
    SeriesSlot,
    SlotKind,
    ValueSlot,
    value_slot_text,
)
from app.services.briefing.clock import UserClock, due_on
from app.services.briefing.formats import weekday


@dataclass(frozen=True)
class BriefFact:
    """What one fact's slots render; time is None when it has none.

    kind is the item's state and words its line's own words beyond the title, which hold
    what prose may claim of it; None for a fact that is no item (an event).
    """

    title: str
    time: str | None = None
    #: The time names a day (it is due, or back) rather than a clock time.
    time_is_day: bool = False
    count: int = 1
    kind: ItemState | None = None
    words: str | None = None
    #: The app its line names it under; None for a fact that is no item.
    app: str | None = None
    #: Who finished a done item, as its line says it; None for anything else.
    done_by: TaskCompleter | None = None
    #: A task linked to a stated goal: only such work may be called the goal's.
    goal_work: bool = False


def candidate_fact(
    candidate: BriefCandidate,
    clock: UserClock,
    *,
    title: str | None = None,
    kind: ItemState | None = None,
    words: str | None = None,
    goal_work: bool = False,
) -> BriefFact:
    """Return what a pool item's slots render: its title or the brief's words for it, its time, due or back day, its count."""
    due = due_on(candidate.due_at, clock) if candidate.due_at is not None else None
    back = due_on(candidate.back_at, clock) if candidate.back_at is not None else None
    return BriefFact(
        title=candidate.title if title is None else title,
        time=candidate.time or due or back,
        time_is_day=candidate.time is None and (due or back) is not None,
        count=candidate.count,
        kind=kind,
        words=words,
        app=candidate.app,
        done_by=candidate.finished_by,
        goal_work=goal_work,
    )


def figure(value: float) -> str:
    """Say a computed value as the brief writes it: 2 for 2.0, 2.5 for 2.5."""
    return f"{value:g}"


def series_figures(series: DataSeries) -> dict[SeriesField, str]:
    """Return what each series slot renders; a categorical series has no latest."""
    ys = [p.y for p in series.points]
    peak = max(series.points, key=lambda p: p.y)
    timed = series.shape is SeriesShape.TIME_SERIES
    figures = {
        SeriesField.TOTAL: figure(sum(ys)),
        SeriesField.PEAK: figure(peak.y),
        SeriesField.PEAK_AT: weekday(date.fromisoformat(peak.x)) if timed else peak.x,
        SeriesField.LOW: figure(min(ys)),
    }
    if timed:
        figures[SeriesField.LATEST] = figure(ys[-1])
    return figures


@dataclass(frozen=True)
class SlotValues:
    """Everything a slot can render: the facts by id, the counts (zeros left out) and series figures."""

    facts: Mapping[int, BriefFact]
    counts: Mapping[CountName, int]
    series: Mapping[str, Mapping[SeriesField, str]] = field(default_factory=dict)
    #: Figures the facts' own words carry ("1x" in a quoted ask), which prose may quote as they stand.
    quoted: frozenset[str] = frozenset()
    #: The apps the brief could not read, which its message names, each once.
    unread: tuple[str, ...] = ()


class SlotError(ValueError):
    """A slot names no count or fact the brief offered."""


_KINDS = "|".join(re.escape(kind.value) for kind in SlotKind)
_FACT = re.escape(SlotKind.FACT.value)
_VALUE_SLOT_RE = re.compile(rf"\[\[({_KINDS}):(\w+)(?:\.(\w+))?\]\]")
# A link's phrase holds a word: "[ ](fact:1)" renders blank, so it is left as a malformed slot.
LINK_SLOT_RE = re.compile(rf"\[([^\[\]\n]*[^\[\]\s][^\[\]\n]*)\]\({_FACT}:(\d+)\)")
# What is left of a slot the model mangled once every well-formed one is taken out.
_KIND_PREFIXES = "|".join(rf"\b{re.escape(kind.value)}:" for kind in SlotKind)
_SLOT_RESIDUE_RE = re.compile(
    rf"\[[^\[\]\n]*\]\([^)\n]*\)|\S*(?:[\[\]]|\({_FACT}:|{_KIND_PREFIXES})\S*"
)
_WEB_ADDRESS_RE = re.compile(r"\S*(?:://|www\.)\S*")
_TITLE_SLOT_RE = re.compile(rf"\[\[{_FACT}:(\d+)\]\]")
_ANY_SLOT_RE = re.compile(rf"\[\[(?:{_KINDS}):\w+(?:\.\w+)?\]\]")
# A value slot, or several listed ("[[fact:1.time]], [[fact:2.time]] and [[fact:3.time]]").
_SLOT_LIST_RE = re.compile(
    rf"{_ANY_SLOT_RE.pattern}(?:(?:,\s*(?:and\s+|or\s+)?|\s+(?:and|or|/|&)\s+){_ANY_SLOT_RE.pattern})*"
    r"(?:,\s*respectively)?"
)
# A count slot, then the plural verb it governs a few plain words on ("[[count:x]] of your tasks are").
_COUNT_VERB_RE = re.compile(
    rf"\[\[{re.escape(SlotKind.COUNT.value)}:(\w+)\]\](?:\s+[\w']+){{0,4}}?\s+(are|were|have)\b"
)
_SINGULAR = {"are": "is", "were": "was", "have": "has"}
# "at" before a time slot, which reads only before a clock time ("at [[fact:3.time]]").
_AT_TIME_RE = re.compile(
    rf"\bat\s+(\[\[{_FACT}:(\d+)\.{re.escape(FactField.TIME.value)}\]\])", re.I
)
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_SENTENCE_BREAK_RE = re.compile(rf"({_SENTENCE_END_RE.pattern})")
# A meridiem the prose writes itself, as "[[fact:N.time]] PM" does after a time that holds one.
_MERIDIEM_RE = re.compile(r"\s{0,4}([AaPp](?:\.[Mm]\.|[Mm]\b))")
# What a sentence wraps around a word it quotes from a title ("the Q3 interviews,").
_WORD_EDGES = "()\"'.,;:!?"
#: The forms a fact slot takes: its title, and each field.
_FACT_FORMS = SLOT_FORMS[1 : 2 + len(FactField)]


def _either(forms: Iterable[str]) -> str:
    listed = list(forms)
    return f"{', '.join(listed[:-1])} or {listed[-1]}"


def _fact(key: str, values: SlotValues) -> BriefFact:
    fact = values.facts.get(int(key)) if key.isdigit() else None
    if fact is None:
        raise SlotError(says.NO_SUCH_FACT.format(slot=f"{SlotKind.FACT.value}:{key}"))
    return fact


def _count_slot(written: str, key: str, field_name: str | None, values: SlotValues) -> CountSlot:
    if field_name is not None:
        raise SlotError(says.COUNT_HAS_NO_FIELD.format(written=written))
    offered = {slot.value: slot for slot, n in values.counts.items() if n}
    if key not in offered:
        raise SlotError(
            says.NO_SUCH_COUNT.format(
                slot=value_slot_text(SlotKind.COUNT, key),
                offered=", ".join(offered) or says.NO_COUNTS_OFFERED,
            )
        )
    return CountSlot(offered[key])


def _series_slot(written: str, key: str, field_name: str | None, values: SlotValues) -> SeriesSlot:
    figures = values.series.get(key)
    if figures is None:
        raise SlotError(says.NO_SUCH_SERIES.format(written=written, id=key))
    offered = {f.value: f for f in figures}
    if field_name not in offered:
        raise SlotError(
            says.SERIES_FIELDS.format(
                written=written,
                id=key,
                fields=", ".join(offered),
                form=value_slot_text(SlotKind.SERIES, key, "field"),
            )
        )
    return SeriesSlot(key, offered[field_name])


def _fact_slot(written: str, key: str, field_name: str | None, values: SlotValues) -> FactSlot:
    fact = _fact(key, values)
    if field_name is None:
        return FactSlot(int(key))
    if field_name == FactField.TIME and fact.time is not None:
        return FactSlot(int(key), FactField.TIME)
    if field_name == FactField.COUNT and fact.count > 1:
        return FactSlot(int(key), FactField.COUNT)
    if field_name in {f.value for f in FactField}:
        raise SlotError(says.FACT_HAS_NO_FIELD.format(written=written, id=key, field=field_name))
    raise SlotError(says.FACT_SLOT_FORMS.format(written=written, forms=_either(_FACT_FORMS)))


_PARSERS: Mapping[SlotKind, Callable[[str, str, str | None, SlotValues], ValueSlot]] = {
    SlotKind.COUNT: _count_slot,
    SlotKind.FACT: _fact_slot,
    SlotKind.SERIES: _series_slot,
}


def _parsed(match: re.Match[str], values: SlotValues) -> ValueSlot:
    """Parse a written value slot into the slot it names; raises SlotError when the facts hold none."""
    kind, key, field_name = match.groups()
    return _PARSERS[SlotKind(kind)](match.group(0), key, field_name, values)


def _rendered(slot: ValueSlot, values: SlotValues) -> str:
    """Return what a parsed slot renders."""
    if isinstance(slot, CountSlot):
        return str(values.counts[slot.name])
    if isinstance(slot, SeriesSlot):
        return values.series[slot.series_id][slot.field]
    fact = values.facts[slot.fact_id]
    if slot.field is FactField.TIME and fact.time is not None:
        return fact.time
    return str(fact.count) if slot.field is FactField.COUNT else fact.title


def _value(match: re.Match[str], values: SlotValues) -> str:
    return _rendered(_parsed(match, values), values)


def figures_in(texts: Iterable[str]) -> frozenset[str]:
    """Return every word with a digit the texts hold, as prose would quote it."""
    return frozenset(
        word.strip(_WORD_EDGES)
        for text in texts
        for word in text.split()
        if any(ch.isdigit() for ch in word)
    )


def _rendered_by_slot(values: SlotValues) -> list[tuple[str, str]]:
    """Return every slot a typed figure can come from, beside the value it renders.

    A count slot is left out: its figure is in _counted, so prose that types it is never flagged.
    """
    slots = [
        (str(FactSlot(fact_id, FactField.TIME)), fact.time)
        for fact_id, fact in values.facts.items()
        if fact.time is not None
    ]
    slots += [
        (str(SeriesSlot(series_id, figure_field)), text)
        for series_id, figures in values.series.items()
        for figure_field, text in figures.items()
    ]
    return slots


def _counted(values: SlotValues) -> set[str]:
    """Return every count a slot renders: a [COUNTS] count, a request count, a series figure.

    A count typed as it stands is the same figure its slot renders. Times are never counted
    here: an event is referred to through its time slot.
    """
    counted = {str(n) for n in values.counts.values() if n}
    counted |= {str(fact.count) for fact in values.facts.values() if fact.count > 1}
    counted |= {text for figures in values.series.values() for text in figures.values()}
    return counted


def _names(values: SlotValues) -> list[str]:
    """Return every name the facts carry: each title, each item's app, each app left unread."""
    titles = [fact.title for fact in values.facts.values()]
    apps = [fact.app for fact in values.facts.values() if fact.app is not None]
    return [*titles, *apps, *values.unread]


def _typed_figures(text: str, values: SlotValues) -> list[str]:
    """Return each word with a digit no fact carries as it stands: no name, own words or count.

    A digit inside a name the facts carry ("Context7", "Mem0") is the name's, never a figure.
    """
    held = {
        word.casefold()
        for word in (
            {word.strip(_WORD_EDGES) for name in _names(values) for word in name.split()}
            | values.quoted
            | _counted(values)
        )
    }
    words = [word.strip(_WORD_EDGES) for word in text.split()]
    return [
        word
        for word in words
        if any(ch.isdigit() for ch in word) and not _held(word.casefold(), held)
    ]


def _held(word: str, held: set[str]) -> bool:
    """Say whether a typed word is held figures: as it stands, case aside, plural ("1:1s"), possessive ("Mem0's") or hyphened ("300-user")."""
    stem = word.removesuffix("'s").removesuffix("\u2019s")
    if word in held or stem in held or word.removesuffix("s") in held:
        return True
    parts = word.split("-")
    figures = [part for part in parts if any(ch.isdigit() for ch in part)]
    return len(parts) > 1 and all(_held(part, held) for part in figures)


def _typed_figure_problem(field_name: str, word: str, values: SlotValues) -> str:
    """Name the slot that renders a typed figure, so the retry writes it; else ask for words."""
    # Any word of what a slot renders: the "13" of "Fri Nov 13", the "11" of "11:00 AM".
    slots = {
        slot: value
        for slot, value in _rendered_by_slot(values)
        if word == value or any(word in (part, part.split(":")[0]) for part in value.split())
    }
    if slots:
        return says.TYPED_SLOT_FIGURE.format(
            field=field_name,
            word=word,
            slots=" or ".join(slots),
            rendered=" or ".join(repr(value) for value in dict.fromkeys(slots.values())),
        )
    return says.TYPED_LOOSE_FIGURE.format(field=field_name, word=word)


def _echo(text: str, match: re.Match[str], value: str) -> re.Match[str] | None:
    """Return what the prose wrote right after a slot that the slot already renders, if anything."""
    echoed = re.compile(rf"\s*(\(?{re.escape(value)}\)?)(?![\w:])").match(text, match.end())
    if echoed is not None:
        return echoed
    meridiem = _MERIDIEM_RE.match(text, match.end())
    return meridiem if meridiem is not None and _MERIDIEM_RE.search(value) else None


def _echo_problems(field_name: str, text: str, values: SlotValues) -> tuple[list[str], str]:
    """Name each figure written after a slot that renders it; return them and the text without them."""
    problems: list[str] = []
    spans: list[tuple[int, int]] = []
    for match in _VALUE_SLOT_RE.finditer(text):
        try:
            value = _value(match, values)
        except SlotError:
            continue
        echoed = _echo(text, match, value)
        if echoed is not None:
            problems.append(
                says.ECHOED_FIGURE.format(
                    field=field_name, echoed=echoed.group(1), slot=match.group(0), value=value
                )
            )
            spans.append(echoed.span(1))
    for start, end in reversed(spans):
        text = text[:start] + text[end:]
    return problems, text


def _agreement_problems(field_name: str, text: str, values: SlotValues) -> list[str]:
    """Name each count slot that renders 1 yet governs a plural verb."""
    return [
        says.COUNT_OF_ONE_PLURAL.format(
            field=field_name,
            slot=value_slot_text(SlotKind.COUNT, match.group(1)),
            verb=match.group(2),
            singular=_SINGULAR[match.group(2)],
        )
        for match in _COUNT_VERB_RE.finditer(text)
        if match.group(1) in {name.value for name, n in values.counts.items() if n == 1}
    ]


def _day_at_problems(field_name: str, text: str, values: SlotValues) -> list[str]:
    """Name each time slot written after "at" that renders a day, never a clock time."""
    problems: list[str] = []
    for match in _AT_TIME_RE.finditer(text):
        fact = values.facts.get(int(match.group(2)))
        if fact is not None and fact.time_is_day:
            problems.append(
                says.DAY_AT_TIME.format(field=field_name, slot=match.group(1), day=fact.time)
            )
    return problems


def sentence_breaks(text: str) -> list[tuple[str, str]]:
    """Split prose into its sentences and lines, each with the break that follows it."""
    pieces = _SENTENCE_BREAK_RE.split(text)
    paired = zip_longest(pieces[::2], pieces[1::2], fillvalue="")
    return [(s, gap) for s, gap in paired if s.strip()]


def sentences(text: str) -> list[str]:
    """Split prose into its sentences and lines."""
    return [sentence for sentence, _ in sentence_breaks(text)]


def unslotted(text: str) -> str:
    """Return the text as the model typed it outside its slots: each link's phrase, no value slot."""
    return LINK_SLOT_RE.sub(r"\1", _VALUE_SLOT_RE.sub("", text))


def _names_in_words(title: str, sentence: str) -> bool:
    """Whether the sentence says the title in its own words, outside every slot."""
    return any(title.casefold() in words.casefold() for words in _ANY_SLOT_RE.split(sentence))


def _word_key(word: str) -> str:
    """Return a word as two spellings of it compare: casefolded, unwrapped, never possessive."""
    return word.casefold().strip(_WORD_EDGES).removesuffix("'s").removesuffix("\u2019s")


def _title_opening_before(title: str, before: str) -> str | None:
    """Return the words that end before and open the title, so a slot after them says them twice."""
    said = before.split()
    opening = [_word_key(word) for word in title.split()]
    for n in range(min(len(said), len(opening)), 0, -1):
        if [_word_key(word) for word in said[-n:]] == opening[:n]:
            return " ".join(said[-n:])
    return None


def _title_echo_problems(field_name: str, text: str, values: SlotValues) -> list[str]:
    """Name each title slot whose sentence already names its fact in words, or runs into its opening.

    A title several facts share (two 1:1s) is said once per fact, so it is never an echo; it still
    must not follow its own opening words.
    """
    shared = Counter(fact.title.casefold() for fact in values.facts.values())
    problems: list[str] = []
    for sentence in _SENTENCE_END_RE.split(text):
        for match in _TITLE_SLOT_RE.finditer(sentence):
            fact = values.facts.get(int(match.group(1)))
            if fact is None:
                continue
            before = _ANY_SLOT_RE.split(sentence[: match.start()])[-1]
            opening = _title_opening_before(fact.title, before)
            if opening is not None:
                problems.append(
                    says.TITLE_AFTER_ITS_OPENING.format(
                        field=field_name, words=opening, slot=match.group(0), title=fact.title
                    )
                )
            elif shared[fact.title.casefold()] == 1 and _names_in_words(fact.title, sentence):
                problems.append(
                    says.ECHOED_TITLE.format(
                        field=field_name, title=fact.title, slot=match.group(0)
                    )
                )
    return list(dict.fromkeys(problems))


def slot_problems(
    field_name: str, text: str, values: SlotValues, *, may_quote_figures: bool = False
) -> list[str]:
    """Name every slot in one prose field that is malformed or unknown, and every figure it typed.

    may_quote_figures lets the field type figures: an item's wording quotes its own line's.
    """
    problems: list[str] = []
    for match in [*_VALUE_SLOT_RE.finditer(text), *LINK_SLOT_RE.finditer(text)]:
        try:
            if match.re is LINK_SLOT_RE:
                _fact(match.group(2), values)
            else:
                _parsed(match, values)
        except SlotError as exc:
            problems.append(says.SLOT_PROBLEM.format(field=field_name, problem=exc))
    problems += _title_echo_problems(field_name, text, values)
    problems += _agreement_problems(field_name, text, values)
    problems += _day_at_problems(field_name, text, values)
    echoes, text = _echo_problems(field_name, text, values)
    problems += echoes
    bare = unslotted(text)
    problems += [
        says.MALFORMED_SLOT.format(
            field=field_name, written=match.group(0), forms=_either(SLOT_FORMS)
        )
        for match in _SLOT_RESIDUE_RE.finditer(bare)
    ]
    bare = _SLOT_RESIDUE_RE.sub(" ", bare)  # pragma: no mutate — digit-free either way
    typed = [] if may_quote_figures else _typed_figures(bare, values)
    problems += [_typed_figure_problem(field_name, word, values) for word in dict.fromkeys(typed)]
    problems += [
        says.TYPED_ADDRESS.format(
            field=field_name, address=match.group(0), fact=SlotKind.FACT.value
        )
        for match in _WEB_ADDRESS_RE.finditer(bare)
    ]
    return problems


def render_slots(text: str, values: SlotValues, links: Mapping[int, str]) -> str:
    """Fill every slot; a fact's phrase gets the fact's address in links once, else stays text.

    Raises SlotError on a slot slot_problems would have named.
    """
    linked: set[int] = set()

    def link(match: re.Match[str]) -> str:
        phrase, fact_id = match.group(1), int(match.group(2))
        _fact(match.group(2), values)
        url = links.get(fact_id)
        if url is None or fact_id in linked:
            return cast("str", phrase)
        linked.add(fact_id)
        return f"[{phrase}]({url})"

    def fill(listed: re.Match[str]) -> str:
        """Fill the slots; a list of them that all render one value says it once."""
        written = listed.group(0)
        said = {_value(m, values) for m in _VALUE_SLOT_RE.finditer(written)}
        if len(said) == 1 and len(_VALUE_SLOT_RE.findall(written)) > 1:
            return said.pop()
        return _VALUE_SLOT_RE.sub(lambda m: _value(m, values), written)

    return _SLOT_LIST_RE.sub(fill, LINK_SLOT_RE.sub(link, text))


def referenced_facts(text: str) -> set[int]:
    """Return the id of every fact a slot in the text speaks of."""
    named = {
        int(m.group(2))
        for m in _VALUE_SLOT_RE.finditer(text)
        if SlotKind(m.group(1)) is SlotKind.FACT and m.group(2).isdigit()
    }
    return named | {int(m.group(2)) for m in LINK_SLOT_RE.finditer(text)}
