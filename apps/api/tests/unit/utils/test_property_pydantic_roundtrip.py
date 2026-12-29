"""Property-based round-trip tests for Pydantic schemas.

Every property states a serialization invariant and lets Hypothesis hunt for
a counterexample:

- model_dump() -> model_validate() must be lossless for any valid model.
- The wire path (model_dump_json with aliases) must round-trip through
  model_validate_json without losing or mis-mapping fields.
- Datetimes must stay tz-aware and UTC-equivalent through both paths.

If a field gained a serialization alias that collides, a default_factory got
dropped, or a datetime lost its timezone, one of these properties fails.
"""

from datetime import UTC, timedelta
from typing import Any

from hypothesis import given, settings, strategies as st

from app.models.user_instructions_models import InstructionsEditor, InstructionsResponse

UTC_OFFSET_ZERO = timedelta(0)


def _is_aware_utc(dt: Any) -> bool:
    return dt.tzinfo is not None and dt.utcoffset() == UTC_OFFSET_ZERO


# ---------------------------------------------------------------------------
# InstructionsResponse: wire round-trip (the editor's revision guard reads it)
# ---------------------------------------------------------------------------

INSTRUCTIONS_WIRE_FIELDS = {"scope", "content", "revision", "updated_by", "updated_at"}


class TestInstructionsResponseRoundTrip:
    @settings(deadline=None)
    @given(
        scope=st.text(min_size=1, max_size=50),
        content=st.text(max_size=8000),
        revision=st.integers(min_value=0),
        updated_by=st.one_of(st.none(), st.sampled_from(list(InstructionsEditor))),
        updated_at=st.one_of(st.none(), st.datetimes(timezones=st.just(UTC))),
    )
    def test_wire_dump_validates_back_to_equal_model(
        self,
        scope: str,
        content: str,
        revision: int,
        updated_by: InstructionsEditor | None,
        updated_at: Any,
    ) -> None:
        model = InstructionsResponse(
            scope=scope,
            content=content,
            revision=revision,
            updated_by=updated_by,
            updated_at=updated_at,
        )
        wire = model.model_dump(by_alias=True)
        assert set(wire) == INSTRUCTIONS_WIRE_FIELDS
        assert InstructionsResponse.model_validate(wire) == model
        # A JSON wire round-trip must preserve the instant and its zone.
        json_restored = InstructionsResponse.model_validate_json(
            model.model_dump_json(by_alias=True)
        )
        assert json_restored == model
        if updated_at is not None:
            assert json_restored.updated_at is not None
            assert json_restored.updated_at == updated_at
            assert _is_aware_utc(json_restored.updated_at)
