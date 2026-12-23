"""The capability block is generated from the registries, so what comms says GAIA can do is exactly what ships."""

import re

import pytest

from app.agents.prompts.capability_prompts import (
    _TASKS,
    _TRIGGER_TEXT,
    CAPABILITY_SECTION_HEADER,
    _channels_line,
    _inbox_desk_line,
    _integrations_line,
    build_capability_block,
)
from app.agents.prompts.comms_prompts import COMMS_AGENT_PROMPT
from app.config.oauth_config import OAUTH_INTEGRATIONS, get_integration_by_id
from app.constants.task_work import INBOX_DESK_LEAD_HOURS, INBOX_DESK_TITLE
from app.constants.tasks import TriggerKind
from app.services.system_workflows.definitions import SYSTEM_TASKS_BY_INTEGRATION


@pytest.mark.unit
class TestCapabilityBlock:
    def test_every_task_gaia_sets_up_is_described_by_when_it_runs_and_what_it_does(self) -> None:
        block = build_capability_block()
        for integration_id, tasks in SYSTEM_TASKS_BY_INTEGRATION.items():
            integration = get_integration_by_id(integration_id)
            assert integration is not None, integration_id
            for made in tasks:
                assert f"- {integration.name}: {made.request.title}. {made.description}" in block
        assert "every day 1h before the daily brief" in block
        assert "60 minutes before each meeting" in block
        assert "0 7 * * *" not in block

    def test_everything_that_can_start_a_task_is_explained(self) -> None:
        block = build_capability_block()
        assert set(_TRIGGER_TEXT) == set(TriggerKind)
        assert (
            "WHEN GAIA STARTS A TASK: when the user presses run, or by any of these: "
            f"{'; '.join(_TRIGGER_TEXT[kind] for kind in TriggerKind)}."
        ) in block

    def test_built_in_tasks_are_one_per_line_under_an_exact_header(self) -> None:
        block = build_capability_block()
        header = (
            "BUILT-IN TASKS: the moment an integration is connected, GAIA sets these up "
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
            f"INBOX DESK: once Gmail is connected, GAIA keeps one task of its own, the "
            f"{INBOX_DESK_TITLE}, that runs every day {INBOX_DESK_LEAD_HOURS}h before the daily "
            "brief. It goes through every connected inbox, opens a task for every thread where the user "
            "owes a reply or is waiting on one, saves reply drafts without sending them, puts "
            "personal events from mail on the calendar, and what it finds goes into the daily "
            "brief. It organizes their Gmail or adds what mail asks of them to their tasks only after they "
            "say yes. The user changes when it runs or what it does by telling GAIA, like any "
            "task."
        )

    def test_one_kind_of_thing_covers_to_dos_reminders_and_gaias_own_work(self) -> None:
        block = build_capability_block()
        assert "each one is done by the user or by GAIA" in block
        assert "One the user does can have a bell" in block
        assert "tracked" not in block.lower()
        assert "workflow" not in block.lower()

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

    def test_tasks_memory_and_research_are_explained(self) -> None:
        block = build_capability_block()
        for header in ("TASKS:", "MEMORY:", "RESEARCH, WRITING, FILES:"):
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
            "and the built-in tasks below switch on by themselves. Beyond the catalog, GAIA can "
            "add any remote MCP server by its URL (a vendor's official server or the user's own; "
            "no auth, OAuth, or a token entered in a secure form, never in chat) and use its tools "
            "the same way, and custom servers can be published to a community marketplace that "
            "integration search also covers."
        )

    def test_the_channels_line_names_every_bot_platform_in_display_order(self) -> None:
        assert _channels_line() == (
            "CHANNELS: the user can text GAIA on Discord, Slack, Telegram, WhatsApp, iMessage as "
            "well as the web app. Task results, reminders and briefs go to the one place the "
            "user is active (a linked chat app or the GAIA app). With no chat app to reach, they "
            "wait in the GAIA app until it is opened."
        )

    def test_sections_are_separated_by_one_blank_line_under_the_header(self) -> None:
        block = build_capability_block()

        assert block.startswith(f"{CAPABILITY_SECTION_HEADER}\n\n{_TASKS}\n\n")
