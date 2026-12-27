"""How an ask can be answered: its buttons and what words are for, decided here once for every place that shows it."""

from collections.abc import Callable, Sequence
from datetime import datetime, time, timedelta
from typing import Final

from app.constants.tasks import (
    LATER_AT_LEAST,
    LATER_IN_THE_EVENING,
    LATER_IN_THE_MORNING,
    MailFate,
    TaskNeed,
)
from app.models.task_ask_models import (
    AskAction,
    AskButton,
    AskField,
    AskTime,
    AskWays,
    ButtonNeeds,
    ButtonOpens,
    FieldTakes,
    LinkAnswer,
)
from app.schemas.tasks import TaskAskResponse

_ON_IT: Final = "GAIA is on it"
_STOPPED: Final = "Stopped"
_YES_NO: Final = frozenset({"yes", "no"})

_INSTEAD: Final = AskField(label="Ask or change something", send="Send", said=_ON_IT)
_ABOUT_IT: Final = AskField(label="Ask about this", send="Ask", said=_ON_IT)
_ANOTHER_PLACE: Final = AskField(
    label="Paste a link or name a site", send="Look there", said="Watching it there now"
)
_WITHOUT_IT: Final = AskField(label="Or say what to use instead", send="Send", said=_ON_IT)
_FIX: Final = AskButton(label="Fix it", opens=ButtonOpens.SETTINGS)
_CONNECT: Final = AskButton(label="Connect", opens=ButtonOpens.SIGN_IN)
_SIGN_IN: Final = AskButton(label="Sign in", opens=ButtonOpens.SIGN_IN)
_CHOOSE_START: Final = AskButton(label="Choose when it starts", opens=ButtonOpens.START)
_READ: Final = AskButton(label="Mark as read", short="Got it", answer=LinkAnswer.YES)
_ASK_AGAIN: Final = AskButton(label="Ask me again", answer=LinkAnswer.AGAIN, said=_ON_IT)
_DROP: Final = AskButton(
    label="Drop it", is_main=False, answer=LinkAnswer.DROP, said=_STOPPED, is_undoable=True
)
_STOP_WATCHING: Final = _DROP.model_copy(update={"label": "Stop watching"})


def ways_of(ask: TaskAskResponse, *, is_repeating: bool, times: Sequence[AskTime]) -> AskWays:
    """Return how the user can answer an ask; is_repeating says its task goes on without an answer.

    times are those it can be put off to: only the ones an answer is still of use at are offered.
    """
    if ask.asked_back is not None:
        return AskWays()
    if ask.is_missed:
        return _to_missed(ask, is_repeating=is_repeating)
    in_time = [each for each in times if ask.answer_by is None or each.at < ask.answer_by]
    return _WAYS[ask.kind](ask).model_copy(update={"later": in_time})


def morning_after(now: datetime) -> datetime:
    """Return tomorrow morning on the clock now is on."""
    tomorrow = now.date() + timedelta(days=1)
    return datetime.combine(tomorrow, time(LATER_IN_THE_MORNING), tzinfo=now.tzinfo)


def times_from(now: datetime) -> list[AskTime]:
    """Return when an ask can be put off to, soonest first; now is on the user's clock."""
    today = now.date()
    tonight = datetime.combine(today, time(LATER_IN_THE_EVENING), tzinfo=now.tzinfo)
    tomorrow = morning_after(now)
    until_monday = 7 - today.weekday()
    times: list[AskTime] = []
    if tonight - now >= LATER_AT_LEAST:
        times.append(_time("Tonight", tonight, "tonight"))
    times.append(_time("Tomorrow", tomorrow, "tomorrow"))
    if until_monday > 1:
        label = "Next Monday" if until_monday == 7 else "Monday"
        monday = morning_after(now + timedelta(days=until_monday - 1))
        times.append(_time(label, monday, "on Monday"))
    return times


def _time(label: str, at: datetime, day: str) -> AskTime:
    when = f"{at:%-I %p}"
    return AskTime(label=label, at=at, when=when, said=f"Back {day} at {when}")


def _to_draft(ask: TaskAskResponse) -> AskWays:
    them = ask.draft.call_name if ask.draft is not None else "them"
    send = AskButton(
        label=f"Send to {them}",
        answer=LinkAnswer.YES,
        said=f"Sending to {them}",
        is_undoable=True,
    )
    return AskWays(buttons=[send])


def _to_approval(ask: TaskAskResponse) -> AskWays:
    yes, no = _allow(ask.actions), _refuse(ask.actions)
    if ask.mails:
        no = no.model_copy(update={"label": _leave_out(ask), "label_chosen": None})
        to = ask.actions[0].to
        if len(ask.actions) == 1 and to is not None:
            yes = yes.model_copy(update={"label": f"Send to {to}", "short": "Send again"})
    return AskWays(buttons=[yes, no], field=_INSTEAD)


def _allow(actions: Sequence[AskAction]) -> AskButton:
    count, are_mails = len(actions), _are_messages(actions)
    yes = AskButton(
        label="Send it" if are_mails else "Yes",
        answer=LinkAnswer.YES,
        said="Going ahead",
        is_undoable=True,
    )
    if count == 1:
        cost = actions[0].cost
        return yes if cost is None else yes.model_copy(update={"label": f"Pay {cost.total}"})
    return yes.model_copy(
        update={
            "needs": ButtonNeeds.TICKS,
            "label": f"Send all {count}" if are_mails else f"Yes to all {count}",
            "label_chosen": "Send {chosen}" if are_mails else "Yes to {chosen}",
            "label_until": "Tick what to send" if are_mails else "Tick what to do",
        }
    )


