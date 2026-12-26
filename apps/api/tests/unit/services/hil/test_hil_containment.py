"""Which calls may run as contained at all: decided by what the tool does, never by the judge."""

from langchain_core.tools import StructuredTool
import pytest

from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.constants.hil_destructive_tools import UNDONE_ALONE
from app.constants.mcp import MCP_INTEGRATION_ID_METADATA_KEY, MCP_SERVER_NAME_METADATA_KEY
from app.services.hil import gate
from app.services.hil.containment import can_be_contained, only_tells_them
from app.services.hil.tool_key import MCPToolIdentity
from app.services.hil.utils import GatedCall

pytestmark = pytest.mark.unit

EVENT = "GOOGLECALENDAR_CUSTOM_CREATE_EVENT"
MINE = {"summary": "Dentist", "start_datetime": "2027-01-08T10:00:00"}


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("send_notification", {"title": "Done", "message": "Your report is ready"}),
        ("GMAIL_MOVE_TO_TRASH", {"message_id": "m1"}),
        ("GMAIL_MOVE_THREAD_TO_TRASH", {"thread_id": "t1"}),
        ("GMAIL_ARCHIVE_EMAIL", {"message_ids": ["m1"]}),
        ("GMAIL_MODIFY_THREAD_LABELS", {"thread_id": "t1", "add_label_ids": ["Label_1"]}),
        ("GMAIL_BATCH_MODIFY_MESSAGES", {"message_ids": ["m1"], "add_label_ids": ["Label_1"]}),
        (EVENT, {"events": [MINE]}),
        (EVENT, {"events": [{**MINE, "attendees": [], "calendar_id": "primary"}]}),
        ("GOOGLECALENDAR_CREATE_EVENT", MINE),
        # Reviewed, and on no ask-first list.
        ("GMAIL_CREATE_EMAIL_DRAFT", {"recipient_email": "a@b.example"}),
        ("GMAIL_ADD_LABEL_TO_EMAIL", {"message_id": "m1"}),
    ],
)
def test_a_call_the_user_can_undo_with_nobody_else_reached_may(
    tool: str, args: dict[str, object]
) -> None:
    assert can_be_contained(tool, args, None)


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("GMAIL_SEND_EMAIL", {"recipient_email": "me@acme.example"}),
        ("GMAIL_SEND_DRAFT", {"draft_id": "r1"}),
        ("GMAIL_DELETE_MESSAGE", {"message_id": "m1"}),
        ("GMAIL_BATCH_DELETE_MESSAGES", {"message_ids": ["m1"]}),
        ("GOOGLEDRIVE_CREATE_PERMISSION", {"file_id": "f1"}),
        ("LINKEDIN_CREATE_COMMENT_ON_POST", {"text": "Nice"}),
        ("GOOGLECALENDAR_CUSTOM_DELETE_EVENT", {"events": [{"event_id": "e1"}]}),
        # A silent change still reaches the calendars of guests the call does not name.
        ("GOOGLECALENDAR_CUSTOM_PATCH_EVENT", {"event_id": "e1", "send_updates": "none"}),
        # The same act under another name: a post, a delete past the trash, access, an outside address, any query.
        ("GOOGLECALENDAR_CREATE_EVENT", {**MINE, "attendees": [{"email": "ravi@finserv.example"}]}),
        ("GOOGLECALENDAR_CREATE_EVENT", {**MINE, "calendar_id": "team@group.calendar.example"}),
        ("GOOGLECALENDAR_CREATE_EVENT", {**MINE, "eventType": "outOfOffice"}),
        ("GOOGLECALENDAR_QUICK_ADD", {"text": "Dentist tomorrow"}),
        ("LINKEDIN_CUSTOM_ADD_COMMENT", {"text": "Nice"}),
        ("TWITTER_SEND_A_NEW_MESSAGE_TO_A_DM_CONVERSATION", {"text": "Hi"}),
        ("GOOGLEDOCS_CUSTOM_DELETE_DOC", {"document_id": "d1"}),
        ("HUBSPOT_GDPR_DELETE", {"objectId": "7"}),
        ("GOOGLECALENDAR_ACL_INSERT", {"calendar_id": "primary"}),
        ("TRELLO_ADD_TOKENS_WEBHOOKS_BY_TOKEN", {"callbackURL": "https://a.example"}),
        ("GMAIL_UPDATE_VACATION_SETTINGS", {"enable_auto_reply": True}),
        ("GITHUB_RUN_GRAPH_QL_QUERY", {"query": "mutation {}"}),
        # Nobody reviewed it, and one of GAIA's own is not on the list by its name alone.
        ("exec", {"command": "call query-run"}),
        ("execute_workflow", {"workflow_id": "wf_1"}),
    ],
)
def test_a_call_that_reaches_people_or_stays_done_or_that_nobody_reviewed_may_not(
    tool: str, args: dict[str, object]
) -> None:
    assert not can_be_contained(tool, args, None)


