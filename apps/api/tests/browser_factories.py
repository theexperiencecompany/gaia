"""Browser factories, kept apart so suites that never touch the browser import none of its modules."""

from __future__ import annotations

from app.browser_host.elements import FormField, PageElement, PageForm
from app.browser_host.sandbox_wire import RefusalKind, StepAction
from app.browser_host.wire import RefusalInfo
from app.constants.browser import IrreversibleKind, UserOnlyStep


def form(*, substantial: bool, button: PageElement | None = None) -> PageForm:
    """Return a form of one search box, or of four plain fields (substantial), whose Enter presses button."""
    count = 4 if substantial else 1
    fields = tuple(FormField(type="text", autocomplete="") for _ in range(count))
    return PageForm(fields=fields, frames=0, default_button=button, toggle_texts=())


def element(
    label: str = "Name",
    *,
    tag: str = "input",
    input_type: str = "text",
    form: PageForm | None = None,
    document_url: str = "https://shop.test/cart",
) -> PageElement:
    """Return an element with no role, toggle texts or link method; vary those with model_copy."""
    return PageElement(
        tag=tag,
        input_type=input_type,
        role="",
        label=label,
        toggle_texts=(),
        editable=False,
        method="",
        document_url=document_url,
        frame_src="",
        ancestry=(),
        error_code="",
        autocomplete="",
        inputmode="",
        max_length=0,
        form=form,
    )


def refusal_info(
    kind: RefusalKind,
    *,
    step: IrreversibleKind | UserOnlyStep | None = None,
    refusal_id: str = "r1",
    summary: str = 'Click "Pay"',
    url: str = "https://shop.test/checkout",
    code: str = "",
) -> RefusalInfo:
    """Return a refusal as the host reports it: permittable unless only the user may take it."""
    return RefusalInfo(
        refusal_id=refusal_id,
        kind=kind,
        summary=summary,
        url=url,
        final=step if isinstance(step, IrreversibleKind) else None,
        user_only=step if isinstance(step, UserOnlyStep) else None,
        code=code,
        permittable=kind is not RefusalKind.USER_ONLY,
        action=StepAction.CLICK if kind is not RefusalKind.USER_ONLY else None,
        node=12,
        label="Pay",
    )
