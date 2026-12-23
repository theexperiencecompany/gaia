"""typed_sql only changes what the type checker reads."""

from sqlalchemy import func

from app.db.typed_sql import typed_sql


def test_the_expression_is_the_same_object() -> None:
    expression = func.count()

    assert typed_sql(expression) is expression
