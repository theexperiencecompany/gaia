"""Each source of the daily brief turned into candidates, against the documents its store holds.

Faked seams: the repository reads each reading producer makes.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from tests.connector_factories import make_connector_doc, make_connector_spec, stored_connectors
from tests.factories import make_todo, make_user_id, run_outcome, stable_object_id
from tests.helpers import last_await, present

from app.config.settings import settings
from app.constants.briefing import (
    BRIEFING_RHYTHM_WORKFLOW_KEYS,
    DUE_TODO_CANDIDATES_LIMIT,
    UNDATED_TODO_CANDIDATES_LIMIT,
    BriefAction,
    BriefItemSource,
    BriefOutcome,
)
from app.constants.connectors import RUN_CONNECTOR_TOOL
from app.constants.todos import (
    BLOCKING_LABEL,
    FAILED_LABEL,
    GAIA_TRACKED_LABEL,
    NEEDS_REPLY_LABEL,
    WAITING_FOR_APPROVAL_LABEL,
    WAITING_FOR_REPLY_LABEL,
    TodoCompleter,
    WaitingOn,
)
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.reminders import reminder_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.db.repositories.workflows import workflow_repository
from app.models.brief_candidate_models import CandidateOrigin, HeldResult, OutsideRef
from app.models.brief_item_models import ItemState
from app.models.brief_models import PendingBriefItemDocument
from app.models.brief_payload_models import BriefingEvent
from app.models.calendar_models import CalendarResponse
from app.models.hil_models import ApprovalLedgerDocument
from app.models.reminder_models import ReminderDocument, StaticReminderPayload
from app.models.scheduler_models import DeactivationReason
from app.models.scout_models import (
    LearnQuestion,
    RememberedSignal,
    Signal,
    SignalImportance,
    SignalMemoryDocument,
)
from app.models.todo_models import ExternalRef, ExternalRefSource
from app.models.workflow_execution_models import WorkflowExecutionDocument, WorkflowExecutionStatus
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument
from app.services.briefing.candidates.app_names import integration_name
from app.services.briefing.candidates.app_signals import app_signal_candidates
from app.services.briefing.candidates.approvals import approval_candidates
from app.services.briefing.candidates.calendar import calendar_candidates
from app.services.briefing.candidates.failed_runs import failed_run_candidates
from app.services.briefing.candidates.held import held_candidates
from app.services.briefing.candidates.reminders import reminder_candidates
from app.services.briefing.candidates.tracked import (
    gaia_work_candidates,
    own_todo_candidates,
    user_done_candidates,
    waiting_candidates,
)
from app.services.briefing.clock import UserClock
from app.services.briefing.fact_pool.render import stands_part
from app.services.briefing.work import TrackedWork
from app.services.hil.tool_key import (
    ConnectorCommand,
    MCPToolIdentity,
    connector_command_key,
    mcp_tool_key,
)
from app.services.todos.inbox_desk import INBOX_DESK_REF
from app.utils.artifact_utils import FILE_LINKS

USER_ID = make_user_id()
NOW = datetime(2026, 11, 10, 2, 30, tzinfo=UTC)
#: When the last stored brief ran, before which every passed-over row was first read.
CLOCK = UserClock(tz=ZoneInfo("UTC"), now_local=NOW)
DESK_ID = "dd9b8562f3ff0dd3eec8147c"


class TestTrackedTodos:
    def test_a_todos_due_date_travels_with_its_candidate_and_its_description_never_does(
        self,
    ) -> None:
        """Replay of Dhruv's set: GAIA's own instructions on a todo were voiced to the user."""
        due = NOW + timedelta(days=2)
        rule = "Do not make a payment without explicit approval."
        work = TrackedWork(
            blocked=[make_todo("a9e05a2bdc20e58abff2bee7", description=rule, due_date=due)],
            running=[make_todo("Draft the memo", description=rule)],
        )

        [waiting] = waiting_candidates(work)
        [running] = gaia_work_candidates(work)

        assert (waiting.detail, waiting.due_at) == (None, due)
        assert (running.detail, running.due_at) == (None, None)

    def test_a_mail_threads_item_carries_its_emails_gist_and_a_question_wins(self) -> None:
        """Founder review (Dec 16): "Grafana needs a review" said nothing of what the email reported."""
        canvas = (
            "## Key Details\nGrafana alert: Public API availability\n  below 99% from 02:10 to 02:40.\n"
            "## Current State\ndraft r-1"
        )
        thread = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1")
        mail = make_todo("Grafana needs a review", id="mail")
        mail = mail.model_copy(update={"external_ref": thread, "canvas_content": canvas})
        other = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-2")
        asked = make_todo("Asked", id="asked").model_copy(
            update={"external_ref": other, "canvas_content": canvas}
        )
        own = make_todo("Plain todo", id="own")
        own = own.model_copy(update={"canvas_content": canvas})
        work = TrackedWork(blocked=[mail, asked, own], questions={asked.id or "": "Which day?"})

        details = [c.detail for c in waiting_candidates(work)]

        assert details == [
            "Grafana alert: Public API availability below 99% from 02:10 to 02:40.",
            "Which day?",
            None,
        ]

    def test_what_waits_on_the_user_comes_first_then_what_failed(self) -> None:
        work = TrackedWork(
            blocked=[
                make_todo(
                    "Approve the Priya reply",
                    WAITING_FOR_APPROVAL_LABEL,
                    id="7dc96f776c8423e57a278548",
                )
            ],
            failed=[
                make_todo("Book the Lisbon flights", FAILED_LABEL, id="3f524cdc07a11d7c6220bdb0")
            ],
        )

        found = waiting_candidates(work)

        assert [(c.title, c.state, c.todo_id, c.app, c.action) for c in found] == [
            (
                "Approve the Priya reply",
                "you",
                "7dc96f776c8423e57a278548",
                "GAIA",
                BriefAction.APPROVE,
            ),
            (
                "Book the Lisbon flights",
                "failed",
                "3f524cdc07a11d7c6220bdb0",
                "GAIA",
                BriefAction.RETRY,
            ),
        ]
        assert all(c.outcome is None for c in found)

    @pytest.mark.parametrize(
        ("label", "action"),
        [
            (WAITING_FOR_APPROVAL_LABEL, BriefAction.APPROVE),
            (NEEDS_REPLY_LABEL, BriefAction.REPLY),
            (BLOCKING_LABEL, BriefAction.REVIEW),
        ],
    )
    def test_a_waiting_todo_asks_what_its_label_says(self, label: str, action: BriefAction) -> None:
        """Live brief: an approval read as "review", so "To approve" over it was refused."""
        [found] = waiting_candidates(
            TrackedWork(blocked=[make_todo("6fc40aa047f7746158dcb6da", label)])
        )

        assert found.action is action

    def test_an_inbox_desk_thread_is_a_gmail_item_and_one_subject_counts_its_todos(self) -> None:
        thread = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="18c2f")
        work = TrackedWork(
            blocked=[
                make_todo(
                    "Reply to Dan about the lease",
                    NEEDS_REPLY_LABEL,
                    external_ref=thread,
                    id="628b49d96dcde97a430dd4f5",
                ),
                make_todo("Reply to Dan again", NEEDS_REPLY_LABEL, external_ref=thread),
            ]
        )

        [found] = waiting_candidates(work)

        assert (found.app, found.source, found.count, found.todo_id) == (
            "Gmail",
            "gmail",
            2,
            "628b49d96dcde97a430dd4f5",
        )

    def test_only_a_gmail_todo_carries_a_ref_to_its_thread(self) -> None:
        thread = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="18c2f")
        desk = ExternalRef(source=ExternalRefSource.INBOX_DESK, id="int-9")
        work = TrackedWork(
            blocked=[
                make_todo("Reply to Dan", external_ref=thread, id="628b49d96dcde97a430dd4f5"),
                make_todo("Triage the mailbox", external_ref=desk, id="c44474038d459e40e4714afe"),
                make_todo("Plain todo", id="cece8a9cecfb6c7e7ee4f334"),
            ]
        )

        found = waiting_candidates(work)

        assert [(c.todo_id, c.ref) for c in found] == [
            ("628b49d96dcde97a430dd4f5", OutsideRef(integration_id="gmail", external_id="18c2f")),
            ("c44474038d459e40e4714afe", None),
            ("cece8a9cecfb6c7e7ee4f334", None),
        ]

    def test_gaias_finished_work_then_its_running_work(self) -> None:
        work = TrackedWork(
            completed=[
                make_todo(
                    "ce8d04864f35ae9d92f65443", completed=True, completed_by=TodoCompleter.GAIA
                ),
                make_todo(
                    "Wait for Sam's yes",
                    completed=True,
                    completed_by=TodoCompleter.TRIGGER,
                ),
            ],
            running=[make_todo("Vet the Q4 leads")],
        )

        found = gaia_work_candidates(work)

        assert [(c.title, c.state, c.outcome, c.finished_by) for c in found] == [
            ("ce8d04864f35ae9d92f65443", "lookback", BriefOutcome.FINISHED, TodoCompleter.GAIA),
            ("Wait for Sam's yes", "lookback", BriefOutcome.FINISHED, TodoCompleter.TRIGGER),
            ("Vet the Q4 leads", "gaia", BriefOutcome.STARTED, None),
        ]
        assert all(c.action is None for c in found)

    @pytest.mark.parametrize(
        ("fields", "stands", "outcome"),
        [
            (
                {"labels": [GAIA_TRACKED_LABEL, WAITING_FOR_REPLY_LABEL]},
                "waiting on someone else's reply, not the user's",
                BriefOutcome.STARTED,
            ),
            (
                {"pause_reason": DeactivationReason.INTEGRATION_EXPIRED},
                "paused: its app's connection expired",
                None,
            ),
            (
                {"waiting_on": WaitingOn.UNPLANNED, "scheduled_at": NOW + timedelta(days=2)},
                "captured, not started: GAIA plans it Thu Nov 12",
                None,
            ),
            (
                {"waiting_on": WaitingOn.UNPLANNED},
                "captured, not started: GAIA plans it",
                None,
            ),
            (
                {"waiting_on": WaitingOn.TIME, "scheduled_at": NOW},
                "GAIA looks at it again today",
                BriefOutcome.STARTED,
            ),
            (
                {"waiting_on": WaitingOn.TIME},
                "GAIA looks at it again",
                BriefOutcome.STARTED,
            ),
            (
                {"waiting_on": WaitingOn.EVENT},
                "waiting on an event it watches",
                BriefOutcome.STARTED,
            ),
            (
                {"waiting_on": WaitingOn.SUB_TODOS},
                "its sub-todos are doing the work",
                BriefOutcome.STARTED,
            ),
        ],
    )
    def test_open_work_gaia_is_not_running_says_where_it_stands(
        self, fields: dict[str, Any], stands: str, outcome: BriefOutcome | None
    ) -> None:
        """Audit: work waiting on a reply, paused or never planned read as "in progress | started"."""
        doc = make_todo("6510093bcebde4a26cddd81a", GAIA_TRACKED_LABEL, **fields)

        [found] = gaia_work_candidates(TrackedWork(running=[doc]))

        assert (stands_part(1, found, CLOCK), found.outcome) == (f"stands: {stands}", outcome)

    @pytest.mark.parametrize(
        "fields",
        [
            {"waiting_on": WaitingOn.EVENT},
            {"waiting_on": WaitingOn.TIME, "pause_reason": DeactivationReason.INTEGRATION_EXPIRED},
        ],
        ids=["untimed-wait", "paused"],
    )
    def test_work_not_waiting_on_a_time_names_no_day_gaia_is_back(
        self, fields: dict[str, Any]
    ) -> None:
        doc = make_todo(
            "6510093bcebde4a26cddd81a",
            GAIA_TRACKED_LABEL,
            scheduled_at=NOW + timedelta(days=2),
            **fields,
        )

        [found] = gaia_work_candidates(TrackedWork(running=[doc]))

        assert found.back_at is None

    def test_work_waiting_on_a_time_is_back_the_day_it_is_scheduled(self) -> None:
        back = NOW + timedelta(days=2)
        doc = make_todo(
            "6510093bcebde4a26cddd81a",
            GAIA_TRACKED_LABEL,
            waiting_on=WaitingOn.TIME,
            scheduled_at=back,
        )

        [found] = gaia_work_candidates(TrackedWork(running=[doc]))

        assert found.back_at == back

    def test_what_waits_on_the_user_never_says_where_gaias_work_stands(self) -> None:
        asked = make_todo(
            "7594abd6742c19933e2b9a03",
            WAITING_FOR_REPLY_LABEL,
            waiting_on=WaitingOn.TIME,
            scheduled_at=NOW + timedelta(days=2),
        )

        [found] = waiting_candidates(TrackedWork(blocked=[asked]))

        assert (found.standing, found.back_at) == (None, None)

    def test_a_question_gaia_asked_waits_on_the_user_as_a_reply(self) -> None:
        asked = make_todo("7594abd6742c19933e2b9a03", description="Book only after the user picks.")

        [found] = waiting_candidates(
            TrackedWork(blocked=[asked], questions={asked.id: "Lisbon or Porto?"})
        )

        assert (found.state, found.action, found.detail) == (
            "you",
            BriefAction.REPLY,
            "Lisbon or Porto?",
        )

    def test_what_the_user_finished_is_an_update_one_per_subject(self) -> None:
        done = [
            make_todo("Send the deck to Priya", completed=True, id="bb82030dbc2bcaba32a90bf2"),
            make_todo("send the deck to priya", completed=True, id="6ca202c88e549dff68c09bfa"),
            make_todo("File the VAT return", completed=True, id="011e39efe22590f4a339ad19"),
        ]

        found = user_done_candidates(done)

        # Audit: the user's own finished todos read as GAIA's; they are the user's.
        assert {c.finished_by for c in found} == {TodoCompleter.USER}

        assert [(c.title, c.state, c.todo_id, c.count) for c in found] == [
            ("Send the deck to Priya", "lookback", "bb82030dbc2bcaba32a90bf2", 2),
            ("File the VAT return", "lookback", "011e39efe22590f4a339ad19", 1),
        ]
        assert {c.outcome for c in found} == {BriefOutcome.FINISHED}


class TestOwnTodos:
    def test_the_users_own_todos_due_by_the_cutoff_are_theirs_to_attend_to_most_overdue_first(
        self,
    ) -> None:
        overdue = NOW - timedelta(days=3)
        open_own = [
            make_todo("Renew the passport", due_date=NOW, id="9250b9912ee91d6b46e23299"),
            make_todo(
                "File the VAT return",
                description="Q3",
                due_date=overdue,
                id="2352da7280f1decc3acf1ba8",
            ),
            make_todo(
                "Book the dentist", due_date=NOW + timedelta(days=2), id="089001a35679a33ef3db0ca3"
            ),
        ]

        found = own_todo_candidates(open_own, NOW + timedelta(hours=20), TrackedWork())

        assert [(c.title, c.detail, c.due_at, c.todo_id, c.origin) for c in found] == [
            (
                "File the VAT return",
                None,
                overdue,
                "2352da7280f1decc3acf1ba8",
                CandidateOrigin.OWN_TODO,
            ),
            ("Renew the passport", None, NOW, "9250b9912ee91d6b46e23299", CandidateOrigin.OWN_TODO),
        ]
        assert {(c.state, c.action, c.app) for c in found} == {("you", BriefAction.ATTEND, "GAIA")}

    def test_a_todo_due_exactly_at_the_cutoff_is_not_the_briefs(self) -> None:
        open_own = [make_todo("File the VAT return", due_date=NOW, id="2352da7280f1decc3acf1ba8")]

        assert own_todo_candidates(open_own, NOW, TrackedWork()) == []

    def test_only_the_most_overdue_are_offered_and_ties_keep_creation_order(self) -> None:
        open_own = [
            make_todo(f"Errand {n}", due_date=NOW - timedelta(days=n % 3), id=f"o{n:02d}")
            for n in reversed(range(DUE_TODO_CANDIDATES_LIMIT + 5))
        ]

        found = own_todo_candidates(open_own, NOW + timedelta(hours=1), TrackedWork())

        ordered = sorted(open_own, key=lambda d: (d.due_date, d.id))[:DUE_TODO_CANDIDATES_LIMIT]
        assert [c.todo_id for c in found] == [d.id for d in ordered]

    def test_the_oldest_undated_todos_follow_the_due_ones_as_backlog(self) -> None:
        open_own = [
            make_todo(f"Someday {n}", created_at=NOW - timedelta(days=n), id=f"n{n}")
            for n in range(UNDATED_TODO_CANDIDATES_LIMIT + 2)
        ] + [make_todo("File the VAT return", due_date=NOW, id="2352da7280f1decc3acf1ba8")]

        found = own_todo_candidates(open_own, NOW + timedelta(hours=1), TrackedWork())

        oldest = [
            stable_object_id(f"n{n}") for n in reversed(range(2, UNDATED_TODO_CANDIDATES_LIMIT + 2))
        ]
        assert [(c.todo_id, c.backlog) for c in found] == [
            ("2352da7280f1decc3acf1ba8", False),
            *((todo_id, True) for todo_id in oldest),
        ]
        assert {(c.state, c.action) for c in found} == {("you", BriefAction.ATTEND)}

    def test_a_todo_already_tracked_by_id_or_subject_is_left_to_its_tracked_candidate(
        self,
    ) -> None:
        open_own = [
            make_todo("Approve the Priya reply", due_date=NOW, id="7dc96f776c8423e57a278548"),
            make_todo("draft the MEMO", due_date=NOW, id="553f26abeeebe4be18603f3c"),
            make_todo("Call the bank", due_date=NOW, id="bb82030dbc2bcaba32a90bf2"),
            make_todo("Draft the memo", id="9d109e0c6a5ccedf2cd060f1"),
            make_todo("Sort the garage", id="676b8bb84ce7267dd520deca"),
        ]
        work = TrackedWork(
            blocked=[
                make_todo(
                    "Approve the Priya reply",
                    WAITING_FOR_APPROVAL_LABEL,
                    id="7dc96f776c8423e57a278548",
                )
            ],
            running=[make_todo("Draft the memo")],
        )

        found = own_todo_candidates(open_own, NOW + timedelta(hours=1), work)

        assert [c.todo_id for c in found] == [
            "bb82030dbc2bcaba32a90bf2",
            "676b8bb84ce7267dd520deca",
        ]

    def test_an_undated_todo_on_a_due_ones_subject_is_counted_into_it(self) -> None:
        open_own = [
            make_todo("call the BANK", id="676b8bb84ce7267dd520deca"),
            make_todo("Call the bank", due_date=NOW, id="2352da7280f1decc3acf1ba8"),
        ]

        found = own_todo_candidates(open_own, NOW + timedelta(hours=1), TrackedWork())

        assert [(c.todo_id, c.count, c.backlog) for c in found] == [
            ("2352da7280f1decc3acf1ba8", 2, False)
        ]


def _held(
    item_id: str, source: BriefItemSource, source_id: str, title: str, text: str
) -> PendingBriefItemDocument:
    return PendingBriefItemDocument(
        id=item_id,
        user_id=USER_ID,
        source=source,
        workflow_id=source_id if source is BriefItemSource.WORKFLOW else None,
        todo_id=source_id if source is BriefItemSource.TODO else None,
        ask_wait_id=source_id if source is BriefItemSource.ASK else None,
        source_title=title,
        conversation_id=f"conv-{item_id}",
        text=text,
    )


class TestHeldResults:
    async def test_the_desks_findings_are_gmail_updates_and_the_rest_gaias_work(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        desk = make_todo("Inbox desk", id=DESK_ID)
        find_desk = AsyncMock(return_value=desk)
        monkeypatch.setattr(todo_repository, "find_latest_by_external_ref", find_desk)
        held = [
            _held(
                "33112ee14ee469c3eb52fe90",
                BriefItemSource.TODO,
                DESK_ID,
                "Inbox desk",
                "Stripe payout of $2,400 landed",
            ),
            _held(
                "f998fe06afa0cfbe73e0449d",
                BriefItemSource.WORKFLOW,
                "wf-1",
                "Research digest",
                "3 new papers on retrieval\nThe longest is 40 pages.",
            ),
        ]

        found = await held_candidates(USER_ID, held)

        assert [(c.app, c.title, c.origin, c.outcome) for c in found] == [
            (
                "Gmail",
                "Stripe payout of $2,400 landed",
                HeldResult(id="33112ee14ee469c3eb52fe90"),
                None,
            ),
            (
                "GAIA",
                "Research digest: 3 new papers on retrieval",
                HeldResult(id="f998fe06afa0cfbe73e0449d"),
                BriefOutcome.FINISHED,
            ),
        ]
        assert found[1].detail is None
        assert last_await(find_desk).args == (USER_ID, INBOX_DESK_REF)

    async def test_a_held_question_links_the_run_that_asked_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            todo_repository, "find_latest_by_external_ref", AsyncMock(return_value=None)
        )
        held = [
            _held(
                stable_object_id("h1"),
                BriefItemSource.ASK,
                stable_object_id("wait"),
                "Book the venue",
                "Which city?",
            ),
            _held(stable_object_id("h2"), BriefItemSource.TODO, "t-2", "Book the venue", "Done"),
        ]

        asked, reported = await held_candidates(USER_ID, held)

        assert asked.url == FILE_LINKS.conversation_page(f"conv-{stable_object_id('h1')}")
        assert reported.url is None

    async def test_a_todo_runs_held_report_is_not_called_finished(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            todo_repository, "find_latest_by_external_ref", AsyncMock(return_value=None)
        )
        held = [
            _held(
                "33112ee14ee469c3eb52fe90",
                BriefItemSource.TODO,
                "t-1",
                "Book the venue",
                "Could not reach the venue",
            )
        ]

        (found,) = await held_candidates(USER_ID, held)

        assert (found.title, found.outcome) == ("Book the venue: Could not reach the venue", None)

    async def test_only_a_todo_result_of_the_desk_itself_is_a_gmail_finding(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            todo_repository,
            "find_latest_by_external_ref",
            AsyncMock(return_value=make_todo("Inbox desk", id=DESK_ID)),
        )
        held = [
            _held(
                "33112ee14ee469c3eb52fe90",
                BriefItemSource.TODO,
                "other-todo",
                "Weekly review",
                "Wrote the summary",
            ),
            _held(
                "f998fe06afa0cfbe73e0449d",
                BriefItemSource.WORKFLOW,
                DESK_ID,
                "Research digest",
                "Three new papers",
            ),
        ]

        found = await held_candidates(USER_ID, held)

        assert [(c.app, c.title) for c in found] == [
            ("GAIA", "Weekly review: Wrote the summary"),
            ("GAIA", "Research digest: Three new papers"),
        ]

    async def test_a_result_is_carried_by_its_first_non_blank_line_or_its_title(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            todo_repository,
            "find_latest_by_external_ref",
            AsyncMock(return_value=make_todo("Inbox desk", id=DESK_ID)),
        )
        held = [
            _held(
                "33112ee14ee469c3eb52fe90",
                BriefItemSource.WORKFLOW,
                "wf-1",
                "Research digest",
                "\n  \n  Papers  \nmore",
            ),
            _held("f998fe06afa0cfbe73e0449d", BriefItemSource.WORKFLOW, "wf-2", "Backup", "  \n "),
            _held("97fb5f8538b89f6c1accfd19", BriefItemSource.TODO, DESK_ID, "Inbox desk", "   "),
        ]

        found = await held_candidates(USER_ID, held)

        assert [c.title for c in found] == ["Research digest: Papers", "Backup", "Inbox desk"]

    async def test_with_nothing_held_nothing_is_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        find_desk = AsyncMock()
        monkeypatch.setattr(todo_repository, "find_latest_by_external_ref", find_desk)

        assert await held_candidates(USER_ID, []) == []
        find_desk.assert_not_awaited()


class TestAppSignals:
    def test_a_signal_carries_its_app_people_link_and_what_briefs_remember(self) -> None:
        signal = Signal(
            integration_id="linear",
            app="Linear",
            external_id="ENG-42",
            kind="issue assigned to you",
            title="Fix the login redirect",
            why="due tomorrow",
            importance=SignalImportance.HIGH,
            due_at=NOW + timedelta(days=1),
            people=["Priya"],
            url="https://linear.app/acme/issue/ENG-42",
            state="In Progress",
        )
        memory = SignalMemoryDocument(
            user_id=USER_ID,
            integration_id="linear",
            external_id="ENG-42",
            first_seen=NOW - timedelta(days=2),
            times_shown=1,
            last_shown=NOW - timedelta(days=1),
            last_state="Todo",
        )

        [found] = app_signal_candidates(
            [RememberedSignal(signal=signal, memory=memory, previous_state="Todo")], CLOCK, ()
        )

        assert (found.app, found.source, found.importance) == (
            "Linear",
            "linear",
            SignalImportance.HIGH,
        )
        assert (found.url, found.people, found.signal) == (signal.url, ["Priya"], signal)
        assert found.ref == OutsideRef(integration_id="linear", external_id="ENG-42")
        assert found.due_at == signal.due_at
        assert (found.action, found.outcome) == (None, None)
        assert (found.moved, found.is_repeat) == (True, False)
        assert found.detail == (
            "issue assigned to you | Linear shows it as In Progress | why: due tomorrow | first seen "
            "2 days ago, mentioned 1 time(s), last yesterday, moved from Todo to In Progress"
        )

    def test_a_signal_shown_before_in_the_same_state_has_not_moved_and_is_a_repeat(self) -> None:
        signal = Signal(
            integration_id="linear",
            app="Linear",
            external_id="ENG-42",
            kind="issue assigned to you",
            title="Fix the login redirect",
            state="Todo",
        )
        memory = SignalMemoryDocument(
            user_id=USER_ID,
            integration_id="linear",
            external_id="ENG-42",
            first_seen=NOW - timedelta(days=2),
            times_shown=1,
            last_shown=NOW - timedelta(days=1),
            last_state="Todo",
        )

        [found] = app_signal_candidates([RememberedSignal(signal=signal, memory=memory)], CLOCK, ())

        assert (found.moved, found.is_repeat) == (False, True)


@pytest.mark.regression
def test_a_row_from_an_apps_first_read_is_never_news() -> None:
    signal = Signal(
        integration_id="slack", app="Slack", external_id="C1-9", kind="alert", title="prod stuck"
    )

    [found] = app_signal_candidates([RememberedSignal(signal=signal, baseline=True)], CLOCK, ())

    assert found.is_news is False
    assert "already open when GAIA first read Slack" in present(found.detail)


def _slack(external_id: str, *, created: datetime, thread: str | None = "C-ops") -> Signal:
    return Signal(
        integration_id="slack",
        app="Slack",
        external_id=external_id,
        kind="alert",
        title=f"prod stuck {external_id}",
        created_at=created,
        thread=thread,
    )


@pytest.mark.regression
def test_only_the_newest_row_of_a_thread_is_offered() -> None:
    older = _slack("p1", created=NOW - timedelta(hours=5))
    newer = _slack("p2", created=NOW - timedelta(hours=1))
    elsewhere = _slack("p3", created=NOW - timedelta(hours=9), thread="C-dev")

    found = app_signal_candidates(
        [RememberedSignal(signal=s) for s in (older, newer, elsewhere)], CLOCK, ()
    )

    assert sorted(c.signal.external_id for c in found if c.signal is not None) == ["p2", "p3"]


def _touched_at(
    updated: datetime | None, *, first_seen: datetime | None = None, moved: bool = False
) -> RememberedSignal:
    """Return an undated Slack row its app last touched at updated, GAIA first read at first_seen."""
    signal = _slack("p1", created=NOW - timedelta(days=30), thread=None).model_copy(
        update={"updated_at": updated}
    )
    memory = (
        SignalMemoryDocument(
            user_id=USER_ID, integration_id="slack", external_id="p1", first_seen=first_seen
        )
        if first_seen is not None
        else None
    )
    return RememberedSignal(signal=signal, memory=memory, previous_state="Open" if moved else None)


@pytest.mark.parametrize(
    ("row", "news"),
    [
        (_touched_at(NOW - timedelta(days=6, hours=23)), True),
        (_touched_at(NOW - timedelta(days=7)), True),
        (_touched_at(NOW - timedelta(days=90)), True),
        (_touched_at(NOW - timedelta(days=40), moved=True), True),
        (_touched_at(NOW - timedelta(days=2), first_seen=NOW - timedelta(days=2)), True),
    ],
    ids=[
        "touched_inside_the_week",
        "touched_a_week_ago",
        "touched_three_months_ago",
        "moved",
        "read_before_unshown",
    ],
)
def test_an_unshown_row_is_never_dropped_for_its_age(row: RememberedSignal, news: bool) -> None:
    """Founder rule (Dec 19): no recency cutoff; what deserves attention shows whatever its age."""
    [found] = app_signal_candidates([row], CLOCK, ())

    assert found.is_news is news


def test_a_row_outside_any_thread_never_hides_the_newest_of_a_thread_after_it() -> None:
    loose = _slack("p0", created=NOW - timedelta(hours=2), thread=None)
    older = _slack("p1", created=NOW - timedelta(hours=5))
    newer = _slack("p2", created=NOW - timedelta(hours=1))

    found = app_signal_candidates(
        [RememberedSignal(signal=s) for s in (loose, older, newer)], CLOCK, ()
    )

    assert sorted(c.signal.external_id for c in found if c.signal is not None) == ["p0", "p2"]


def test_of_two_rows_of_a_thread_touched_at_one_moment_the_first_read_stays() -> None:
    at = NOW - timedelta(hours=1)

    found = app_signal_candidates(
        [RememberedSignal(signal=_slack(n, created=at)) for n in ("p1", "p2")], CLOCK, ()
    )

    assert [c.signal.external_id for c in found if c.signal is not None] == ["p1"]


def _docs_row(
    external_id: str,
    *,
    seen: SignalMemoryDocument | None,
    due_at: datetime | None = None,
    updated_at: datetime | None = None,
    state: str | None = None,
) -> RememberedSignal:
    signal = Signal(
        integration_id="googledocs",
        app="Google Docs",
        external_id=external_id,
        kind="document shared with the user",
        title=f"doc {external_id}",
        due_at=due_at,
        updated_at=updated_at,
        state=state,
    )
    return RememberedSignal(signal=signal, memory=seen)


def _seen_unshown(external_id: str, state: str | None = None) -> SignalMemoryDocument:
    return SignalMemoryDocument(
        user_id=USER_ID,
        integration_id="googledocs",
        external_id=external_id,
        first_seen=NOW - timedelta(days=2),
        last_seen=NOW - timedelta(days=1),
        last_state=state,
    )


def test_app_signals_lead_with_the_scouts_urgent_then_the_recently_moved() -> None:
    """The founder's GitHub: Jun 2025 issues and a Jun 30 PR led two PR threads updated this week."""

    def github(
        external_id: str,
        updated: datetime | None,
        importance: SignalImportance = SignalImportance.NORMAL,
    ) -> RememberedSignal:
        signal = Signal(
            integration_id="github",
            app="GitHub",
            external_id=external_id,
            kind="open issue assigned to the user",
            title=f"item {external_id}",
            updated_at=updated,
            importance=importance,
        )
        return RememberedSignal(signal=signal)

    found = app_signal_candidates(
        [
            github("issue-111", datetime(2025, 6, 18, 22, 33, tzinfo=UTC)),
            github("issue-110", datetime(2025, 6, 18, 22, 33, tzinfo=UTC)),
            github("pr-2", datetime(2026, 6, 30, 3, 2, tzinfo=UTC)),
            github("undated", None),
            github("thread-18", NOW - timedelta(days=1)),
            github("thread-17", NOW - timedelta(days=2)),
            github("overdue", datetime(2026, 3, 1, tzinfo=UTC), SignalImportance.HIGH),
        ],
        CLOCK,
        (),
    )

    assert [c.ref.external_id for c in found if c.ref is not None] == [
        "overdue",
        "thread-18",
        "thread-17",
        "pr-2",
        "issue-111",
        "issue-110",
        "undated",
    ]