def _refuse(actions: Sequence[AskAction]) -> AskButton:
    count, are_mails = len(actions), _are_messages(actions)
    no = AskButton(
        label="Don't send" if are_mails else "No",
        is_main=False,
        answer=LinkAnswer.NO,
        said="Left undone",
        is_undoable=True,
    )
    if count == 1:
        return no
    return no.model_copy(
        update={
            "needs": ButtonNeeds.TICKS,
            "label": no.label if are_mails else f"No to all {count}",
            "label_chosen": f"{no.label} {{chosen}}" if are_mails else "No to {chosen}",
        }
    )


def _are_messages(actions: Sequence[AskAction]) -> bool:
    """Whether each of them puts words in front of somebody, so a yes sends them."""
    return all(action.to and any(detail.written for detail in action.details) for action in actions)


def _to_question(ask: TaskAskResponse) -> AskWays:
    names = _choices(ask)
    if {name.lower() for name in names} == _YES_NO:
        ordered = sorted(names, key=str.lower, reverse=True)
        buttons = [
            AskButton(
                label=name,
                is_main=is_yes,
                answer=LinkAnswer.SAY,
                words=name,
                said=_ON_IT,
                is_undoable=True,
            )
            for name, is_yes in zip(ordered, (True, False), strict=True)
        ]
    else:
        buttons = [_pick()] if names or ask.takes_minutes else []
    return AskWays(buttons=buttons, field=_in_words(ask))


def _to_missed(ask: TaskAskResponse, *, is_repeating: bool) -> AskWays:
    """Take an answer all the same, or ask again; a task that comes round by itself is not let go for one question."""
    can_pick = _choices(ask) or ask.takes_minutes
    buttons = [_pick(), _ASK_AGAIN] if can_pick else [_ASK_AGAIN]
    return AskWays(
        buttons=buttons if is_repeating else [*buttons, _DROP],
        field=_in_words(ask),
    )


def _pick() -> AskButton:
    return AskButton(
        label="Choose one",
        label_until="Choose one",
        label_chosen="Answer: {chosen}",
        answer=LinkAnswer.SAY,
        needs=ButtonNeeds.PICK,
        said=_ON_IT,
        is_undoable=True,
    )


def _choices(ask: TaskAskResponse) -> list[str]:
    return [option.name for option in ask.options] or ask.choices


def _in_words(ask: TaskAskResponse) -> AskField:
    return AskField(
        label="Or answer in your own words" if _choices(ask) else "Answer in your own words",
        send="Answer",
        said=_ON_IT,
        is_undoable=True,
    )


def _to_undelivered(ask: TaskAskResponse) -> AskWays:
    again = [
        AskButton(label=choice, answer=LinkAnswer.SAY, words=choice, said=_ON_IT)
        for choice in ask.choices[:1]
    ]
    leave = AskButton(label=_leave_out(ask), is_main=False, answer=LinkAnswer.NO)
    address = AskField(
        label="Or give another address" if again else "Give another address",
        send="Send there",
        takes=FieldTakes.ADDRESS,
        said=_ON_IT,
    )
    return AskWays(buttons=[*again, leave], field=address)


def _leave_out(ask: TaskAskResponse) -> str:
    """Name the no to sending mails that reached nobody somewhere else."""
    lost = [mail for mail in ask.mails if mail.fate is not MailFate.WENT_OUT]
    if len(lost) > 1:
        return "Leave them out"
    name = lost[0].name if lost else None
    return f"Leave {name} out" if name else "Leave it out"


def _to_blind(ask: TaskAskResponse) -> AskWays:
    """Offer the sign-in that puts it right, else the place GAIA found or one they name."""
    if ask.connects is not None:
        return AskWays(buttons=[_SIGN_IN, _STOP_WATCHING])
    there = (
        []
        if ask.elsewhere is None
        else [
            AskButton(
                label=f"Watch {ask.elsewhere.site}",
                short="Watch it there",
                answer=LinkAnswer.YES,
                said=_ANOTHER_PLACE.said,
            )
        ]
    )
    return AskWays(buttons=[*there, _STOP_WATCHING], field=_ANOTHER_PLACE)


def _to_result(_: TaskAskResponse) -> AskWays:
    return AskWays(buttons=[_READ], field=_ABOUT_IT)


def _to_connect(ask: TaskAskResponse) -> AskWays:
    return AskWays(buttons=[_reaching(ask, _CONNECT, "Connect {app}")], field=_WITHOUT_IT)


def _to_reconnect(ask: TaskAskResponse) -> AskWays:
    return AskWays(buttons=[_reaching(ask, _SIGN_IN, "Sign in to {app}")], field=_WITHOUT_IT)


def _reaching(ask: TaskAskResponse, button: AskButton, named: str) -> AskButton:
    """Return the button that opens an app's sign-in, named after the app; its settings when it can't be told which."""
    if ask.connects is None:
        return _FIX
    if ask.connects_name is None:
        return button
    return button.model_copy(update={"label": named.format(app=ask.connects_name)})


def _to_broken_link(_: TaskAskResponse) -> AskWays:
    return AskWays(buttons=[_CHOOSE_START])


_WAYS: Final[dict[TaskNeed, Callable[[TaskAskResponse], AskWays]]] = {
    TaskNeed.DRAFT: _to_draft,
    TaskNeed.APPROVAL: _to_approval,
    TaskNeed.QUESTION: _to_question,
    TaskNeed.UNDELIVERED: _to_undelivered,
    TaskNeed.READ: _to_result,
    TaskNeed.CONNECT: _to_connect,
    TaskNeed.RECONNECT: _to_reconnect,
    TaskNeed.BLIND: _to_blind,
    TaskNeed.BROKEN_LINK: _to_broken_link,
}
