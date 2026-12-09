"""The stored release step: a step is named, and nothing about an applied one can change."""

from pydantic import ValidationError
import pytest

from app.models.release_models import DeployStepDocument, DeployStepUpdate


def test_a_step_with_a_blank_name_is_refused() -> None:
    with pytest.raises(ValidationError):
        DeployStepDocument(name="")


def test_a_step_keeps_its_name() -> None:
    assert DeployStepDocument(name="backfill_x").name == "backfill_x"


def test_no_field_of_an_applied_step_is_settable() -> None:
    with pytest.raises(ValidationError):
        DeployStepUpdate.model_validate({"name": "renamed"})
