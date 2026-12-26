"""The conversation screen: the ordered items every client renders, projected from the log by the server."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from app.models.conversation_frame_models import RetractFrame, StateFrame
from app.models.conversation_log_models import ApprovalRequested, NoticeLink, UserMessage
from app.models.message_models import SelectedWorkflowData
from app.models.notice_models import NoticeAnswer
from app.models.stream_events import ApprovalRequestEntry
from app.models.todo_wake_models import TodoRunWake
from shared.py import conversation_wire as wire
from shared.py.conversation_wire import (
    ConversationUpdatedFrame,
    ImageData,
    ReplyDeltaFrame,
    ReplyItem,
    ScreenItemBase,
    ScreenItemKind,
    ScreenPatchFrame,
    ToolDataEntry,
    ToolTimeline,
)


class WorkStatus(StrEnum):
    """Where a piece of work stands: live, or how it ended."""

    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    LOST = "lost"


class UserItem(ScreenItemBase):
    """A message the user sent, with GAIA's reaction to it."""

    kind: Literal[ScreenItemKind.USER] = ScreenItemKind.USER
    message: UserMessage


class WorkItem(ScreenItemBase):
    """One piece of work from its hand-off to its result, with every task handed to it."""

    kind: Literal[ScreenItemKind.WORK] = ScreenItemKind.WORK
    task_id: str
    status: WorkStatus
    # The approvals the work waits on, oldest first; empty once it ends.
    asking: tuple[ApprovalRequested, ...]
    # The log position of the newest approval in asking (0 when none): a follow after it has seen it asked.
    asked_seq: int = Field(ge=0)
    # Every approval the work asked for, as its card shows now: pending, or how it ended.
    approvals: tuple[ApprovalRequestEntry, ...]
    handoff: ToolDataEntry | None
    # The cards timeline folds: the server's own read, never serialized.
    tool_data: tuple[ToolDataEntry, ...] = Field(default=(), exclude=True)
    # The hand-off's card and the work's cards, as the thread shows them.
    timeline: ToolTimeline
    image: ImageData | None
    # The user message a retry of this work sends again; None when it answers none.
    retry_target: str | None


class NoticeItem(ScreenItemBase):
    """A proactive message delivered outside a reply."""

    kind: Literal[ScreenItemKind.NOTICE] = ScreenItemKind.NOTICE
    bubbles: tuple[str, ...]
    # The cards timeline folds: the server's own read, never serialized.
    tool_data: tuple[ToolDataEntry, ...] = Field(default=(), exclude=True)
    timeline: ToolTimeline
    follow_up_actions: tuple[str, ...]
    # Shown as a photo on a chat platform, captioned with the first bubble.
    image_url: str | None
    # Buttons under the text: inline buttons on a chat app, the bare URL where it has none.
    links: tuple[NoticeLink, ...] = ()
    # Buttons that answer what the text asks, where the chat app has buttons.
    answers: tuple[NoticeAnswer, ...] = ()


class WorkflowFiredItem(ScreenItemBase):
    """The task card that started a run; the run's reply is its own item."""

    kind: Literal[ScreenItemKind.WORKFLOW_FIRED] = ScreenItemKind.WORKFLOW_FIRED
    workflow: SelectedWorkflowData


class TodoWokeItem(ScreenItemBase):
    """What woke a task's run; its write-up is its own item."""

    kind: Literal[ScreenItemKind.TODO_WOKE] = ScreenItemKind.TODO_WOKE
    wake: TodoRunWake


ScreenItem = Annotated[
    UserItem | ReplyItem | WorkItem | NoticeItem | WorkflowFiredItem | TodoWokeItem,
    Field(discriminator="kind"),
]

#: The items whose text search reads and a pin marks.
TextItem = Annotated[UserItem | ReplyItem | NoticeItem, Field(discriminator="kind")]


class ScreenFrame(wire.ScreenFrame[ScreenItem]):
    """The screen a connection opens on: its newest page, or only what is new or changed since the client's after."""


class ScreenInsertFrame(wire.ScreenInsertFrame[ScreenItem]):
    """An item became visible; its seq is its position, before every item with a higher one."""


class ScreenUpdateFrame(wire.ScreenUpdateFrame[ScreenItem]):
    """An item already shown changed in place; it keeps its position."""


ScreenPatch = ScreenInsertFrame | ScreenUpdateFrame

# What a client receives: the screen, its patches, and the deltas of the reply still being written.
ScreenStreamFrame = Annotated[
    ScreenFrame
    | ScreenInsertFrame
    | ScreenUpdateFrame
    | ScreenPatchFrame
    | ReplyDeltaFrame
    | RetractFrame
    | StateFrame
    | ConversationUpdatedFrame,
    Field(discriminator="kind"),
]