class TestIntegrationName:
    def test_an_id_the_catalog_does_not_hold_names_itself_in_the_error(self) -> None:
        with pytest.raises(KeyError) as raised:
            integration_name("nope")

        assert raised.value.args == ("no integration 'nope' in the catalog",)


class TestCalendar:
    def test_an_event_is_only_ever_an_event_timed_on_the_users_clock(self) -> None:
        events = [
            BriefingEvent(date="2026-11-10", start="11:00", title="Sequoia", location="Zoom"),
            BriefingEvent(date="2026-11-10", title="Diwali"),
            BriefingEvent(date="2026-11-13", start="15:00", title="Pitch to Accel"),
            BriefingEvent(date="2026-11-10", title="Offsite", location="Goa"),
        ]

        found = calendar_candidates(events, date(2026, 11, 10))

        assert [(c.is_event, c.title, c.time, c.detail, c.action) for c in found] == [
            (True, "Sequoia", "11:00 AM", "Zoom", BriefAction.ATTEND),
            (True, "Diwali", None, "all day", BriefAction.ATTEND),
            (True, "Pitch to Accel", "Fri 3:00 PM", None, BriefAction.ATTEND),
            (True, "Offsite", None, "all day | Goa", BriefAction.ATTEND),
        ]
        assert {c.app for c in found} == {"Google Calendar"}

    @pytest.mark.parametrize(
        ("response", "answer"),
        [
            (CalendarResponse.TENTATIVE, "the user answered tentative"),
            (CalendarResponse.NEEDS_ACTION, "the user has not answered the invite"),
        ],
    )
    def test_an_events_line_says_its_end_place_calendar_people_and_the_users_answer(
        self, response: CalendarResponse, answer: str
    ) -> None:
        event = BriefingEvent(
            date="2026-11-10",
            start="11:00",
            end="12:30",
            title="Sequoia",
            location="Zoom",
            calendar="Work",
            organizer="Priya",
            guests=3,
            response=response,
        )

        [found] = calendar_candidates([event], date(2026, 11, 10))

        assert found.detail == (
            "until 12:30 PM | Zoom | on the Work calendar | organized by Priya"
            f" | 3 other(s) invited | {answer}"
        )


