"""The matchable-fields catalog must stay honest about the payload models.

Three properties, each of which has failed in a real trigger change before:
coverage against the live trigger list, field names that actually exist, and
declared types that match the payload model's annotation.
"""

from types import UnionType
from typing import Union, get_args, get_origin

from pydantic import BaseModel, ValidationError
import pytest

from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.constants.triggers import GAIA_EVENT_TRIGGERS
from app.models.composio_schemas import (
    GoogleDocsDocumentUpdatedPayload,
    LinearIssueCreatedPayload,
    NotionPageCreatedPayload,
    SlackChannelCreatedPayload,
)
from app.models.trigger_subscription_models import (
    OPERATORS_BY_FIELD_TYPE,
    MatchableField,
    MatchableFieldType,
    MatchableTrigger,
)
from app.services.triggers import matchable_fields as mf
from app.services.triggers.matchable_fields import MATCHABLE_TRIGGERS, get_matchable_trigger

pytestmark = pytest.mark.unit


def _offered_trigger_names() -> set[str]:
    """Every GAIA-facing trigger name the workflow catalog publishes."""
    return {
        trigger.trigger_schema.slug
        for integration in OAUTH_INTEGRATIONS
        for trigger in integration.associated_triggers
        if trigger.trigger_schema
    }


def _unwrap_optional(annotation: object) -> object:
    """Str | None -> str. Payload fields are optional almost everywhere."""
    if get_origin(annotation) not in (Union, UnionType):
        return annotation
    args = [a for a in get_args(annotation) if a is not type(None)]
    return args[0] if len(args) == 1 else annotation


def _resolve(model: type[BaseModel], dotted_name: str) -> object:
    """Return the annotation for dotted_name on model, or None if it does not exist."""
    current: object = model
    for segment in dotted_name.split("."):
        if not (isinstance(current, type) and issubclass(current, BaseModel)):
            return None
        info = current.model_fields.get(segment)
        if info is None:
            return None
        current = _unwrap_optional(info.annotation)
    return current


def _field(name: str, type_: MatchableFieldType) -> MatchableField:
    return MatchableField(name=name, type=type_, description="Any", example="any")


_CATALOG_ITEMS = sorted(MATCHABLE_TRIGGERS.items())


def _covered_prefixes(entry: MatchableTrigger) -> set[str]:
    """Top-level names reached only through a dotted child (document.id)."""
    named = set(entry.field_names) | set(entry.excluded)
    return {name.split(".", 1)[0] for name in named if "." in name}


class TestCatalogCoverage:
    def test_catalog_matches_the_offered_trigger_list_exactly(self) -> None:
        # Equality, not a subset: a new trigger with no catalog entry is
        # unsubscribable, and a stale entry points at a trigger nobody can fire. GAIA's
        # own events are offered by GAIA, not by an integration's trigger list.
        assert set(MATCHABLE_TRIGGERS) == _offered_trigger_names() | GAIA_EVENT_TRIGGERS

    @pytest.mark.parametrize(("trigger_name", "entry"), _CATALOG_ITEMS)
    def test_every_payload_field_is_catalogued_or_excluded(
        self, trigger_name: str, entry: MatchableTrigger
    ) -> None:
        named = set(entry.field_names) | set(entry.excluded)
        prefixes = _covered_prefixes(entry)
        unaccounted = {
            field for field in entry.payload_model.model_fields if field not in named | prefixes
        }
        assert not unaccounted, (
            f"{trigger_name}: payload fields neither matchable nor excluded: {sorted(unaccounted)}"
        )

    @pytest.mark.parametrize(("trigger_name", "entry"), _CATALOG_ITEMS)
    def test_nested_payload_fields_are_catalogued_or_excluded(
        self, trigger_name: str, entry: MatchableTrigger
    ) -> None:
        named = set(entry.field_names) | set(entry.excluded)
        for prefix in _covered_prefixes(entry):
            nested = _resolve(entry.payload_model, prefix)
            assert isinstance(nested, type) and issubclass(nested, BaseModel), (
                f"{trigger_name}: dotted names are only allowed over a typed model, "
                f"but {prefix} resolves to {nested!r}"
            )
            unaccounted = {
                f"{prefix}.{field}"
                for field in nested.model_fields
                if f"{prefix}.{field}" not in named
            }
            assert not unaccounted, (
                f"{trigger_name}: nested fields neither matchable nor excluded: "
                f"{sorted(unaccounted)}"
            )


