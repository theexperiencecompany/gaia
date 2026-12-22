"""A quiet day and a quiet week: the plain note, and the days it stays silent."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from tests.brief_schedule_helpers import WEEKLY_ONLY
from tests.briefing_run_world import (
    BRIEF_ID,
    CHART,
    DIGEST_REPORT,
    EVENT,
    NOW,
    PROGRESS,
    USER,
    World,
    completions,
    composed,
    expected_note,
    held,
    idle_day,
    iter_answers,
    own,
    quiet_day,
    read_by,
    shown_before,
    skipped,
    stored_brief,
    tracked,
    weekly_reply,
    with_block,
)
from tests.helpers import captured_wide_event, last_await, present

from app.constants.briefing import (
    IDLE_DORMANT_DAYS,
    WEEKLY_KICKER,
    BriefAction,
    BriefForm,
    BriefingKind,
    BriefingRunOutcome,
)
from app.constants.notifications import (
    NotificationKind,
)
from app.models.brief_composition_models import BriefComposition
from app.models.brief_payload_models import (
    BriefingMood,
)
from app.models.brief_view_models import BriefNoteNotification
from app.models.hil_models import ApprovalLedgerDocument
from app.models.scout_models import (
    ScoutOutcome,
    ScoutSkipReason,
)
from app.services.briefing.calendar_read import CalendarGap
from app.services.briefing.checked_call import CheckedCallExhausted
from app.services.briefing.goals import StatedGoal
from app.services.briefing.message import brief_message
from app.services.briefing.pipeline import run_brief
from app.services.briefing.quiet_note import QuietFacts
from app.services.briefing.wind_down import ladder_state
from app.services.briefing.work import TrackedWork
from shared.py.analytics import UserId
from shared.py.analytics.catalog.briefings import BriefingSent

pytestmark = pytest.mark.usefixtures("fake_redis")


class TestAQuietDay:
    async def test_a_quiet_day_sends_its_note_and_no_edition(self, world: World) -> None:
        """Founder decision: a day with nothing placed and nothing on the calendar sends a plain note."""
        quiet_day(world)
        bags_before = dict(world.bags)

        assert await run_brief(USER, BriefingKind.DAILY) is BriefingRunOutcome.SENT

        world.render.assert_not_awaited()
        world.voice.assert_not_awaited()
        payload = world.stored()
        assert payload.form is BriefForm.QUIET_NOTE
        assert payload.message == expected_note(BriefingKind.DAILY, QuietFacts(calendar=None))
        assert present(world.today()).edition is None
        request = last_await(world.notify).args[0]
        assert request.details == BriefNoteNotification(kind=NotificationKind.BRIEFING_NOTE)
        assert request.content.rich_content is None
        assert [c.channel_type for c in request.channels] == ["inapp", "email"]
        posted = last_await(world.post).kwargs
        assert (posted["message"].text, posted["message"].image_url) == (
            brief_message(payload),
            None,
        )
        world.brief_message.assert_awaited_once_with(
            USER, BRIEF_ID, brief_message(payload), None, ()
        )
        assert world.capture.call_args.args[1].form == "quiet_note"
        assert world.bags == bags_before

    async def test_a_day_the_calendar_or_one_app_went_unread_on_is_never_a_quiet_nothing_new(
        self, world: World
    ) -> None:
        """Founder rule (Dec 14): "nothing new" only when nothing changed and every app was read."""
        quiet_day(world)
        world.calendar = CalendarGap.UNAVAILABLE
        world.scouts = [read_by("Todoist"), read_by("Slack", ScoutOutcome.REPLAYED)]

        await run_brief(USER, BriefingKind.DAILY)

        assert world.stored().form is BriefForm.EDITION

    async def test_a_day_most_apps_went_unread_on_is_never_a_quiet_nothing_new(
        self, world: World
    ) -> None:
        """Replay of Nov 24: nine apps went unread and the brief said "Nothing new in what I could read"."""
        quiet_day(world)
        world.scouts = [
            *(skipped(app) for app in ("Airtable", "Asana", "ClickUp", "HubSpot", "Notion")),
            skipped("Linear", ScoutSkipReason.SIGNED_OUT),
            read_by("Todoist"),
            read_by("GitHub", ScoutOutcome.REPLAYED),
        ]

        await run_brief(USER, BriefingKind.DAILY)

        payload = world.stored()
        assert payload.form is BriefForm.EDITION
        # The voice is held to naming every one; no line is written for it in code.
        assert world.writing is not None
        assert world.writing.values.unread == (
            "Airtable",
            "Asana",
            "ClickUp",
            "HubSpot",
            "Notion",
            "Linear",
        )
        assert "Not read today" not in (payload.message or "")

    async def test_a_day_whose_only_news_is_an_unread_app_still_reaches_the_users_chat(
        self, world: World
    ) -> None:
        """#2283 review: a signed-out app on an empty day stayed in-app, so nobody heard to reconnect."""
        quiet_day(world)
        world.scouts = [
            read_by("Todoist"),
            skipped("Linear", ScoutSkipReason.SIGNED_OUT),
        ]

        async with captured_wide_event() as event:
            await run_brief(USER, BriefingKind.DAILY)

        assert world.stored().form is BriefForm.EDITION
        assert event["briefing"]["pushed"] is True

    async def test_an_app_read_again_is_no_longer_named(self, world: World) -> None:
        """The record an earlier brief left says couldn't read; this brief read it, so it is cleared."""
        quiet_day(world)
        world.scouts = [skipped("Notion")]
        await run_brief(USER, BriefingKind.DAILY)
        world.scouts = [read_by("Notion", ScoutOutcome.REPLAYED)]
        world.replies = [weekly_reply()]

        await run_brief(USER, BriefingKind.WEEKLY)

        assert world.today(BriefingKind.WEEKLY) is not None
        assert world.stored().sources_unavailable == []

    async def test_a_held_result_is_news_so_the_day_is_no_quiet_nothing_new(
        self, world: World
    ) -> None:
        quiet_day(world)
        world.held = [held("33112ee14ee469c3eb52fe90", "Paper digest", DIGEST_REPORT)]
        world.composer.side_effect = None
        world.composer.return_value = BriefComposition(blocks=[])

        assert await run_brief(USER, BriefingKind.DAILY) is BriefingRunOutcome.SENT

        # A held result is news, so the day is no quiet nothing-new, whatever the composer placed.
        assert world.stored().form is BriefForm.EDITION
        assert world.pending.consumed == [["33112ee14ee469c3eb52fe90"]]

    @pytest.mark.parametrize(
        ("blocked", "form"),
        [(["b1"], BriefForm.QUIET_NOTE), (["b1", "b2"], BriefForm.EDITION)],
        ids=["only-repeats", "something-new-beside-repeats"],
    )
    async def test_a_day_holding_only_what_earlier_briefs_showed_is_quiet(
        self, world: World, blocked: list[str], form: BriefForm
    ) -> None:
        """Replay: the same three undated todos were drawn as a fresh edition day after day."""
        quiet_day(world)
        titles = {"b1": "Approve the Acme MSA", "b2": "Daniel's question"}
        world.track(TrackedWork(blocked=[tracked(t, titles[t]) for t in blocked]))
        shown_before(world, "b1", times=2)

        await run_brief(USER, BriefingKind.DAILY)

        assert world.stored().form is form

    async def test_a_failure_an_earlier_brief_showed_goes_back_until_the_composer_places_it(
        self, world: World
    ) -> None:
        """Replay of Dec 8: briefs said "Nothing new" while a failure still needed the founder."""
        quiet_day(world)
        world.track(TrackedWork(failed=[tracked("f1", "Vercel build failures")]))
        shown_before(world, "f1", times=2)
        left_out, placed = composed({}), composed({"To retry": ["Vercel build failures"]})
        world.composer.side_effect = iter_answers(left_out, placed)

        await run_brief(USER, BriefingKind.DAILY)

        payload = world.stored()
        assert payload.form is BriefForm.EDITION
        assert [i.text for s in payload.sections for i in s.items] == ["Vercel build failures"]

    async def test_a_deadline_today_the_composer_never_places_sends_no_brief(
        self, world: World
    ) -> None:
        """Founder rule (Dec 16): code once placed it in a brief of its own; now nothing goes out."""
        quiet_day(world)
        world.todos.add(own("d1", "File the quarterly return", due_date=NOW))
        shown_before(world, "d1", times=2)
        world.composer.side_effect = composed({})

        with pytest.raises(CheckedCallExhausted):
            await run_brief(USER, BriefingKind.DAILY)

        world.nothing_sent()

    async def test_an_approval_no_brief_has_shown_must_be_placed_by_the_composer(
        self, world: World
    ) -> None:
        """Replay of Dhruv's Nov 9: "Nothing new needs you today" while an unseen approval waited."""
        quiet_day(world)
        world.track(TrackedWork(blocked=[tracked("b1", "Approve the Acme MSA")]))
        shown_before(world, "b1", times=2)
        world.approvals.rows = [
            ApprovalLedgerDocument(
                approval_id="ap_1",
                conversation_id="conv-1",
                user_id=USER,
                fingerprint="fp-1",
                tool_name="GMAIL_SEND_EMAIL",
                summary="Send the invoice to Acme",
            )
        ]
        world.composer.side_effect = iter_answers(
            composed({"Still waiting": ["Approve the Acme MSA"]}),
            composed({"To approve": ["Send the invoice to Acme"]}),
        )

        await run_brief(USER, BriefingKind.DAILY)

        payload = world.stored()
        assert payload.form is BriefForm.EDITION
        assert world.composer.await_count == 2
        assert [(i.text, i.action) for s in payload.sections for i in s.items] == [
            ("Send the invoice to Acme", BriefAction.APPROVE)
        ]

    async def test_a_day_of_repeats_whose_chart_shows_what_moved_is_an_edition(
        self, world: World
    ) -> None:
        quiet_day(world)
        world.track(TrackedWork(blocked=[tracked("b1", "Approve the Acme MSA")]))
        shown_before(world, "b1", times=2)
        # Done inside the chart's week but before yesterday's brief: no item, only a figure.
        world.todos.add(
            *completions([tracked("c1", "Investor update", completed_at=NOW - timedelta(days=3))])
        )
        world.composer.side_effect = with_block(
            composed({"Waiting": ["Approve the Acme MSA"]}), CHART
        )

        await run_brief(USER, BriefingKind.DAILY)

        assert world.stored().form is BriefForm.EDITION

    async def test_a_day_with_an_event_is_an_edition_not_a_note(self, world: World) -> None:
        quiet_day(world)
        world.calendar = [EVENT]

        await run_brief(USER, BriefingKind.DAILY)

        payload = world.stored()
        assert payload.form is BriefForm.EDITION
        assert [e.title for e in payload.calendar] == ["Sequoia"]
        world.render.assert_awaited_once()

    @pytest.mark.parametrize(
        "before",
        [
            [BriefForm.QUIET_NOTE],
            [BriefForm.QUIET_NOTE, BriefForm.QUIET_NOTE, BriefForm.EDITION],
        ],
        ids=["the day after a quiet note", "a quiet streak"],
    )
    async def test_a_quiet_day_after_a_quiet_note_sends_nothing(
        self, world: World, before: list[BriefForm]
    ) -> None:
        """Founder: one quiet note says it is quiet; the days after it stay silent until something real."""
        quiet_day(world)
        days = [date(2026, 10, 13), date(2026, 10, 12), date(2026, 10, 11)]
        world.briefs_read([stored_brief(day, form) for day, form in zip(days, before)])

        assert await run_brief(USER, BriefingKind.DAILY) is BriefingRunOutcome.SILENT

        # Nothing is stored, so a silent day can never count toward the winback streak.
        world.nothing_sent()
        assert world.states.calls_to("record_goal_question") == []

    async def test_a_quiet_weekly_before_it_does_not_silence_the_daily(self, world: World) -> None:
        quiet_day(world)
        world.briefs_read(
            [
                stored_brief(date(2026, 10, 13), BriefForm.QUIET_NOTE, BriefingKind.WEEKLY),
                stored_brief(date(2026, 10, 13), BriefForm.EDITION),
            ]
        )

        assert await run_brief(USER, BriefingKind.DAILY) is BriefingRunOutcome.SENT
        assert world.stored().form is BriefForm.QUIET_NOTE


