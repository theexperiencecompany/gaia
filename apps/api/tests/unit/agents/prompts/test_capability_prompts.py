"""The capability block is generated from the registries, so what comms says GAIA can do is exactly what ships."""

import re

import pytest

from app.agents.prompts.capability_prompts import (
    _TODOS,
    CAPABILITY_SECTION_HEADER,
    _channels_line,
    _describe_cron,
    _describe_trigger,
    _describe_workflow,
    _inbox_desk_line,
    _integrations_line,
    build_capability_block,
)
from app.agents.prompts.comms_prompts import COMMS_AGENT_PROMPT
from app.config.oauth_config import OAUTH_INTEGRATIONS, get_integration_by_id
from app.constants.todos import INBOX_DESK_LEAD_HOURS, INBOX_DESK_TITLE
from app.constants.workflows import WorkflowDelivery
from app.models.workflow_models import (
    CreateWorkflowRequest,
    TriggerConfig,
    TriggerType,
    WorkflowStep,
)
from app.services.system_workflows.definitions import SYSTEM_WORKFLOWS_BY_INTEGRATION


def _workflow(
    description: str | None = "Reads the inbox and files the noise.",
    steps: list[str] | None = None,
) -> CreateWorkflowRequest:
    return CreateWorkflowRequest(
        delivery=WorkflowDelivery.NOW,
        title="Inbox Triage",
        description=description,
        prompt="Do the thing.",
        trigger_config=TriggerConfig(type=TriggerType.MANUAL),
        steps=[
            WorkflowStep(id=f"s{i}", title=title, category="gmail", description="step")
            for i, title in enumerate(steps or [])
        ]
        or None,
    )


@pytest.mark.unit
class TestDescribeCron:
    """Cron is rendered as a clock, never handed to the model raw, and only for shapes the renderer understands."""

    @pytest.mark.parametrize(
        ("cron", "expected"),
        [
            ("0 8 * * *", "every day at 08:00 in their timezone"),
            ("30 9 * * 1-5", "on cron days 1-5 at 09:30 in their timezone"),
            # Day-of-month or month set: not a daily shape, fall back to the raw cron.
            ("0 8 1 * *", "on the cron schedule 0 8 1 * * in their timezone"),
            ("0 8 * 6 *", "on the cron schedule 0 8 * 6 * in their timezone"),
            # Step minutes cannot be a clock; and a 4-field string is not cron.
            ("*/15 8 * * *", "on the cron schedule */15 8 * * * in their timezone"),
            ("0 8 * *", "on the cron schedule 0 8 * * in their timezone"),
        ],
    )
    def test_renders_the_shapes_it_understands_and_falls_back_otherwise(
        self, cron: str, expected: str
    ) -> None:
        assert _describe_cron(cron) == expected


@pytest.mark.unit
class TestDescribeTrigger:
    def test_manual_reads_as_the_user_running_it(self) -> None:
        assert _describe_trigger(TriggerConfig(type=TriggerType.MANUAL)) == "when the user runs it"

    def test_a_manual_trigger_with_a_stray_cron_is_still_manual(self) -> None:
        trigger = TriggerConfig(type=TriggerType.MANUAL, cron_expression="0 8 * * *")
        assert _describe_trigger(trigger) == "when the user runs it"

    def test_integration_names_its_event(self) -> None:
        trigger = TriggerConfig(type=TriggerType.INTEGRATION, trigger_name="gmail_new_message")
        assert _describe_trigger(trigger) == "on the gmail_new_message event"

    def test_integration_without_a_name_says_integration(self) -> None:
        assert (
            _describe_trigger(TriggerConfig(type=TriggerType.INTEGRATION))
            == "on the integration event"
        )