class TestCatalogFields:
    @pytest.mark.parametrize("name", ["nowhere", "id.deeper"])
    def test_a_field_the_payload_does_not_carry_is_refused(self, name: str) -> None:
        with pytest.raises(ValidationError, match="SlackChannelCreatedPayload"):
            MatchableTrigger(
                payload_model=SlackChannelCreatedPayload,
                fields=(_field(name, MatchableFieldType.STRING),),
            )

    def test_a_field_carried_as_another_type_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="not string"):
            MatchableTrigger(
                payload_model=SlackChannelCreatedPayload,
                fields=(_field("created", MatchableFieldType.STRING),),
            )

    @pytest.mark.parametrize(("trigger_name", "entry"), _CATALOG_ITEMS)
    def test_excluded_names_reference_real_payload_fields(
        self, trigger_name: str, entry: MatchableTrigger
    ) -> None:
        # An exclusion for a field that does not exist documents nothing.
        for name in entry.excluded:
            assert _resolve(entry.payload_model, name) is not None, (
                f"{trigger_name} excludes {name}, which is not a payload field"
            )

    @pytest.mark.parametrize(("trigger_name", "entry"), _CATALOG_ITEMS)
    def test_exclusion_reasons_are_present(
        self, trigger_name: str, entry: MatchableTrigger
    ) -> None:
        for name, reason in entry.excluded.items():
            assert reason.strip(), f"{trigger_name} excludes {name} with no reason"

    @pytest.mark.parametrize(("trigger_name", "entry"), _CATALOG_ITEMS)
    def test_a_title_field_is_a_catalogued_string(
        self, trigger_name: str, entry: MatchableTrigger
    ) -> None:
        if entry.title_field is None:
            return
        field = entry.field(entry.title_field)
        assert field is not None, f"{trigger_name} names an uncatalogued title field"
        assert field.type is MatchableFieldType.STRING

    @pytest.mark.parametrize(("trigger_name", "entry"), _CATALOG_ITEMS)
    def test_field_names_are_unique(self, trigger_name: str, entry: MatchableTrigger) -> None:
        names = list(entry.field_names)
        assert len(names) == len(set(names)), f"{trigger_name} lists a field twice"

    @pytest.mark.parametrize(("trigger_name", "entry"), _CATALOG_ITEMS)
    def test_every_field_type_has_operators(
        self, trigger_name: str, entry: MatchableTrigger
    ) -> None:
        # A field whose type has no operators can be named but never tested.
        for field in entry.fields:
            assert OPERATORS_BY_FIELD_TYPE[field.type], (
                f"{trigger_name}.{field.name} has type {field.type} with no operators"
            )


class TestLookup:
    def test_returns_the_entry_for_a_known_trigger(self) -> None:
        entry = get_matchable_trigger("gmail_new_message")
        assert entry is not None
        assert "thread_id" in entry.field_names

    def test_returns_none_for_an_unknown_trigger(self) -> None:
        assert get_matchable_trigger("nope_not_a_trigger") is None

    def test_gmail_triggers_share_one_entry(self) -> None:
        # Both fire GMAIL_NEW_GMAIL_MESSAGE and deliver the same payload.
        assert MATCHABLE_TRIGGERS["gmail_new_message"] is MATCHABLE_TRIGGERS["gmail_poll_inbox"]

    def test_the_sent_trigger_is_subscribable_by_thread_and_recipient(self) -> None:
        entry = get_matchable_trigger("gmail_email_sent")
        assert entry is not None
        assert {"thread_id", "message_id", "recipients", "to", "subject"} <= set(entry.field_names)
        # Composio sends recipients as one comma-separated string, so reaching a
        # single address is a text contains, not a list membership test.
        recipients = entry.field("recipients")
        assert recipients is not None
        assert recipients.type is MatchableFieldType.STRING

    def test_the_sent_trigger_has_its_own_payload_shape(self) -> None:
        # A sent message carries no labels and adds cc/bcc/recipients, so reusing
        # the inbox entry would offer fields that are never present.
        sent = MATCHABLE_TRIGGERS["gmail_email_sent"]
        assert sent is not MATCHABLE_TRIGGERS["gmail_new_message"]
        assert sent.field("label_ids") is None

    def test_field_lookup_finds_a_catalogued_field(self) -> None:
        entry = MATCHABLE_TRIGGERS["gmail_new_message"]
        field = entry.field("thread_id")
        assert field is not None
        assert field.type is MatchableFieldType.STRING

    def test_field_lookup_misses_an_excluded_field(self) -> None:
        entry = MATCHABLE_TRIGGERS["gmail_new_message"]
        assert entry.field("payload") is None


