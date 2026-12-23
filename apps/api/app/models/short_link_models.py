"""Short-link models (heygaia.link/<slug>).

A short link is a high-entropy, globally unique slug pointing at exactly one
artifact. Its access level says who may open it: anyone (public, unlisted) or
only its owner. It stays open until the owner
revokes or rotates it, it expires, or GAIA takes it down.

What a link serves is never the stored document. Each target type has a public
view model below — the only shape the resolver returns — carrying what a
recipient should see and nothing else: no ids, no thread ids, no addresses, no
raw canvas.
"""

import base64
from dataclasses import dataclass
import datetime as dt
from datetime import UTC, datetime
from enum import StrEnum
import hashlib
from typing import Annotated, ClassVar, Literal, Self, get_args

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)

from app.constants.briefing import BriefingKind
from app.models.document_models import OwnedDocument, StoredDocument
from app.models.field_types import Int64, NonBlankStr
from app.models.message_models import SafePathId
from app.models.openui_artifact_models import ArtifactKind
from app.models.workflow_execution_models import WorkflowExecutionStatus
from app.schemas.common import ResponseModel
from app.schemas.errors import ErrorEnvelope


class ShortLinkTargetType(StrEnum):
    """Every kind of artifact a heygaia.link can point at."""

    TODO_DELIVERABLE = "todo_deliverable"
    BRIEFING = "briefing"
    WORKSPACE_FILE = "workspace_file"
    WORKFLOW_RUN = "workflow_run"
    OPENUI_ARTIFACT = "openui_artifact"


RecordTargetType = Literal[
    ShortLinkTargetType.TODO_DELIVERABLE,
    ShortLinkTargetType.BRIEFING,
    ShortLinkTargetType.WORKFLOW_RUN,
    ShortLinkTargetType.OPENUI_ARTIFACT,
]

WorkspaceFileTargetType = Literal[ShortLinkTargetType.WORKSPACE_FILE]


class RecordTarget(BaseModel):
    """A target that is one of the owner's stored records (a todo, brief, workflow run or artifact), by id."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: The target types this reference takes, read off the Literal its type field declares.
    TYPES: ClassVar[frozenset[ShortLinkTargetType]] = frozenset(get_args(RecordTargetType))

    type: RecordTargetType
    id: str = Field(min_length=1)


class WorkspaceFileTarget(BaseModel):
    """A file GAIA wrote in one conversation's workspace, by its path under the workspace's files."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    TYPES: ClassVar[frozenset[ShortLinkTargetType]] = frozenset(get_args(WorkspaceFileTargetType))

    type: WorkspaceFileTargetType
    conversation_id: SafePathId
    path: str = Field(min_length=1)


#: One of the owner's things a link points at, told apart by its type.
LinkTarget = Annotated[RecordTarget | WorkspaceFileTarget, Field(discriminator="type")]


#: 10 base32 characters (50 bits) of the target's hash: unique per owner, short enough to copy whole.
SHORT_ID_LENGTH = 10
LINK_TARGET_ADAPTER: TypeAdapter[LinkTarget] = TypeAdapter(LinkTarget)


def target_short_id(target: LinkTarget) -> str:
    """Return the id a placeholder stands for a target by: the same for a target every time."""
    digest = hashlib.sha256(LINK_TARGET_ADAPTER.dump_json(target)).digest()
    return base64.b32encode(digest).decode().lower()[:SHORT_ID_LENGTH]


