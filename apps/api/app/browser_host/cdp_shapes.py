"""The CDP shapes the gate and the page reads use, each parsed once where it arrives.

Chrome owns these shapes; each model names only the fields GAIA reads and ignores
the rest. A gated command comes from the sandbox, so its fields default the way the
gate has always read a missing one, and a field of the wrong type fails validation:
the gate refuses what it cannot read.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, JsonValue
from pydantic.alias_generators import to_camel


class CdpModel(BaseModel):
    """A CDP shape: camelCase on the wire, fields GAIA does not read ignored."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)


class RemoteObject(CdpModel):
    """A JavaScript value the engine hands back: itself, or a handle to it."""

    subtype: str | None = None
    value: JsonValue = None
    object_id: str | None = None
    description: str | None = None


class ExceptionDetails(CdpModel):
    """What page JavaScript threw."""

    text: str


class Evaluation(CdpModel):
    """What Runtime.evaluate and Runtime.callFunctionOn return."""

    result: RemoteObject
    exception_details: ExceptionDetails | None = None


class _Property(CdpModel):
    name: str
    value: RemoteObject | None = None


class ObjectProperties(CdpModel):
    """Runtime.getProperties' reply."""

    result: list[_Property]

    def element_handles(self) -> list[str]:
        """Return the handles an array holds, in its order."""
        return [
            item.value.object_id
            for item in self.result
            if item.name.isdigit() and item.value is not None and item.value.object_id is not None
        ]


class RequestedNode(CdpModel):
    """DOM.requestNode's reply."""

    node_id: int


class Navigation(CdpModel):
    """Page.navigate's reply; a page that did not open says why here, not as an error."""

    error_text: str | None = None


class EvaluationReply(CdpModel):
    """A page-JavaScript command's whole reply frame; an error frame carries no result."""

    result: Evaluation | None = None


class Node(CdpModel):
    """A DOM node: its engine-wide id, and the frame it holds when it is one."""

    backend_node_id: int
    frame_id: str | None = None


class DescribedNode(CdpModel):
    """DOM.describeNode's reply."""

    node: Node


class NodeAtLocation(CdpModel):
    """DOM.getNodeForLocation's reply."""

    backend_node_id: int | None = None


class _ResolvedObject(CdpModel):
    object_id: str


class ResolvedNode(CdpModel):
    """DOM.resolveNode's reply."""

    object: _ResolvedObject


class _BoxModel(CdpModel):
    content: list[float]


class BoxModel(CdpModel):
    """DOM.getBoxModel's reply."""

    model: _BoxModel


class _Frame(CdpModel):
    id: str
    loader_id: str


class _FrameTreeRoot(CdpModel):
    frame: _Frame


class FrameTree(CdpModel):
    """Page.getFrameTree's reply."""

    frame_tree: _FrameTreeRoot


class _VisualViewport(CdpModel):
    page_x: float
    page_y: float
    client_width: float
    client_height: float


class LayoutMetrics(CdpModel):
    """Page.getLayoutMetrics' reply."""

    css_visual_viewport: _VisualViewport


class Screenshot(CdpModel):
    """Page.captureScreenshot's reply: the picture, base64."""

    data: str


class BrowserVersion(CdpModel):
    """Browser.getVersion's reply: the engine as Name/1.2.3.4."""

    product: str


class IsolatedWorld(CdpModel):
    """Page.createIsolatedWorld's reply."""

    execution_context_id: int


class EventHead(CdpModel):
    """The method and session of any engine frame; a reply has no method."""

    method: str = ""
    session_id: str = ""


class TargetInfo(CdpModel):
    """One target the engine holds: a page, a worker, an iframe."""

    target_id: str
    type: str = ""
    browser_context_id: str | None = None
    url: str | None = None
    title: str | None = None
    opener_id: str | None = None


class TargetInfoReply(CdpModel):
    """Target.getTargetInfo's reply, and what Target.targetCreated carries."""

    target_info: TargetInfo


class TargetCreatedEvent(CdpModel):
    """Target.targetCreated, as the engine sends it."""

    params: TargetInfoReply


class TargetList(CdpModel):
    """Target.getTargets' reply."""

    target_infos: list[TargetInfo]


class _Crashed(CdpModel):
    target_id: str


class CrashedEvent(CdpModel):
    """Target.targetCrashed: a target whose process died."""

    params: _Crashed


class TargetWindow(CdpModel):
    """Browser.getWindowForTarget's reply."""

    window_id: int


class CreatedTarget(CdpModel):
    """Target.createTarget's reply."""

    target_id: str


class CreatedContext(CdpModel):
    """Target.createBrowserContext's reply."""

    browser_context_id: str


class _Attached(CdpModel):
    session_id: str | None = None
    target_info: TargetInfo | None = None


class AttachedEvent(CdpModel):
    """Target.attachedToTarget, as the engine sends it."""

    params: _Attached


class OpenDialog(CdpModel):
    """A JavaScript dialog the engine opened: its type, its question and the page that asked it."""

    type: str = ""
    message: str = ""
    url: str = ""
    default_prompt: str = ""


class DialogOpeningEvent(CdpModel):
    """Page.javascriptDialogOpening, as the engine sends it."""

    params: OpenDialog


class _Request(CdpModel):
    request_id: str


class RequestEvent(CdpModel):
    """Any Network event about one request."""

    params: _Request


class _NavigatedFrame(CdpModel):
    loader_id: str
    #: None for the page itself, set for a frame inside it.
    parent_id: str | None = None


class _Navigated(CdpModel):
    frame: _NavigatedFrame


class FrameNavigatedEvent(CdpModel):
    params: _Navigated


class _Metric(CdpModel):
    name: str
    value: float


class PerformanceMetrics(CdpModel):
    """Performance.getMetrics' reply, of which only the page's CPU clocks are read."""

    metrics: list[_Metric]

    def _seconds(self, name: str) -> float:
        return {metric.name: metric.value for metric in self.metrics}[name]

    @property
    def process_seconds(self) -> float:
        """CPU the page's process has used since it started."""
        return self._seconds("ProcessTime")

    @property
    def main_thread_seconds(self) -> float:
        """CPU the process's main thread has used since Performance was enabled."""
        return self._seconds("ThreadTime")


class CommandParams(CdpModel):
    """The params of every command the gate decides on; the ones it does not read are kept to send on."""

    model_config = ConfigDict(extra="allow")

    type: str = ""
    x: float = 0
    y: float = 0
    key: str = ""
    text: str = ""
    button: str = ""
    windows_virtual_key_code: int = 0
    modifiers: int = 0
    commands: list[str] = Field(default_factory=list)
    accept: bool = False
    expression: str = ""
    function_declaration: str = ""
    object_id: str | None = None
    arguments: list[JsonValue] | None = None
    await_promise: bool = False


class _ScriptParams(CdpModel):
    throw_on_side_effect: bool = False


class SentCommand(CdpModel):
    """A command about to reach the engine: its method, and whether V8 stops its script at a side effect."""

    method: str = ""
    session_id: str = ""
    params: _ScriptParams = Field(default_factory=_ScriptParams)


class GatedCommand(CdpModel):
    """A gated command from the sandbox: its method, the session it drives and the params the gate reads."""

    method: str = ""
    session_id: str = ""
    params: CommandParams = Field(default_factory=CommandParams)