@pytest.mark.unit
class TestDescribeWorkflow:
    def test_full_line_lists_steps_without_doubled_periods(self) -> None:
        line = _describe_workflow(
            "Gmail", _workflow(steps=["Fetch the last day's emails.", "Draft replies"])
        )
        assert line == (
            "- Gmail: Inbox Triage, when the user runs it. Reads the inbox and files the noise. "
            "Steps: Fetch the last day's emails, Draft replies."
        )

    def test_only_the_trailing_period_is_trimmed(self) -> None:
        """A title or description ending in a capital is kept whole."""
        line = _describe_workflow(
            "Gmail", _workflow(description="Escalates anything from X.", steps=["Ping X"])
        )
        assert line == (
            "- Gmail: Inbox Triage, when the user runs it. Escalates anything from X. Steps: Ping X."
        )

    def test_no_steps_means_no_steps_clause(self) -> None:
        assert (
            _describe_workflow("Gmail", _workflow())
            == "- Gmail: Inbox Triage, when the user runs it. Reads the inbox and files the noise."
        )

    def test_no_description_means_no_empty_sentence(self) -> None:
        assert (
            _describe_workflow("Gmail", _workflow(description=None, steps=["Fetch"]))
            == "- Gmail: Inbox Triage, when the user runs it. Steps: Fetch."
        )


@pytest.mark.unit
class TestCapabilityBlock:
    def test_every_registered_system_workflow_is_described_with_its_trigger(self) -> None:
        block = build_capability_block()
        for integration_id, entries in SYSTEM_WORKFLOWS_BY_INTEGRATION.items():
            integration = get_integration_by_id(integration_id)
            assert integration is not None, integration_id
            for _, factory in entries:
                workflow = factory()
                assert f"- {integration.name}: {workflow.title}," in block
                assert (workflow.description or "").rstrip(".") in block

    def test_schedules_and_event_triggers_read_as_times_not_cron(self) -> None:
        block = build_capability_block()
        assert "every day 1h before the daily brief" in block
        assert "60 minutes before any calendar event" in block
        assert "10 minutes before any calendar event" in block
        assert "0 7 * * *" not in block

    def test_every_trigger_type_is_explained(self) -> None:
        block = build_capability_block()
        for kind in TriggerType:
            assert kind.value in block
        # The tracked-todo kinds are explained, not just named.
        assert "scheduled_todo, a tracked todo firing on its own schedule" in block
        assert "todo_trigger, a tracked todo woken by an integration event it watches" in block
        assert "TRIGGERS: a run starts one of these ways: manual, run when the user asks;" in block

    def test_built_in_workflows_are_one_per_line_under_an_exact_header(self) -> None:
        block = build_capability_block()
        header = (
            "BUILT-IN WORKFLOWS: the moment an integration is connected, GAIA provisions these "
            "for the user automatically (each can be paused, edited or reset to default):\n- "
        )
        assert header in block
        listing = block.split(header, 1)[1]
        lines = listing.split("\n")
        assert len(lines) >= 2
        assert all(line.startswith("- ") for line in lines[1:])

    def test_the_inbox_desk_is_its_own_section_with_its_real_schedule(self) -> None:
        assert f"\n\n{_inbox_desk_line()}\n\n" in build_capability_block()
        assert _inbox_desk_line() == (
            f"INBOX DESK: once Gmail is connected, GAIA keeps one tracked todo, the "
            f"{INBOX_DESK_TITLE}, that runs every day {INBOX_DESK_LEAD_HOURS}h before the daily "
            "brief. It goes through every connected inbox, opens a tracked todo for every thread where the user "
            "owes a reply or is waiting on one, saves reply drafts without sending them, puts "
            "personal events from mail on the calendar, and what it finds goes into the daily "
            "brief. It organizes their Gmail or adds mail's tasks to their todos only after they "
            "say yes. The user changes when it runs or what it does by telling GAIA, like any "
            "tracked todo."
        )

    def test_todos_cover_the_tracked_and_recurring_shape(self) -> None:
        block = build_capability_block()
        assert "TRACKED" in block
        assert "recurrence" in block
        assert "cron expression" in block

    def test_the_comms_prompt_carries_the_block_and_the_connect_rule(self) -> None:
        assert CAPABILITY_SECTION_HEADER in COMMS_AGENT_PROMPT
        rule = COMMS_AGENT_PROMPT.index("- CONNECT MEANS A CARD:")
        # The rule sits with the other hard rules.
        assert (
            COMMS_AGENT_PROMPT.index("## Hard rules") < rule < COMMS_AGENT_PROMPT.index("## Memory")
        )


