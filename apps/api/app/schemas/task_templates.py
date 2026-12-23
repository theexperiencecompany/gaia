"""Task templates as Explore, a template's own page and an app's page read them."""

from datetime import datetime

from pydantic import Field

from app.constants.tasks import TaskDelivery, TriggerKind
from app.models.task_template_models import TemplateAuthor
from app.schemas.common import ResponseModel


class TemplateApp(ResponseModel):
    """An app a copy will use."""

    id: str
    name: str


class TemplateTrigger(ResponseModel):
    """What starts a copy: its kind, with the repeat or the event."""

    kind: TriggerKind
    cron: str | None = None
    trigger_name: str | None = None


class TaskTemplateResponse(ResponseModel):
    """A template: what it does, when it runs, what it needs and who made it."""

    id: str
    slug: str
    title: str
    summary: str
    body: str = Field(description="What GAIA does each time, which a copy starts with")
    icon: str | None = None
    icon_color: str | None = None
    trigger: TemplateTrigger | None = None
    delivery: TaskDelivery
    categories: list[str]
    is_featured: bool = Field(description="Made by GAIA")
    apps: list[TemplateApp]
    author: TemplateAuthor | None = Field(default=None, description="Null when it is GAIA's own")
    published_at: datetime


class TaskTemplateListResponse(ResponseModel):
    """A page of templates and how many there are in all."""

    templates: list[TaskTemplateResponse]
    total: int
