"""The workflow cards' payloads: a draft the user confirms, and a workflow created without one."""

from app.constants.workflows import WorkflowDelivery
from app.models.trigger_gate_models import GateCondition
from app.models.workflow_models import TriggerType
from app.schemas.common import ResponseModel
from app.utils.timezone import ValidTimezone


class WorkflowDraftData(ResponseModel):
    """A workflow_draft card from before drafts were asked as approvals; kept so old chats still render."""

    suggested_title: str
    suggested_description: str
    prompt: str
    trigger_type: TriggerType
    trigger_slug: str | None
    integration_ids: list[str]
    cron_expression: str | None
    runs_only_when: GateCondition | None
    direct_create: bool
    delivery: WorkflowDelivery


class WorkflowCreatedTriggerConfig(ResponseModel):
    """The trigger the created workflow runs on."""

    type: TriggerType
    cron_expression: str | None
    trigger_name: str | None
    timezone: ValidTimezone | None


class WorkflowCreatedData(ResponseModel):
    """The workflow_created card: a workflow created directly, with no draft to confirm."""

    id: str
    title: str
    description: str
    trigger_config: WorkflowCreatedTriggerConfig
    integration_ids: list[str]
    activated: bool
