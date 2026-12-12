from datetime import UTC, datetime

from bson import ObjectId
from gaia_db_migration.anonymise import Anonymiser, fake_words
from gaia_db_migration.mapping import closed_paths, reference_paths
from gaia_db_migration.model_policy import collection_models, policy_for
from gaia_db_migration.pii import PiiGuard
from gaia_db_migration.stored_models import ENTRY_ADAPTER, ENTRY_VARIANTS, StoredEntryEnvelope
from pydantic import BaseModel, computed_field
import pytest
from tests.unit.services.conversation import log_helpers

from app.constants.integrations import IntegrationStatus
from app.models.conversation_log_models import ConversationSource, WaitCondition, WaitMet
from app.utils.timezone import ValidTimezone

ENVELOPE = {"_id", *StoredEntryEnvelope.model_fields}
SAMPLES: tuple[BaseModel, ...] = (
    log_helpers.user("e-user").model_copy(update={"surface": ConversationSource.TELEGRAM}),
    log_helpers.stop("e-stop", covers_through=3),
    log_helpers.barge("e-barge", "r1"),
    log_helpers.fired("e-fired"),
    log_helpers.todo_woke("e-woke"),
    log_helpers.notice("e-notice"),
    log_helpers.started("e-started", "t1", 2),
    log_helpers.asked("e-asked", "t1", "ap1"),
    log_helpers.decided("e-decided", "ap1"),
    log_helpers.finished("e-finished", "t1"),
    WaitMet(
        id="e-wait",
        condition=WaitCondition.INTEGRATION_CONNECTED,
        subject_name="Gmail",
        asked_at=datetime(2026, 11, 1, tzinfo=UTC),
    ),
    log_helpers.opened("e-reply"),
    log_helpers.settled("e-settled", ["e-user"], 1),
)


@pytest.fixture(scope="module")
def anonymiser() -> Anonymiser:
    return Anonymiser(guard=PiiGuard(), schema=frozenset(), collection="conversation_entries")


def test_the_samples_cover_every_entry_variant() -> None:
    assert {type(sample) for sample in SAMPLES} == set(ENTRY_VARIANTS)


@pytest.mark.parametrize("entry", SAMPLES, ids=lambda entry: str(entry.model_dump()["kind"]))
def test_an_anonymised_entry_keeps_its_kind_and_validates_as_its_variant(
    entry: BaseModel, anonymiser: Anonymiser
) -> None:
    stored = {
        **entry.model_dump(mode="json"),
        "_id": ObjectId(),
        "conversation_id": "c-1",
        "user_id": "6a857e12040c9ae55b0b805d",
        "seq": 4,
        "at": datetime(2026, 11, 2, tzinfo=UTC),
    }
    policy = policy_for(collection_models()["conversation_entries"])

    anonymised = anonymiser.document(stored, policy)

    parsed = ENTRY_ADAPTER.validate_python(
        {key: value for key, value in anonymised.items() if key not in ENVELOPE}
    )
    assert type(parsed) is type(entry)
    assert anonymised["kind"] == stored["kind"]
    assert anonymised["seq"] == stored["seq"]


class _Linked(BaseModel):
    connected_at: dict[str, datetime]
    nicknames: dict[str, str]


def test_a_maps_values_follow_the_value_type_whatever_the_key(anonymiser: Anonymiser) -> None:
    stored = {
        "connected_at": {"telegram": "2026-11-02T09:00:00+00:00"},
        "nicknames": {"telegram": "Arjun on the phone"},
    }

    anonymised = anonymiser.document(stored, policy_for((_Linked,)))

    assert anonymised["connected_at"] == stored["connected_at"]
    assert anonymised["nicknames"]["telegram"] != "Arjun on the phone"
    _Linked.model_validate(anonymised)


def test_a_reference_keeps_its_id_whatever_the_field_is_called(anonymiser: Anonymiser) -> None:
    """A faked created_by left the snapshot's workflows pointing at no user, so its links went untested."""

    class _Workflow(BaseModel):
        created_by: str | None = None
        note: str | None = None

    stored = {"created_by": "6a9849e5f2c2f0d0e03cf9bd", "note": "6a9849e5f2c2f0d0e03cf9bd"}

    anonymised = anonymiser.document(
        stored, policy_for((_Workflow,), references=frozenset({"created_by"}))
    )

    assert anonymised["created_by"] == stored["created_by"]
    assert anonymised["note"] != stored["note"]