class TestAQuietWeek:
    async def test_an_empty_week_sends_the_quiet_note_and_never_an_edition(
        self, world: World
    ) -> None:
        world.calendar = []
        world.todos.rows.clear()

        assert await run_brief(USER, BriefingKind.WEEKLY) is BriefingRunOutcome.SENT

        world.composer.assert_not_awaited()
        world.voice.assert_not_awaited()
        world.render.assert_not_awaited()
        payload = world.stored()
        assert world.today(BriefingKind.WEEKLY) is not None
        assert (payload.form, payload.kicker) == (BriefForm.QUIET_NOTE, WEEKLY_KICKER)
        assert payload.message == expected_note(BriefingKind.WEEKLY, QuietFacts(calendar=None))

    async def test_a_weekly_only_readers_last_empty_digest_says_goodbye_before_winding_down(
        self, world: World
    ) -> None:
        """Regression: a weekly-only loop stopped silently after its third empty digest."""
        world.state.schedule = WEEKLY_ONLY
        world.calendar = []
        world.todos.rows.clear()
        idle_day(world, IDLE_DORMANT_DAYS)
        world.replies = [weekly_reply()]

        assert await run_brief(USER, BriefingKind.WEEKLY) is BriefingRunOutcome.SENT

        assert world.stored().form is BriefForm.EDITION
        assert "This is the goodbye brief." in world.voice.call_args.args[1]
        assert world.delivered_to(BriefingKind.WEEKLY)
        assert ladder_state(world.state).wound_down_since == NOW

    async def test_a_week_whose_goal_work_sat_stuck_is_recapped_never_quiet(
        self, world: World
    ) -> None:
        """Replay: a quiet week dropped the stalled growth goal the old weekly recapped."""
        world.calendar = []
        world.todos.rows.clear()
        goal = StatedGoal("Launch Atlas", terms=("Atlas",))
        world.goals = [goal]
        world.todos.add(
            own("a2", "Atlas pricing", activity_at=NOW - timedelta(days=9)),
            own("a3", "Atlas press list", activity_at=NOW - timedelta(days=2)),
        )
        world.composer.side_effect = lambda schema, _prompt, **_k: schema.model_validate(
            {"blocks": [PROGRESS]}
        )
        world.replies = [weekly_reply()]

        await run_brief(USER, BriefingKind.WEEKLY)

        assert world.stored().form is BriefForm.EDITION
        assert world.pool is not None
        [atlas] = world.pool.goals
        assert (atlas.statement, atlas.open, atlas.stalled) == (
            "Launch Atlas",
            2,
            ["Atlas pricing"],
        )

    async def test_a_quiet_week_note_goes_on_from_the_last_edition_and_is_counted(
        self, world: World
    ) -> None:
        world.calendar = CalendarGap.NOT_CONNECTED
        world.todos.rows.clear()
        # A todo past due is due news, so a quiet week holds only their undated backlog.
        world.todos.add(own("u9", "Sort the garage"))
        edition = stored_brief(date(2026, 10, 5), BriefForm.EDITION, BriefingKind.WEEKLY)
        world.briefs_read(
            [stored_brief(date(2026, 10, 7), BriefForm.QUIET_NOTE, BriefingKind.WEEKLY), edition]
        )

        await run_brief(USER, BriefingKind.WEEKLY)

        payload = world.stored()
        assert payload.message == expected_note(
            BriefingKind.WEEKLY,
            QuietFacts(
                calendar=CalendarGap.NOT_CONNECTED,
                overdue=0,
                still_quiet=True,
                last_edition=edition,
            ),
        )
        assert (payload.lede, payload.caption, payload.template_family) == ("", "", None)
        channels = world.delivered_to(BriefingKind.WEEKLY)
        assert channels
        assert world.capture.call_args.args == (
            UserId(USER),
            BriefingSent(
                kind=BriefingKind.WEEKLY.value,
                form="quiet_note",
                family=None,
                mood=BriefingMood.IDLE,
                item_count=0,
                channel_count=len(channels),
                signal_count=0,
                stamp_collected=False,
                block_kinds=[],
                chart_count=0,
                pool_item_count=1,
                series_count=0,
                source_count=0,
            ),
        )