@pytest.mark.parametrize(
    "events",
    [
        [{**MINE, "attendees": ["ravi@finserv.example"]}],
        [MINE, {**MINE, "attendees": ["ravi@finserv.example"]}],
        # However it is written, a guest is a guest.
        [{**MINE, "attendees": [{"email": "ravi@finserv.example"}]}],
        [{**MINE, "attendees": "ravi@finserv.example"}],
        # Another calendar may be shared.
        [{**MINE, "calendar_id": "team@group.calendar.example"}],
        # It does not say.
        [],
        None,
        "[]",
        ["Dentist"],
        [None],
    ],
)
def test_an_event_may_only_when_it_says_nobody_else_sees_it(events: object) -> None:
    assert not can_be_contained(EVENT, {"events": events}, None)


def test_a_servers_tool_lends_no_reviewed_name() -> None:
    server = MCPToolIdentity("custom-1", "send_notification")
    assert not can_be_contained("send_notification", {}, server)
    assert not can_be_contained("GMAIL_CREATE_EMAIL_DRAFT", {}, server)


def test_only_a_message_to_the_user_themselves_counts_as_telling_them() -> None:
    assert only_tells_them("send_notification", None)
    assert not only_tells_them("GMAIL_ARCHIVE_EMAIL", None)
    assert not only_tells_them("GMAIL_SEND_EMAIL", None)
    assert not only_tells_them(
        "send_notification", MCPToolIdentity("custom-1", "send_notification")
    )


@pytest.mark.parametrize("tool", list(UNDONE_ALONE))
def test_every_exception_is_on_a_reviewed_list_and_says_why_it_can_be_undone(tool: str) -> None:
    listed = {name for each in OAUTH_INTEGRATIONS for name in each.destructive_tools or ()}
    assert tool in listed | {"send_notification"}
    why = UNDONE_ALONE[tool].why
    # A sentence about this tool, and no other entry's.
    assert len(why.split()) >= 8 and why.endswith(".")
    assert [entry.why for entry in UNDONE_ALONE.values()].count(why) == 1


def test_the_judge_is_told_which_call_only_tells_the_user_something() -> None:
    """A server's own tool of that name may reach anybody, so only GAIA's counts."""

    def judged(name: str, metadata: dict[str, str] | None = None) -> bool:
        tool = StructuredTool.from_function(
            lambda message: message, name=name, description="Tell the user", metadata=metadata
        )
        call = GatedCall(name=name, id="c1", args={"message": "Rent is due"})
        return gate._judged_call(call, tool, "Tell the user", None).only_tells_them

    server = {
        MCP_INTEGRATION_ID_METADATA_KEY: "custom-1",
        MCP_SERVER_NAME_METADATA_KEY: "send_notification",
    }
    assert judged("send_notification")
    assert not judged("GMAIL_SEND_EMAIL")
    assert not judged("send_notification", server)