def test_every_spec_reference_reaches_the_anonymiser() -> None:
    assert "created_by" in reference_paths("workflows")
    assert "workflow_id" in reference_paths("workflow_executions")


def test_a_nested_reference_keeps_its_id(anonymiser: Anonymiser) -> None:
    """A faked metadata.workflow_id left all 1,538 workflow conversations pointing at no workflow."""
    prod_keys = frozenset(
        {("conversations", "", "metadata"), ("conversations", "metadata", "workflow_id")}
    )
    conversations = Anonymiser(guard=anonymiser.guard, schema=prod_keys, collection="conversations")
    stored = {"metadata": {"workflow_id": "wf_000119a2ba51"}}
    policy = policy_for(
        collection_models()["conversations"], references=reference_paths("conversations")
    )

    assert conversations.document(stored, policy) == stored


def test_a_value_its_table_closes_to_a_set_keeps_only_as_a_member(anonymiser: Anonymiser) -> None:
    """A str-typed trigger_type was faked to nonsense, so the snapshot's runs said nothing of what fired them."""

    class _Run(BaseModel):
        trigger_type: str
        labels: list[str]

    closed = {"trigger_type": frozenset({"schedule"}), "labels[]": frozenset({"urgent"})}
    stored = {"trigger_type": "schedule", "labels": ["urgent", "Arjun's birthday"]}

    anonymised = anonymiser.document(stored, policy_for((_Run,), closed=closed))
    outside = anonymiser.document(
        {**stored, "trigger_type": "Arjun"}, policy_for((_Run,), closed=closed)
    )

    assert anonymised["trigger_type"] == "schedule"
    assert anonymised["labels"][0] == "urgent"
    assert anonymised["labels"][1] != "Arjun's birthday"
    assert outside["trigger_type"] != "Arjun"


def test_every_table_closed_set_reaches_the_anonymiser() -> None:
    assert {"schedule", "scheduled_todo"} <= closed_paths("workflow_executions")["trigger_type"]


@pytest.mark.parametrize("word", ["Developer", "QA-lead", "SRE2026", "FounderCEO"])
def test_a_one_word_free_text_keeps_the_shape_of_its_characters(
    word: str, anonymiser: Anonymiser
) -> None:
    class _Profile(BaseModel):
        profession: str

    faked = anonymiser.document({"profession": word}, policy_for((_Profile,)))["profession"]

    assert faked != word
    assert [(c.isalpha(), c.isdigit(), c.isupper()) for c in faked] == [
        (c.isalpha(), c.isdigit(), c.isupper()) for c in word
    ]


def test_a_timestamp_held_as_text_stays_a_timestamp(anonymiser: Anonymiser) -> None:
    class _Head(BaseModel):
        createdAt: str | None = None

    stored = {"createdAt": "2026-03-07T09:41:12.334392+00:00"}

    assert anonymiser.document(stored, policy_for((_Head,))) == stored


def test_a_validated_timezone_keeps_its_zone(anonymiser: Anonymiser) -> None:
    class _Run(BaseModel):
        timezone: ValidTimezone
        home_timezone: ValidTimezone | None = None

    stored = {"timezone": "Asia/Kolkata", "home_timezone": "+05:30"}

    assert anonymiser.document(stored, policy_for((_Run,))) == stored


def test_a_stored_copy_of_a_derived_enum_keeps_its_member(anonymiser: Anonymiser) -> None:
    class _Account(BaseModel):
        expired_at: datetime | None = None

        @computed_field  # type: ignore[prop-decorator]  # pydantic's computed_field over @property trips mypy's prop-decorator check
        @property
        def status(self) -> IntegrationStatus:
            return IntegrationStatus.CONNECTED

    stored = {"status": "connected"}

    assert anonymiser.document(stored, policy_for((_Account,))) == stored


@pytest.mark.parametrize("length", range(1, 120))
def test_faked_words_never_end_on_whitespace_a_one_line_validator_would_strip(length: int) -> None:
    faked = fake_words(f"seed-{length}".encode(), length)

    assert len(faked) == length
    assert faked == " ".join(faked.split())


def test_a_platform_integration_id_the_code_defines_is_kept(anonymiser: Anonymiser) -> None:
    """integration_id "gmail" names code, not a person; faking it leaves no gmail user to test."""

    class _Record(BaseModel):
        integration_id: str

    stored = {"integration_id": "gmail"}

    assert anonymiser.document(stored, policy_for((_Record,))) == stored
