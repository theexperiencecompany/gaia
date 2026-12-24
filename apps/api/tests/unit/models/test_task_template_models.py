"""What a template on Explore may be."""

from pydantic import ValidationError
import pytest

from app.models.task_template_models import TaskTemplateDocument

MADE = {"id": "t", "title": "Morning mail", "body": "Sum up my inbox"}


def test_only_a_template_of_gaias_own_is_featured() -> None:
    assert TaskTemplateDocument.model_validate({**MADE, "is_featured": True}).is_featured
    assert not TaskTemplateDocument.model_validate({**MADE, "user_id": "u"}).is_featured
    with pytest.raises(ValidationError, match=", only GAIA's own template is featured \\["):
        TaskTemplateDocument.model_validate({**MADE, "user_id": "u", "is_featured": True})