class DeletedTarget(BaseModel):
    """What a link points at once its owner deleted the target: its kind, the key cleared."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: ShortLinkTargetType
    #: A deleted chat's file keeps its path; only the chat's key is cleared.
    path: str | None = None

    @model_validator(mode="after")
    def _only_a_workspace_file_keeps_a_path(self) -> "DeletedTarget":
        if self.path is not None and self.type is not ShortLinkTargetType.WORKSPACE_FILE:
            raise ValueError("only a workspace file keeps a path")
        return self


class LinkViewerKind(StrEnum):
    """Who opened a link, as far as counting opens is concerned."""

    OWNER = "owner"
    UNFURL_BOT = "unfurl_bot"
    RECIPIENT = "recipient"


class LinkAccess(StrEnum):
    """Who a link opens for."""

    # Anyone; previews show the content and search engines may index it.
    PUBLIC = "public"
    # Anyone holding the URL; never indexed.
    UNLISTED = "unlisted"
    # Only the owner, signed in.
    OWNER = "owner"


class RevokeReason(StrEnum):
    """Why a link stopped opening."""

    OWNER = "owner"
    ROTATED = "rotated"
    EXPIRED = "expired"
    TAKEDOWN = "takedown"
    TARGET_DELETED = "target_deleted"
    # The owner was removed from this GAIA (offboarding): every link they made dies with the account.
    ACCOUNT_REMOVED = "account_removed"


class LinkState(StrEnum):
    """Where a link stands now: read from its stored fields and the clock by access.link_state alone."""

    LIVE = "live"
    #: Reports suspended it; an admin may restore it.
    SUSPENDED = "suspended"
    #: Past its expires_at, whether or not a read has revoked it yet.
    EXPIRED = "expired"
    STOPPED = "stopped"
    ROTATED = "rotated"
    TAKEN_DOWN = "taken_down"
    TARGET_DELETED = "target_deleted"
    ACCOUNT_REMOVED = "account_removed"


class LinkDenial(StrEnum):
    """Why a link did not open; each is one ErrorEnvelope code and one page the viewer sees."""

    NOT_FOUND = "link_not_found"
    REVOKED = "link_revoked"
    EXPIRED = "link_expired"
    REMOVED = "link_removed"
    TARGET_DELETED = "link_target_deleted"
    SIGN_IN_REQUIRED = "link_sign_in_required"
    FORBIDDEN = "link_forbidden"


class RenderMode(StrEnum):
    """How a snapshot's bytes are shown, which fixes the headers the content origin serves them with."""

    FRAME_ACTIVE = "frame_active"
    IMAGE = "image"
    IMAGE_SVG = "image_svg"
    PDF = "pdf"
    TEXT = "text"
    MEDIA = "media"
    DOWNLOAD = "download"


class PublishRejection(StrEnum):
    """Why a file's bytes were not published; the link then shows only the file's name and size."""

    TOO_LARGE = "too_large"
    QUOTA = "quota"


class ContentRestriction(StrEnum):
    """What narrowed who a published file's bytes may be served to."""

    # An installer or script: its owner only.
    EXECUTABLE = "executable"
    # HTML that looks like it asks for a password or a card: its owner only.
    CREDENTIAL_FORM = "credential_form"
    # HTML from an owner GAIA has taken links down for before: its owner only.
    REPEAT_TAKEDOWNS = "repeat_takedowns"


class ReportReason(StrEnum):
    PHISHING = "phishing"
    MALWARE = "malware"
    HARASSMENT = "harassment"
    ILLEGAL = "illegal"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class LinkViewer:
    """Whoever opened a link: their session user (None when signed out), address and browser."""

    user_id: str | None
    ip: str
    user_agent: str
    #: The account's email as the viewer sees it on a FORBIDDEN page.
    signed_in_as: str | None = None


