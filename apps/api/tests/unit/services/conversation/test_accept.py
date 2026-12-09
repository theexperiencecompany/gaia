"""accept: append, publish the entry and any display change, then run the effects in order."""

from app.models.conversation_frame_models import EntryFrame, LiveTask, StateFrame
from app.models.conversation_log_models import (
    CancelWork,
    DisplayState,
    KickStep,
    StartAck,
    StopBy,
    WorkOutcome,
)
from app.models.work_cancel_models import WorkCancelled
from app.services.conversation.log import accept
from tests.helpers import captured_wide_event
from tests.unit.services.conversation.log_helpers import asked, finished, started, stop, user
from tests.unit.services.conversation.runtime_doubles import (
    CONVERSATION,
    USER,
    EffectCall,
    Runtime,
)


async def test_accept_publishes_the_entry_and_runs_the_effects_in_order() -> None:
    rt = Runtime()
    accepted = await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert rt.frames.published == [
        EntryFrame(seq=1, at=accepted.appended.logged.at, entry=user("u1")),
        StateFrame(head=1, display=DisplayState.THINKING, work=()),
    ]
    assert rt.effects.calls == [EffectCall("kick"), EffectCall("start_ack", "u1")]
    assert rt.effects.addressed == [(CONVERSATION, USER), (CONVERSATION, USER)]
    assert rt.frames.conversations == [CONVERSATION]
    assert (accepted.failed_effects, accepted.kick_failed) == ((), False)
    assert accepted.cancelled == WorkCancelled()


async def test_a_duplicate_publishes_nothing_and_runs_no_effects() -> None:
    rt = Runtime()
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    rt.frames.published.clear()
    rt.effects.calls.clear()
    again = await accept(rt.ports, CONVERSATION, USER, user("u1"))
    assert again.appended.duplicate
    assert (rt.frames.published, rt.effects.calls) == ([], [])
    assert (again.failed_effects, again.cancelled) == ((), WorkCancelled())


async def test_a_work_change_publishes_a_state_frame_after_the_entry() -> None:
    rt = Runtime()
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    rt.frames.published.clear()
    await accept(rt.ports, CONVERSATION, USER, started("w", "t1", 1))
    assert [frame.kind for frame in rt.frames.published] == ["entry", "state"]
    assert rt.frames.published[-1] == StateFrame(
        head=2,
        display=DisplayState.THINKING,
        work=(LiveTask(task_id="t1", awaiting_approval=False),),
    )


async def test_a_failing_effect_keeps_the_entry_and_the_rest_still_run() -> None:
    rt = Runtime()
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    await accept(rt.ports, CONVERSATION, USER, started("w", "t1", 1))
    rt.effects.calls.clear()
    rt.effects.failing = frozenset({"cancel_work"})
    async with captured_wide_event() as event:
        accepted = await accept(rt.ports, CONVERSATION, USER, stop("s"))
    assert event["errors"] == [
        {
            "msg": "conversation effect failed after its entry was appended",
            "effect": "CancelWork",
            "error": "cancel_work failed",
            "error_type": "RuntimeError",
            "conversation_id": CONVERSATION,
        }
    ]
    assert (await rt.entries())[-1].entry == stop("s")
    assert accepted.failed_effects == (CancelWork(task_ids=("t1",), by=StopBy.USER),)
    assert not accepted.kick_failed
    rt.effects.failing = frozenset({"kick"})
    accepted = await accept(rt.ports, CONVERSATION, USER, user("u4"))
    assert (await rt.entries())[-1].entry == user("u4")
    assert rt.effects.calls[-2:] == [EffectCall("kick"), EffectCall("start_ack", "u4")]
    assert (accepted.failed_effects, accepted.kick_failed) == ((KickStep(),), True)
    assert StartAck(message_id="u4") in accepted.appended.effects


async def test_a_stop_with_no_work_releases_the_browser_for_the_users_conversation() -> None:
    rt = Runtime()
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    rt.effects.addressed.clear()
    await accept(rt.ports, CONVERSATION, USER, stop("s"))
    assert EffectCall("stop_browser") in rt.effects.calls
    assert rt.effects.addressed == [(CONVERSATION, USER)]


async def test_a_stop_hands_back_what_its_cancel_cancelled_for_the_users_conversation() -> None:
    rt = Runtime()
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    await accept(rt.ports, CONVERSATION, USER, started("w", "t1", 1))
    rt.effects.addressed.clear()
    accepted = await accept(rt.ports, CONVERSATION, USER, stop("s"))
    assert accepted.cancelled == WorkCancelled(pending_task_ids=["t1"])
    assert EffectCall("cancel_work", ("t1",)) in rt.effects.calls
    assert set(rt.effects.addressed) == {(CONVERSATION, USER)}


async def test_a_run_that_fails_while_its_approval_waits_withdraws_it_for_the_users_conversation() -> (
    None
):
    rt = Runtime()
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    await accept(rt.ports, CONVERSATION, USER, started("w", "t1", 1))
    await accept(rt.ports, CONVERSATION, USER, asked("a", "t1", "ap1"))
    rt.effects.calls.clear()
    rt.effects.addressed.clear()
    await accept(rt.ports, CONVERSATION, USER, finished("f", "t1", WorkOutcome.FAILED))
    assert EffectCall("withdraw_approvals", ("ap1",)) in rt.effects.calls
    assert set(rt.effects.addressed) == {(CONVERSATION, USER)}


async def test_an_entry_that_changes_nothing_shown_publishes_alone_to_its_conversation() -> None:
    rt = Runtime()
    await accept(rt.ports, CONVERSATION, USER, user("u1"))
    rt.frames.published.clear()
    rt.frames.conversations.clear()
    accepted = await accept(rt.ports, CONVERSATION, USER, user("u2"))
    logged = accepted.appended.logged
    assert rt.frames.published == [EntryFrame(seq=logged.seq, at=logged.at, entry=user("u2"))]
    assert rt.frames.conversations == [CONVERSATION]


async def test_an_entry_commits_with_the_write_the_caller_asked_to_go_alongside() -> None:
    rt = Runtime()
    ran: list[str] = []

    async def alongside() -> None:
        ran.append("alongside")

    await accept(rt.ports, CONVERSATION, USER, user("u1"), alongside=alongside)

    assert ran == ["alongside"]