def _ledger(approval_id: str, **fields: Any) -> ApprovalLedgerDocument:
    defaults: dict[str, Any] = {
        "approval_id": approval_id,
        "conversation_id": "conv-1",
        "user_id": USER_ID,
        "fingerprint": f"fp-{approval_id}",
        "tool_name": "GMAIL_SEND_EMAIL",
        "summary": "Send the invoice to Acme",
    }
    return ApprovalLedgerDocument(**{**defaults, **fields})


class TestApprovals:
    async def test_pending_approvals_wait_on_the_user_except_a_todos_own(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ledger = AsyncMock(
            return_value=[
                _ledger("ap_1"),
                _ledger(
                    "ap_2",
                    summary="Post the launch tweet",
                    owner_run_type="todo",
                    owner_id="7dc96f776c8423e57a278548",
                ),
                _ledger("ap_3", tool_name="create_reminder", summary=""),
            ]
        )
        monkeypatch.setattr(approval_ledger_repository, "list_pending_for_user", ledger)

        found = await approval_candidates(USER_ID, {"7dc96f776c8423e57a278548"})

        assert [(c.app, c.title, c.state) for c in found] == [
            ("Gmail", "Send the invoice to Acme", "you"),
            ("GAIA", "Create reminder in GAIA", "you"),
        ]
        assert [c.source for c in found] == ["gmail", "gaia"]
        assert [str(c.seen_as) for c in found] == ["approval:ap_1", "approval:ap_3"]
        assert {c.action for c in found} == {BriefAction.APPROVE}
        assert {c.detail for c in found} == {"waiting for your approval"}
        assert last_await(ledger).args == (USER_ID,)

    async def test_an_approval_opens_the_conversation_its_card_waits_in(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Dhruv replay 11-12: "review the update" went out as text, the approval had no address."""
        monkeypatch.setattr(
            approval_ledger_repository,
            "list_pending_for_user",
            AsyncMock(
                return_value=[
                    _ledger("ap_1"),
                    _ledger("ap_2", conversation_id="conv-2", tool_name="create_reminder"),
                ]
            ),
        )

        found = await approval_candidates(USER_ID, set())

        assert [c.url for c in found] == [
            f"{settings.FRONTEND_URL}/c/conv-1",
            f"{settings.FRONTEND_URL}/c/conv-2",
        ]

    async def test_copies_of_one_pending_action_are_one_item_that_says_how_many(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Founder: five pending instruction changes read as five quoted "Change your saved instructions"."""
        copies = [
            _ledger(
                f"ap_{n}",
                tool_name="update_user_instructions",
                summary=f"Change your saved instructions to rule {n}",
                args={"scope": "global", "content": f"rule {n}"},
                created_at=NOW + timedelta(minutes=n),
            )
            for n in (3, 0, 4, 1, 2)
        ]
        reminders = [
            _ledger("ap_y", tool_name="create_reminder", conversation_id="conv-r", created_at=NOW),
            _ledger(
                "ap_x",
                tool_name="create_reminder",
                conversation_id="conv-r",
                created_at=NOW + timedelta(minutes=1),
            ),
            _ledger(
                "ap_z",
                tool_name="create_reminder",
                conversation_id="conv-s",
                summary="Remind you to call Sam",
            ),
        ]
        monkeypatch.setattr(
            approval_ledger_repository,
            "list_pending_for_user",
            AsyncMock(return_value=[*copies, _ledger("ap_mail"), *reminders]),
        )

        found = await approval_candidates(USER_ID, set())

        assert [(c.title, c.detail, str(c.seen_as), c.url) for c in found] == [
            (
                "Change your saved instructions for GAIA",
                "5 of these wait for your approval",
                "approval:ap_4",
                f"{settings.FRONTEND_URL}/c/conv-1",
            ),
            (
                "Send the invoice to Acme",
                "waiting for your approval",
                "approval:ap_mail",
                f"{settings.FRONTEND_URL}/c/conv-1",
            ),
            (
                "Create reminder in GAIA",
                "2 of these wait for your approval",
                "approval:ap_x",
                f"{settings.FRONTEND_URL}/c/conv-r",
            ),
            (
                "Remind you to call Sam",
                "waiting for your approval",
                "approval:ap_z",
                f"{settings.FRONTEND_URL}/c/conv-s",
            ),
        ]

    async def test_a_ledger_row_names_the_app_its_mcp_tool_key_points_at(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row = _ledger(
            "ap_1",
            tool_key=mcp_tool_key(MCPToolIdentity(integration_id="linear", server_name="linear")),
        )
        monkeypatch.setattr(
            approval_ledger_repository, "list_pending_for_user", AsyncMock(return_value=[row])
        )

        [found] = await approval_candidates(USER_ID, set())

        assert (found.source, found.app) == ("linear", "Linear")

    async def test_a_connector_approval_names_the_connector_not_gaia(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connector = make_connector_doc(
            "c0ffee00-0000-4000-8000-00000000000b", USER_ID, make_connector_spec("rest"), "Resend"
        )
        row = _ledger(
            "ap_1",
            tool_name=RUN_CONNECTOR_TOOL,
            tool_key=connector_command_key(
                ConnectorCommand(connector.integration_id, "POST /emails")
            ),
        )
        monkeypatch.setattr(
            approval_ledger_repository, "list_pending_for_user", AsyncMock(return_value=[row])
        )

        with stored_connectors(connector):
            [found] = await approval_candidates(USER_ID, set())

        assert (found.source, found.app) == (connector.integration_id, "Resend")

    async def test_a_row_owned_by_an_uncovered_todo_still_waits_on_the_user(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rows = [
            _ledger("ap_1", owner_run_type="todo", owner_id="7dc96f776c8423e57a278548"),
            _ledger("ap_2", owner_run_type="todo", owner_id="b2"),
        ]
        monkeypatch.setattr(
            approval_ledger_repository, "list_pending_for_user", AsyncMock(return_value=rows)
        )

        found = await approval_candidates(USER_ID, {"7dc96f776c8423e57a278548"})

        assert [str(c.seen_as) for c in found] == ["approval:ap_2"]


class TestReminders:
    async def test_todays_reminders_are_read_for_the_users_local_day(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        start, end = NOW - timedelta(hours=2), NOW + timedelta(hours=22)
        due = ReminderDocument(
            id="372e8b17bc19492f1db55df7",
            user_id=USER_ID,
            payload=StaticReminderPayload(
                title="Call the dentist", body="Six-month cleaning appointment"
            ),
            scheduled_at=NOW + timedelta(hours=5),
        )
        read = AsyncMock(return_value=[due])
        monkeypatch.setattr(reminder_repository, "find_scheduled_between", read)

        [found] = await reminder_candidates(USER_ID, start, end)

        assert (found.title, found.detail, found.due_at, found.action) == (
            "Call the dentist",
            "Six-month cleaning appointment",
            due.scheduled_at,
            BriefAction.ATTEND,
        )
        assert last_await(read).args == (USER_ID, start, end)
        assert str(found.seen_as) == f"reminder:{due.id}"


def _run(
    execution_id: str, workflow_id: str, hours_ago: int, error: str | None = None
) -> WorkflowExecutionDocument:
    """Return a run that failed with error, or succeeded without one."""
    started_at = NOW - timedelta(hours=hours_ago)
    status: WorkflowExecutionStatus = "success" if error is None else "failed"
    return WorkflowExecutionDocument(
        **run_outcome(status, started_at),
        execution_id=execution_id,
        workflow_id=workflow_id,
        user_id=USER_ID,
        status=status,
        started_at=started_at,
        error_message=error,
    )


def _workflow(workflow_id: str, title: str) -> WorkflowDocument:
    return WorkflowDocument(
        delivery=WorkflowDelivery.NOW,
        id=workflow_id,
        user_id=USER_ID,
        title=title,
        prompt="-",
        steps=[],
        trigger_config=TriggerConfig(type=TriggerType.SCHEDULE),
    )


class TestFailedRuns:
    async def test_a_workflow_that_ran_fine_after_failing_reads_as_recovered(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runs = [
            _run("e4", "wf-sync", 1),
            _run("e3", "wf-sync", 2, "Rate limited"),
            _run("e2", "wf-sync", 3, "Rate limited"),
            _run("e1", "wf-sync", 4, "Rate limited"),
        ]
        monkeypatch.setattr(
            workflow_executions_repository, "list_since", AsyncMock(return_value=runs)
        )
        monkeypatch.setattr(
            workflow_repository, "find_system_workflows", AsyncMock(return_value=[])
        )
        monkeypatch.setattr(
            workflow_repository,
            "find_by_ids_for_user",
            AsyncMock(return_value=[_workflow("wf-sync", "CRM sync")]),
        )

        (found,) = await failed_run_candidates(USER_ID, NOW - timedelta(days=1))

        assert (found.title, found.detail, found.state, found.action) == (
            "CRM sync recovered",
            "failed 3 time(s) since the last brief, then its latest run succeeded",
            "note",
            None,
        )
        assert str(found.seen_as) == "workflow:wf-sync"

    async def test_one_item_per_failed_workflow_naming_its_latest_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        since = NOW - timedelta(days=1)
        runs = [
            _run("e3", "wf-sync", 1, "HubSpot token expired"),
            _run("e2", "wf-digest", 3, "Timed out"),
            _run("e1", "wf-sync", 6, "Rate limited"),
        ]
        list_since = AsyncMock(return_value=runs)
        monkeypatch.setattr(workflow_executions_repository, "list_since", list_since)
        find_system = AsyncMock(return_value=[_workflow("wf-brief", "Daily briefing")])
        find_titles = AsyncMock(
            return_value=[_workflow("wf-sync", "CRM sync"), _workflow("wf-digest", "Digest")]
        )
        monkeypatch.setattr(workflow_repository, "find_system_workflows", find_system)
        monkeypatch.setattr(workflow_repository, "find_by_ids_for_user", find_titles)

        found = await failed_run_candidates(USER_ID, since)

        assert [(c.title, c.detail, c.state, c.action) for c in found] == [
            (
                "CRM sync failed",
                "HubSpot token expired | failed 2 time(s) since the last brief",
                "failed",
                BriefAction.RETRY,
            ),
            (
                "Digest failed",
                "Timed out | failed 1 time(s) since the last brief",
                "failed",
                BriefAction.RETRY,
            ),
        ]
        assert [str(c.seen_as) for c in found] == ["workflow:wf-sync", "workflow:wf-digest"]
        assert last_await(list_since).kwargs == {"exclude_workflow_ids": ["wf-brief"], "limit": 200}
        assert last_await(list_since).args == (USER_ID, since)
        assert last_await(find_system).args == (USER_ID, BRIEFING_RHYTHM_WORKFLOW_KEYS)
        assert last_await(find_titles).args == (["wf-sync", "wf-digest"], USER_ID)


def test_an_apps_figures_reach_the_line_the_brief_reads() -> None:
    """Firecrawl's credits and Resend's quota were read and then never reached the brief."""
    signal = Signal(
        integration_id="firecrawl",
        app="Firecrawl",
        external_id="credits",
        kind="credit usage",
        title="credit usage",
        figures={"remaining_credits": 480.0, "used_percent": 4.0},
    )

    [found] = app_signal_candidates([RememberedSignal(signal=signal)], CLOCK, ())

    assert "figures: remaining credits 480, used percent 4" in present(found.detail)


def _record(external_id: str, app: str = "Linear", **fields: object) -> RememberedSignal:
    """Return an app's record; fields are the Signal's own (question, state, due_at, url, title)."""
    return RememberedSignal(
        signal=Signal.model_validate(
            {
                "integration_id": app.lower(),
                "app": app,
                "external_id": external_id,
                "kind": "item",
                "title": f"Item {external_id}",
                **fields,
            }
        )
    )


def test_records_rank_by_what_they_ask_then_their_state_and_due_date_never_the_apps_order() -> None:
    """Most apps return newest first; Dec 16's 48 finished deployments buried the one open alert."""
    found = app_signal_candidates(
        [
            _record("changed", question=LearnQuestion.CHANGED),
            _record("ready", question=LearnQuestion.BROKEN, state="ready"),
            _record("failed", question=LearnQuestion.BROKEN, state="failed"),
            _record("later", question=LearnQuestion.NEEDS_ME, due_at=NOW + timedelta(days=3)),
            _record("soon", question=LearnQuestion.NEEDS_ME, due_at=NOW + timedelta(hours=3)),
        ],
        CLOCK,
        (),
    )

    assert [c.ref.external_id for c in found if c.ref] == [
        "soon",
        "later",
        "failed",
        "ready",
        "changed",
    ]


def test_a_record_naming_a_goal_ranks_above_one_that_does_not() -> None:
    found = app_signal_candidates(
        [_record("a", title="Fix the login"), _record("b", title="Ship the YC application")],
        CLOCK,
        goal_terms=("YC",),
    )

    assert [c.ref.external_id for c in found if c.ref] == ["b", "a"]


def test_a_goal_named_only_in_a_records_text_still_ranks_it_first() -> None:
    found = app_signal_candidates(
        [_record("a", title="Fix the login"), _record("b", title="Draft", text="for the YC deck")],
        CLOCK,
        goal_terms=("YC",),
    )

    assert [c.ref.external_id for c in found if c.ref] == ["b", "a"]


def test_the_larger_amount_ranks_first_and_a_record_with_none_last() -> None:
    found = app_signal_candidates(
        [_record("none"), _record("small", amount=0.5), _record("large", amount=900.0)],
        CLOCK,
        (),
    )

    assert [c.ref.external_id for c in found if c.ref] == ["large", "small", "none"]


def test_one_thing_in_two_apps_is_one_line_from_the_more_urgent() -> None:
    """A Vercel failure email and the Manufact alert for the same deploy were two lines."""
    link = "https://vercel.com/acme/deploy/7"
    found = app_signal_candidates(
        [
            _record("m1", "Manufact", question=LearnQuestion.BROKEN, state="failed", url=link),
            _record("e1", "Gmail", question=LearnQuestion.CHANGED, url=link),
            _record("t1", "Todoist", title="Deploy #7 failed!"),
            _record("t2", "Linear", title="deploy 7 failed"),
            _record("t3", "Linear", title="Deploy 7 failed"),
        ],
        CLOCK,
        (),
    )

    assert [(c.app, c.ref.external_id) for c in found if c.ref] == [
        ("Manufact", "m1"),
        ("Todoist", "t1"),
    ]


def test_each_record_says_which_question_it_answers() -> None:
    [found] = app_signal_candidates([_record("a", question=LearnQuestion.BROKEN)], CLOCK, ())

    assert "answers: what is broken or at risk" in present(found.detail)


@pytest.mark.parametrize(
    ("question", "state", "item_state"),
    [
        (LearnQuestion.BROKEN, "not_firing", ItemState.NOTE),
        (LearnQuestion.BROKEN, "firing", ItemState.YOU),
        (LearnQuestion.NEEDS_ME, "open", ItemState.YOU),
        (LearnQuestion.CHANGED, "open", ItemState.NOTE),
        (LearnQuestion.NUMBERS, None, ItemState.NOTE),
        (None, "open", ItemState.YOU),
    ],
)
def test_a_record_waits_on_the_user_only_when_its_question_asks_and_its_state_agrees(
    question: LearnQuestion | None, state: str | None, item_state: ItemState
) -> None:
    """Dec 18 replay: five PostHog alerts showing not_firing read as "retry"."""
    [found] = app_signal_candidates(
        [_record("a1", "PostHog", question=question, state=state)], CLOCK, ()
    )

    assert found.state is item_state
