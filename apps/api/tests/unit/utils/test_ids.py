"""An id made from a fact: the same fact always gets the same one."""

from datetime import UTC, datetime, timedelta

from shared.py.ids import is_object_id, object_id_from

AT = datetime(2026, 11, 14, 12, 0, 5, tzinfo=UTC)


def test_a_fact_has_one_id_that_carries_when_it_happened() -> None:
    made = object_id_from("n1", AT)

    assert made == object_id_from("n1", AT + timedelta(milliseconds=900))
    assert is_object_id(made)
    assert datetime.fromtimestamp(int(made[:8], 16), UTC) == AT


def test_two_facts_of_one_second_have_two_ids() -> None:
    assert object_id_from("n1", AT) != object_id_from("n2", AT)