@pytest.mark.unit
class TestGeneratedFacts:
    """The counts and names come from the registries, so add an integration or a bot and the prose follows."""

    def test_integration_count_matches_the_registry(self) -> None:
        from app.config.oauth_config import OAUTH_INTEGRATIONS

        block = build_capability_block()
        assert f"INTEGRATIONS: {len(OAUTH_INTEGRATIONS)} services" in block
        assert "show a connect card" in block

    def test_every_bot_platform_is_named(self) -> None:
        block = build_capability_block()
        for name in ("WhatsApp", "Telegram", "Discord", "Slack", "iMessage"):
            assert name in block

    def test_reminders_memory_and_research_are_explained(self) -> None:
        block = build_capability_block()
        for header in ("REMINDERS:", "MEMORY:", "RESEARCH, WRITING, FILES:"):
            assert header in block

    def test_no_dash_characters_leak_into_the_prompt(self) -> None:
        """Prompt prose rule: no em or en dashes, the hygiene tests scan for them."""
        block = build_capability_block()
        assert "\u2014" not in block
        assert "\u2013" not in block


class TestGeneratedLines:
    """The two registry-derived sentences, read by the model verbatim."""

    def test_the_integrations_line_counts_by_category_most_common_first(self) -> None:
        line = _integrations_line()

        head, _, tail = line.partition("). ")
        assert head.startswith(
            f"INTEGRATIONS: {len(OAUTH_INTEGRATIONS)} services the user can connect ("
        )
        categories = head.split("(", 1)[1].split(", ")
        counts = [int(entry.split(" ", 1)[0]) for entry in categories]
        assert sum(counts) == len(OAUTH_INTEGRATIONS)
        assert counts == sorted(counts, reverse=True)
        # Category ids are snake_case in the registry; the model reads words.
        assert all(re.fullmatch(r"\d+ [a-z]+(?: [a-z]+)*", entry) for entry in categories)
        assert tail == (
            "GAIA can search them for what the user needs and show a connect card in chat. Nothing "
            "runs on a service before it is connected; once it is, GAIA gets that service's tools, "
            "and the built-in workflows below switch on by themselves. Beyond the catalog, GAIA can "
            "add any remote MCP server by its URL (a vendor's official server or the user's own; "
            "no auth, OAuth, or a token entered in a secure form, never in chat) and use its tools "
            "the same way, and custom servers can be published to a community marketplace that "
            "integration search also covers. Any service with a CLI, REST API or SDK connects as a "
            "connector, ready-made in the catalog or defined by GAIA (define_connector) when the "
            "catalog has none: on a card that shows the exact hosts it reaches, the user signs in "
            "through the CLI's own login (GAIA shows the link and code, the user approves in their "
            "browser) or enters the key's fields, GAIA verifies it, and every call runs in a "
            "throwaway sandbox that holds the credential for that call only."
        )

    def test_the_channels_line_names_every_bot_platform_in_display_order(self) -> None:
        assert _channels_line() == (
            "CHANNELS: the user can text GAIA on Discord, Slack, Telegram, WhatsApp, iMessage as "
            "well as the web app. Workflow results, reminders and briefs go to the one place the "
            "user is active (a linked chat app or the GAIA app). With no chat app to reach, they "
            "wait in the GAIA app until it is opened."
        )

    def test_sections_are_separated_by_one_blank_line_under_the_header(self) -> None:
        block = build_capability_block()

        assert block.startswith(f"{CAPABILITY_SECTION_HEADER}\n\n{_TODOS}\n\n")
