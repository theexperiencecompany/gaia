"""Every field and column that holds a timezone is refused at the boundary when the zone is unknown."""

from __future__ import annotations

from collections.abc import Iterator
import importlib
import inspect
import pkgutil
import re
from typing import Annotated, get_args, get_origin

from pydantic import BaseModel
from pydantic.fields import FieldInfo
from sqlalchemy import Text

from app import models
from app.models.workflow_models import TriggerConfig
from app.utils.timezone import ValidTimezone
from tests.meta.schema_models import columns, repository_classes

_TIMEZONE_NAME = re.compile(r"timezone|(^|_)tz$")
_VALIDATOR = get_args(ValidTimezone)[1]
#: A timezone column no repository document field names directly, and the model field it stores.
_STORED_FROM: dict[str, tuple[type[BaseModel], str]] = {
    "workflows.trigger_timezone": (TriggerConfig, "timezone"),
}


def _carries_validator(annotation: object) -> bool:
    if get_origin(annotation) is Annotated:
        return _VALIDATOR in get_args(annotation)[1:] or _carries_validator(get_args(annotation)[0])
    return any(_carries_validator(arg) for arg in get_args(annotation))


def _holds_text(annotation: object) -> bool:
    return annotation is str or any(_holds_text(arg) for arg in get_args(annotation))


def _is_valid_timezone(field: FieldInfo) -> bool:
    return _VALIDATOR in field.metadata or _carries_validator(field.annotation)


def _models() -> Iterator[type[BaseModel]]:
    for module in pkgutil.walk_packages(models.__path__, f"{models.__name__}."):
        loaded = importlib.import_module(module.name)
        for _, value in inspect.getmembers(loaded, inspect.isclass):
            if issubclass(value, BaseModel) and value.__module__ == loaded.__name__:
                yield value


def test_a_model_field_named_for_a_timezone_is_a_valid_timezone() -> None:
    unvalidated = sorted(
        f"{model.__module__}.{model.__name__}.{name}"
        for model in _models()
        for name, field in model.model_fields.items()
        if _TIMEZONE_NAME.search(name)
        and _holds_text(field.annotation)
        and not _is_valid_timezone(field)
    )
    assert unvalidated == []


def test_a_text_column_named_for_a_timezone_is_written_from_a_valid_timezone() -> None:
    fields = {
        f"{repository._table.name}.{name}": field
        for repository in repository_classes()
        for name, field in repository.document_model.model_fields.items()
        if name in repository._columns
    }
    fields |= {column: model.model_fields[name] for column, (model, name) in _STORED_FROM.items()}
    unvalidated = sorted(
        f"{table.name}.{column.name}"
        for table, column in columns()
        if isinstance(column.type, Text)
        and _TIMEZONE_NAME.search(column.name)
        and not (
            (field := fields.get(f"{table.name}.{column.name}")) is not None
            and _is_valid_timezone(field)
        )
    )
    assert unvalidated == []


def test_the_guard_sees_an_unvalidated_timezone_field() -> None:
    class Unvalidated(BaseModel):
        timezone: str | None = None

    class Validated(BaseModel):
        timezone: ValidTimezone | None = None
        user_tz: ValidTimezone
        timezone_offset_seconds: int | None = None

    assert not _is_valid_timezone(Unvalidated.model_fields["timezone"])
    assert all(
        _is_valid_timezone(field) or not _holds_text(field.annotation)
        for field in Validated.model_fields.values()
    )
