from datetime import UTC, datetime

from bson import ObjectId
from gaia_db_migration.mapping.conversations import ENTRY_SPEC
from gaia_db_migration.spec import Quarantined
import pytest
from tests.unit.services.conversation import log_helpers


def _stored(**extra: object) -> dict[str, object]:
    return {
        **log_helpers.opened("e-reply").model_dump(mode="json"),
        "_id": ObjectId(),
        "conversation_id": "c-1",
        "user_id": "6a857e12040c9ae55b0b805d",
        "seq": 4,
        "at": datetime(2026, 11, 2, tzinfo=UTC),
        **extra,
    }


@pytest.mark.parametrize("dropped", [True, False])
def test_an_entry_whose_outputs_retention_cleared_keeps_the_marker(dropped: bool) -> None:
    document = _stored(outputs_dropped=dropped)

    (row,) = ENTRY_SPEC.move(document).rows["conversation_entries"]

    assert row["outputs_dropped"] is dropped
    _, expected = ENTRY_SPEC.expect(document)
    _, unmarked = ENTRY_SPEC.expect(_stored(_id=document["_id"], outputs_dropped=not dropped))
    assert expected != unmarked


def test_an_entry_the_model_refuses_is_quarantined_naming_the_field() -> None:
    with pytest.raises(Quarantined, match=r"entry\.reply\.surprise: extra_forbidden"):
        ENTRY_SPEC.move(_stored(surprise=1))