_STRING = MatchableFieldType.STRING


class TestFactoryHelpers:
    """Exercise the field builder and the three shared-envelope factories directly.

    MATCHABLE_TRIGGERS is frozen at import, so a mutation to a literal inside
    _f / _google_doc / _notion / _linear is invisible through the
    catalog — the description and example text the agent is shown before writing a
    condition would silently drift with nothing to catch it. These pin every name,
    type, description and example the factories emit.
    """

    def test_f_carries_every_attribute_through(self) -> None:
        field = mf._f("thread_id", _STRING, "Gmail thread the message belongs to", "18c9f0a1")
        assert field.name == "thread_id"
        assert field.type is _STRING
        assert field.description == "Gmail thread the message belongs to"
        assert field.example == "18c9f0a1"

    def test_google_doc_factory_builds_the_full_field_set(self) -> None:
        entry = mf._google_doc(GoogleDocsDocumentUpdatedPayload, "Id of the sentinel document")

        assert [(f.name, f.type, f.description, f.example) for f in entry.fields] == [
            ("document.id", _STRING, "Id of the sentinel document", "1AbCdEfGhIjKlMnOpQ"),
            ("document.name", _STRING, "Document title", "Q3 Planning"),
            (
                "document.mimeType",
                _STRING,
                "MIME type of the document",
                "application/vnd.google-apps.document",
            ),
            ("document.createdTime", _STRING, "Creation time, ISO 8601", "2026-08-27T10:15:00Z"),
            (
                "document.modifiedTime",
                _STRING,
                "Last modification time, ISO 8601",
                "2026-08-27T11:02:00Z",
            ),
            ("event_type", _STRING, "Type of document event", "document.updated"),
        ]
        assert dict(entry.excluded) == {
            "document.owners": mf._OBJECT_LIST,
            "document.lastModifyingUser": mf._NESTED_BLOB,
        }

    def test_notion_factory_builds_the_full_field_set(self) -> None:
        entry = mf._notion(NotionPageCreatedPayload, "Id of the sentinel page")

        assert [(f.name, f.type, f.description, f.example) for f in entry.fields] == [
            ("page_id", _STRING, "Id of the sentinel page", "1f2e3d4c5b6a7890"),
            ("event_id", _STRING, "Unique id of this webhook event", "evt_01H8X"),
            ("event_type", _STRING, "Notion webhook event type", "page.created"),
            ("timestamp", _STRING, "ISO 8601 event timestamp", "2026-08-27T10:15:00Z"),
            ("workspace_id", _STRING, "Workspace the event came from", "ws_9f8e7d"),
            ("workspace_name", _STRING, "Workspace name", "Acme HQ"),
        ]
        assert dict(entry.excluded) == {"data": mf._NESTED_BLOB, "authors": mf._OBJECT_LIST}

    def test_linear_factory_builds_the_full_field_set(self) -> None:
        entry = mf._linear(LinearIssueCreatedPayload, "create")

        assert [(f.name, f.type, f.description, f.example) for f in entry.fields] == [
            ("action", _STRING, "What happened to the resource", "create"),
            ("type", _STRING, "Linear resource type", "Issue"),
            (
                "url",
                _STRING,
                "Link to the resource in Linear",
                "https://linear.app/x/issue/ENG-1",
            ),
        ]
        assert dict(entry.excluded) == {"data": mf._NESTED_BLOB}