class LinkSnapshot(BaseModel):
    """The file a link serves, pinned when it was published; resolution never reads the live file.

    content_id names the immutable bytes in the link-content store and is None
    when they were not published (rejected says why); the link then shows the
    name and size only. max_access is the widest level the bytes may be served
    at (restricted_by says what narrowed it). Several links may pin one
    content_id after a rotation.
    """

    model_config = ConfigDict(extra="ignore")

    filename: str
    mime: str
    size_bytes: Int64
    render: RenderMode
    content_id: str | None = None
    #: sha256 of the bytes, so republishing an unchanged file is skipped.
    digest: str | None = None
    has_thumbnail: bool = False
    rejected: PublishRejection | None = None
    max_access: LinkAccess = LinkAccess.PUBLIC
    restricted_by: ContentRestriction | None = None
    published_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ShortLink(OwnedDocument):
    """A capability URL as stored in the ``short_links`` collection. Doubles as
    the repository's document model (``ShortLinksRepository`` in
    ``app/db/repositories/short_links.py``). Identity is the globally-unique
    ``slug``; ``user_id`` is the artifact's owner, the only scope its target is
    ever read under."""

    model_config = ConfigDict(extra="ignore", from_attributes=True)

    slug: NonBlankStr
    #: A deleted target leaves the link in place, answering target_deleted.
    target: LinkTarget | DeletedTarget
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None
    #: The live/dead switch the unique live-target index is partial on.
    revoked: bool = False
    revoked_at: datetime | None = None
    revoked_reason: RevokeReason | None = None
    #: Defaults carry a pre-access link as exactly what it was: unlisted, never expiring.
    access: LinkAccess = LinkAccess.UNLISTED
    expires_at: datetime | None = None
    snapshot: LinkSnapshot | None = None
    #: Reports crossed the threshold; the link shows "removed" until an admin restores it.
    suspended: bool = False

    @property
    def live_target(self) -> LinkTarget | None:
        """Return the target while it exists; None once its owner deleted it."""
        return None if isinstance(self.target, DeletedTarget) else self.target

    @model_validator(mode="after")
    def _revoked_says_why(self) -> Self:
        """Refuse a revoked link with no reason, or a reason on a live one: neither has a state."""
        if self.revoked != (self.revoked_reason is not None):
            raise ValueError("a link is revoked exactly when it has a revoked_reason")
        return self


class ShortLinkUpdate(BaseModel):
    """Typed fields to set on a short link."""

    model_config = ConfigDict(extra="forbid")

    revoked: bool | None = None
    revoked_at: datetime | None = None
    revoked_reason: RevokeReason | None = None
    access: LinkAccess | None = None
    expires_at: datetime | None = None
    snapshot: LinkSnapshot | None = None
    suspended: bool | None = None


