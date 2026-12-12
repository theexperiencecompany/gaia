"""Observed-shape learning — structure in, structure stored, values never."""

from datetime import UTC, datetime
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.execute import TOOL_SHAPE_MAX_KEYS_PER_OBJECT
from app.constants.log_tags import LogTag
from app.services import tool_shape_service
from app.services.tool_shape_service import record_observed_shape

REPO = "app.services.tool_shape_service.tool_shapes_repository"
#: A catalog tool: its shape is shared by every user.
CATALOG = None


def _repo(existing_schema: dict | None = None) -> MagicMock:
    repo = MagicMock()
    doc = None
    if existing_schema is not None:
        doc = MagicMock()
        doc.output_schema = existing_schema
    repo.get_shape = AsyncMock(return_value=doc)
    repo.record = AsyncMock()
    return repo


@pytest.mark.unit
class TestRecordObservedShape:
    async def test_structure_is_stored_and_values_are_not(self) -> None:
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape(
                "GMAIL_FETCH_EMAILS",
                {"data": {"messages": [{"id": "msg_8842", "subject": "salary review"}]}},
                integration_id=CATALOG,
            )
        (integration_id, tool_name, schema), _ = repo.record.await_args
        assert (integration_id, tool_name) == (CATALOG, "GMAIL_FETCH_EMAILS")
        items = schema["properties"]["data"]["properties"]["messages"]["items"]
        assert items["properties"]["id"] == {"type": "string"}
        # No value from the real response may reach the store.
        assert "msg_8842" not in str(schema)
        assert "salary review" not in str(schema)

    async def test_an_mcp_tools_record_lands_under_its_integration(self) -> None:
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape("MY_CRM_LOOKUP", {"hit": True}, integration_id="crm-123")
        repo.get_shape.assert_awaited_once_with("crm-123", "MY_CRM_LOOKUP")
        (integration_id, _, _), _ = repo.record.await_args
        assert integration_id == "crm-123"

    async def test_new_observation_merges_with_the_stored_schema(self) -> None:
        stored = {
            "type": "object",
            "properties": {"a": {"type": "string"}},
            "required": ["a"],
        }
        repo = _repo(existing_schema=stored)
        with patch(REPO, repo):
            await record_observed_shape("T", {"b": 1}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        assert set(schema["properties"]) == {"a", "b"}
        # "a" was absent this time, so it is no longer required.
        assert schema.get("required", []) == []

    async def test_arrays_are_sampled_not_walked_wholesale(self) -> None:
        repo = _repo()
        # A field appearing only past the sample window must not reach the
        # schema — that is what proves the array was sampled, not walked.
        items: list[dict] = [{"i": n} for n in range(400)]
        items.append({"i": 400, "beyond_sample": "x"})
        with patch(REPO, repo):
            await record_observed_shape("T", {"items": items}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        item_props = schema["properties"]["items"]["items"]["properties"]
        assert "i" in item_props
        assert "beyond_sample" not in item_props

    async def test_a_wide_dict_is_treated_as_a_map_not_a_record(self) -> None:
        repo = _repo()
        wide = {f"k{n}": {"count": n} for n in range(40)}
        with patch(REPO, repo):
            await record_observed_shape("T", {"per_key": wide}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        assert "k0" not in str(schema)
        per_key = schema["properties"]["per_key"]
        # The keys are data and never stored — but the value shape is: a map is
        # modeled as additionalProperties, not as an opaque object.
        assert "properties" not in per_key
        assert per_key["additionalProperties"]["properties"]["count"] == {"type": "integer"}

    @pytest.mark.parametrize(
        "leaky_key",
        [
            "user@example.com",
            "4155551234567",
            "a3f1c2d4-9b8e-4f01-aaaa-bbbbccccdddd",
            "x" * 70,
            # A user-authored label. The denylist this replaced matched only emails,
            # digit runs, UUIDs and overlong strings, so a Notion property or Sheets
            # tab name became a GLOBAL schema property rendered back to every user.
            "Sarah Chen - comp review",
            "Q3 spend / EMEA",
            "客戶名單",
        ],
        ids=["email", "digits", "uuid", "overlong", "person_label", "path_label", "non_ascii"],
    )
    async def test_a_value_looking_key_collapses_its_dict_to_a_map(self, leaky_key: str) -> None:
        # The wide-dict threshold alone would miss a small dict keyed by data;
        # the key pattern guard is what keeps PII out of schema property names.
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape(
                "T", {"per_user": {leaky_key: {"n": 1}}}, integration_id=CATALOG
            )
        (_, _, schema), _ = repo.record.await_args
        assert leaky_key not in str(schema)
        per_user = schema["properties"]["per_user"]
        assert "properties" not in per_user
        assert per_user["additionalProperties"]["properties"]["n"] == {"type": "integer"}

    async def test_a_record_whose_fields_share_a_shape_keeps_its_field_names(self) -> None:
        """Value homogeneity is NOT a map signal: {sender, recipient} and {billing_address, shipping_address} are records whose fields share a shape, and collapsing them would discard real field names permanently."""
        repo = _repo()
        response = {
            "sender": {"name": "a", "email": "a@x.com"},
            "recipient": {"name": "b", "email": "b@x.com"},
        }
        with patch(REPO, repo):
            await record_observed_shape("T", response, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        assert set(schema["properties"]) == {"sender", "recipient"}
        assert "additionalProperties" not in schema

    async def test_map_values_across_entries_union_optional_fields(self) -> None:
        """A map's value shape is sampled across entries, not read off the first: an optional field or a differing type in a later entry must survive."""
        repo = _repo()
        per_user = {
            "alice@example.com": {"name": "A"},
            "bob@example.com": {"name": "B", "email": "b@example.com"},
        }
        with patch(REPO, repo):
            await record_observed_shape("T", {"per_user": per_user}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        value_shape = schema["properties"]["per_user"]["additionalProperties"]
        assert set(value_shape["properties"]) == {"name", "email"}
        # name is in both entries (required); email only in one (optional).
        assert value_shape.get("required", []) == ["name"]

    async def test_a_stored_map_shape_round_trips_through_the_next_merge(self) -> None:
        """AdditionalProperties must survive re-merging: the stored form re-enters genson's dialect, unions with the new observation's value shape, and comes back out as additionalProperties — never as literal properties."""
        stored = {
            "type": "object",
            "properties": {
                "per_user": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "object",
                        "properties": {"n": {"type": "integer"}},
                        "required": ["n"],
                    },
                }
            },
        }
        repo = _repo(existing_schema=stored)
        with patch(REPO, repo):
            await record_observed_shape(
                "T", {"per_user": {"bob@x.com": {"n": 2, "flag": True}}}, integration_id=CATALOG
            )
        (_, _, schema), _ = repo.record.await_args
        assert "bob@x.com" not in str(schema)
        per_user = schema["properties"]["per_user"]
        assert "properties" not in per_user
        assert set(per_user["additionalProperties"]["properties"]) == {"n", "flag"}

    @pytest.mark.parametrize(
        "field_name",
        ["message_id", "threadId", "content-type", "data.items", "$ref", "_internal"],
    )
    async def test_a_real_provider_field_name_still_becomes_a_property(
        self, field_name: str
    ) -> None:
        """The allowlist must not collapse the shapes the feature exists to learn: provider field names are identifier-shaped in every casing convention."""
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape("T", {"record": {field_name: "v"}}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        assert field_name in schema["properties"]["record"]["properties"]

    async def test_an_oversized_schema_keeps_the_stored_one(self) -> None:
        repo = _repo()
        # Per-section field names differ so this stays a (huge) record — a
        # repeated shape would rightly collapse to a small map schema instead.
        wide = {f"section_{n}": {f"field_{n}_{m}": "x" for m in range(20)} for n in range(400)}
        with (
            patch(REPO, repo),
            patch.object(tool_shape_service, "TOOL_SHAPE_MAX_KEYS_PER_OBJECT", 10_000),
            patch.object(tool_shape_service, "TOOL_SHAPE_MAX_CHARS", 500),
        ):
            await record_observed_shape("T", wide, integration_id=CATALOG)
        repo.record.assert_not_awaited()

    async def test_a_non_dict_output_records_nothing(self) -> None:
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape("T", "plain text result", integration_id=CATALOG)
        repo.get_shape.assert_not_awaited()
        repo.record.assert_not_awaited()

    async def test_the_stored_shape_carries_no_schema_dialect_marker(self) -> None:
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape("T", {"a": 1}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        assert schema == {
            "type": "object",
            "properties": {"a": {"type": "integer"}},
            "required": ["a"],
        }

    async def test_a_shape_exactly_at_the_size_cap_is_still_stored(self) -> None:
        exact = len(
            json.dumps(
                {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}
            )
        )
        repo = _repo()
        with patch(REPO, repo), patch.object(tool_shape_service, "TOOL_SHAPE_MAX_CHARS", exact):
            await record_observed_shape("T", {"a": 1}, integration_id=CATALOG)
        repo.record.assert_awaited_once()

    async def test_an_oversized_shape_is_reported_for_its_tool(self) -> None:
        repo = _repo()
        with (
            patch(REPO, repo),
            patch.object(tool_shape_service, "TOOL_SHAPE_MAX_CHARS", 10),
            patch.object(tool_shape_service, "log") as mock_log,
        ):
            await record_observed_shape("GMAIL_FETCH_EMAILS", {"a": 1}, integration_id=CATALOG)
        mock_log.warning.assert_called_once_with(
            f"{LogTag.TOOL} observed shape exceeds the size cap; keeping the stored one",
            tool_name="GMAIL_FETCH_EMAILS",
        )

    async def test_a_dict_exactly_at_the_key_limit_stays_a_record(self) -> None:
        record = {f"field_{n}": n for n in range(TOOL_SHAPE_MAX_KEYS_PER_OBJECT)}
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape("T", {"record": record}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        assert set(schema["properties"]["record"]["properties"]) == set(record)

    async def test_a_map_node_keeps_no_required_list_for_its_data_keys(self) -> None:
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape(
                "T", {"per_user": {"a@x.com": {"n": 1}}}, integration_id=CATALOG
            )
        (_, _, schema), _ = repo.record.await_args
        assert set(schema["properties"]["per_user"]) == {"type", "additionalProperties"}

    async def test_named_fields_beside_a_map_keep_their_required_list(self) -> None:
        stored = {
            "type": "object",
            "properties": {"total": {"type": "integer"}},
            "required": ["total"],
            "additionalProperties": {"type": "integer"},
        }
        repo = _repo(existing_schema=stored)
        with patch(REPO, repo):
            await record_observed_shape("T", {"total": 3}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        assert schema["required"] == ["total"]
        assert schema["additionalProperties"] == {"type": "integer"}

    async def test_a_stored_map_value_shape_unions_with_the_next_observation(self) -> None:
        stored = {
            "type": "object",
            "properties": {
                "per_user": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "object",
                        "properties": {"n": {"type": "integer"}},
                        "required": ["n"],
                    },
                }
            },
        }
        repo = _repo(existing_schema=stored)
        with patch(REPO, repo):
            await record_observed_shape(
                "T", {"per_user": {"bob@x.com": {"flag": True}}}, integration_id=CATALOG
            )
        (_, _, schema), _ = repo.record.await_args
        value_shape = schema["properties"]["per_user"]["additionalProperties"]
        assert set(value_shape["properties"]) == {"n", "flag"}
        assert "required" not in value_shape

    async def test_a_map_nested_in_a_union_round_trips_through_the_next_merge(self) -> None:
        stored = {
            "type": "object",
            "properties": {
                "per_user": {
                    "anyOf": [
                        {"type": "string"},
                        {
                            "type": "object",
                            "additionalProperties": {
                                "type": "object",
                                "properties": {"n": {"type": "integer"}},
                            },
                        },
                    ]
                }
            },
        }
        repo = _repo(existing_schema=stored)
        with patch(REPO, repo):
            await record_observed_shape(
                "T", {"per_user": {"bob@x.com": {"flag": True}}}, integration_id=CATALOG
            )
        (_, _, schema), _ = repo.record.await_args
        assert "*" not in json.dumps(schema)
        branches = schema["properties"]["per_user"]["anyOf"]
        map_branch = next(b for b in branches if b.get("type") == "object")
        assert set(map_branch["additionalProperties"]["properties"]) == {"n", "flag"}

    async def test_non_json_scalars_become_string_typed_not_errors(self) -> None:
        repo = _repo()
        with patch(REPO, repo):
            await record_observed_shape("T", {"ts": datetime.now(UTC)}, integration_id=CATALOG)
        (_, _, schema), _ = repo.record.await_args
        assert schema["properties"]["ts"] == {"type": "string"}