class _PublicView(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PublicTodoDeliverable(_PublicView):
    """A tracked todo's result: its title and the deliverable facet of its
    canvas (``canvas_markdown.deliverable_markdown``), never the working sections."""

    target_type: Literal[ShortLinkTargetType.TODO_DELIVERABLE]
    title: str
    completed: bool
    content: str


class PublicBriefing(_PublicView):
    """A brief's front page, all anyone but its owner sees: never an item, a calendar entry or the edition.

    The edition image draws every item, so it stays with the owner (BriefingView) too.
    """

    target_type: Literal[ShortLinkTargetType.BRIEFING]
    kind: BriefingKind
    kicker: str
    date: dt.date
    headline: str
    #: The full brief in the app, where its owner is sent; None for every other viewer.
    full_url: str | None = None


class PublicWorkspaceFile(_PublicView):
    """A file GAIA wrote in a conversation's workspace, as its link pinned it.

    text is the file's text when it is shown as text (code, markdown, and HTML
    source where the instance has no content origin); the page renders it
    itself. Every other file is framed from the content origin (LinkEnvelope.content)
    or offered as a download.
    """

    target_type: Literal[ShortLinkTargetType.WORKSPACE_FILE]
    filename: str
    content_type: str
    size_bytes: int
    text: str | None


class PublicWorkflowRun(_PublicView):
    """One workflow execution's outcome."""

    target_type: Literal[ShortLinkTargetType.WORKFLOW_RUN]
    workflow_title: str
    status: WorkflowExecutionStatus
    started_at: datetime
    completed_at: datetime | None
    summary: str


class PublicOpenUIArtifact(_PublicView):
    """An artifact create_artifact made: its program, which the page renders as data."""

    target_type: Literal[ShortLinkTargetType.OPENUI_ARTIFACT]
    kind: ArtifactKind
    title: str
    program: str
    created_at: datetime
    #: The owner's display name, never their email; None when they have none.
    shared_by: str | None


PublicShortLinkView = Annotated[
    PublicTodoDeliverable
    | PublicBriefing
    | PublicWorkspaceFile
    | PublicWorkflowRun
    | PublicOpenUIArtifact,
    Field(discriminator="target_type"),
]


class LinkContent(BaseModel):
    """The bytes a link frames from the content origin; the page asks for a content token to load them."""

    content_id: str
    mime: str
    size_bytes: int
    render: RenderMode


class LinkEnvelope(ResponseModel):
    """What opening a link returns: its access level, the target's public view and any framed content."""

    access: LinkAccess
    target_type: ShortLinkTargetType
    view: PublicShortLinkView
    content: LinkContent | None
    #: The link's file can be saved (GET /l/{slug}/download); False for every non-file type.
    downloadable: bool
    #: The viewer is the link's owner, so the page offers its share settings.
    is_owner: bool
    #: The target, for the owner's share settings; None for every other viewer.
    owner_target: LinkTarget | None


class LinkDenialEnvelope(ErrorEnvelope):
    """A link denial's body: code names the page the viewer sees."""

    code: LinkDenial  # ty: ignore[incompatible-mutable-override]  # a denial always names its page; the envelope is built once, never written
    #: Set on FORBIDDEN only: the account the viewer is signed in as.
    signed_in_as: str | None = None


class LinkPreviewMeta(ResponseModel):
    """What a chat preview or a page's metadata may show for a link, by its access level and state.

    title and description are real content only for a live public or unlisted
    link; any other link carries the kind line or the dead-link line. image_url
    is None when the preview card is generated from these fields.
    """

    live: bool
    target_type: ShortLinkTargetType | None
    access: LinkAccess | None
    indexable: bool
    title: str
    description: str
    image_url: str | None


class LinkSettings(BaseModel):
    """Who a link opens for and until when."""

    model_config = ConfigDict(extra="forbid")

    access: LinkAccess = LinkAccess.UNLISTED
    expires_at: AwareDatetime | None = None


class LinkSettingsUpdate(BaseModel):
    """Owner changes to a live link; an omitted field keeps its value."""

    model_config = ConfigDict(extra="forbid")

    access: LinkAccess | None = None
    expires_at: AwareDatetime | None = None

    @field_validator("access")
    @classmethod
    def _access_is_a_level(cls, access: LinkAccess | None) -> LinkAccess:
        """Refuse an explicit null: a link always has a level; omit access to keep it."""
        if access is None:
            raise ValueError("access must be a level; omit it to keep the current one")
        return access


class ShortLinkTargetRequest(BaseModel):
    """One of the owner's artifacts, to read or stop sharing."""

    model_config = ConfigDict(extra="forbid")

    target: LinkTarget


class ShareLinkRequest(ShortLinkTargetRequest):
    """Share one of the owner's artifacts: its live link, minted with settings when none is live."""

    settings: LinkSettings = Field(default_factory=LinkSettings)


class ShortLinkResponse(ResponseModel):
    """One live heygaia.link and its settings.

    content_max_access is the widest level its file may be served at when the
    file narrows it (a login form, an installer); None otherwise.
    """

    url: str
    slug: str
    access: LinkAccess
    expires_at: datetime | None
    content_max_access: LinkAccess | None


class ShortLinkShareState(ResponseModel):
    """Whether one of the owner's artifacts is shared: its live link, or None."""

    link: ShortLinkResponse | None


class ContentTokenResponse(ResponseModel):
    """A short-lived URL that loads a link's content from the content origin."""

    content_url: str
    expires_at: datetime


class LinkReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: ReportReason
    #: Cloudflare Turnstile's token, required where the deployment checks one.
    turnstile_token: str | None = None


class StopSharingResult(ResponseModel):
    """Whether stopping killed a live link; False when the artifact was not shared."""

    revoked: bool


class LinkReport(StoredDocument):
    """One viewer reporting one link, stored in link_reports; a viewer counts once per link."""

    model_config = ConfigDict(extra="ignore", from_attributes=True)

    slug: str
    reason: ReportReason
    #: The signed-in reporter's user id, else a keyed hash of their address and browser.
    reporter_key: NonBlankStr
    signed_in: bool
    #: The reporter's account is old enough to count toward suspension; fresh accounts are cheap.
    trusted: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class LinkReportUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: ReportReason | None = None
