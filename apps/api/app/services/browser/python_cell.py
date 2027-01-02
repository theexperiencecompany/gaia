"""browser_python: one cell of the executor's Python on the live browser, and what it answers.

The cell runs in the user's sandbox (sandbox_runner). While it runs, it may ask GAIA to
check page JavaScript the gate held (page_check) or to type a secret (the host types it,
on the secret's site only). Its answer is the cell's output, the page it left and any
images it showed; a step card with the page's photo follows in the background.
"""

from __future__ import annotations

from functools import partial
import hashlib
import json

from app.agents.llm.multimodal import ContentBlock, image_content_block, text_content_block
from app.browser_host.sandbox_wire import (
    SUBMIT_CALL,
    Answer,
    AnswerError,
    Asked,
    CheckAnswer,
    Page,
    Question,
    RefusalKind,
    RefusalNote,
    StepAction,
    Tab,
    TypedAnswer,
)
from app.browser_host.wire import BrowserHolder, ConflictReason, RefusalInfo
from app.constants.browser import (
    BROWSER_HARMLESS_KEPT,
    BROWSER_STEP_REFUSED,
    BROWSER_STOPPED_CAPTION,
    BROWSER_STOPPED_FOR_APPROVAL,
    BROWSER_TAKEN_CAPTION,
    SECRET_FIELD_SHOWS_IT,
    SECRET_NOT_HELD,
    SECRET_OFF_SITE,
    SECRET_UNKNOWN,
    STEP_NOT_TAKEN,
    STEP_TAKEN,
    STEP_UNLOCKED,
    USER_ONLY_REFUSED,
    UserOnlyStep,
)
from app.services.browser import host_client
from app.services.browser.cards import show_step
from app.services.browser.exceptions import BrowserHostConflict, StepNotTaken
from app.services.browser.live import LiveBrowser
from app.services.browser.page_check import check_held_step
from app.services.browser.sandbox_runner import CellResult, run_cell
from app.services.browser.store import FinalStep, StoppedStep
from app.utils.sites import host_of
from shared.py.wide_events import log


def _harmless_key(refusal: RefusalInfo) -> str:
    """Name a held step by the judge's whole input: a script by its site, a press by its very page."""
    where = refusal.url if refusal.control else host_of(refusal.url)
    held = f"{where}\n{refusal.summary}\n{refusal.code}{refusal.control}"
    return hashlib.sha256(held.encode()).hexdigest()


async def _check(browser: LiveBrowser, refusal_id: str) -> CheckAnswer:
    """Judge a held step: permit a harmless one on the host, hold a final one for approval."""
    host = browser.host
    refusal = await host_client.read_refusal(host, refusal_id)
    if refusal.kind is not RefusalKind.NEEDS_CHECK:
        # The judge only weighs what the gate held for it: a plainly final step waits for the user.
        return {"permitted": await _approved_already(browser, refusal)}
    seen = _harmless_key(refusal)
    if seen in browser.record.harmless:
        log.set_ns("browser", page_check={"final": None, "cached": True})
        await host_client.permit_refusal(host, refusal_id)
        return {"permitted": True}
    verdict = await check_held_step(browser.owner.user_id, refusal)
    log.set_ns(
        "browser",
        page_check={"final": verdict.final.value if verdict.final else None, "cached": False},
    )
    if verdict.final is None:
        browser.record.harmless = [*browser.record.harmless, seen][-BROWSER_HARMLESS_KEPT:]
        await host_client.permit_refusal(host, refusal_id)
        return {"permitted": True}
    summary = browser.secrets.mask(verdict.summary)
    await host_client.judge_refusal(host, refusal_id, verdict.final, summary)
    judged = await host_client.read_refusal(host, refusal_id)
    return {"permitted": await _approved_already(browser, judged)}


async def _approved_already(browser: LiveBrowser, refusal: RefusalInfo) -> bool:
    """Let a final step through when it is the one the user approved before the page came back or was drawn anew."""
    carried = browser.record.carried
    if (
        carried is None
        or refusal.kind is not RefusalKind.NEEDS_APPROVAL
        or not carried.lets_through(_step_of(refusal))
    ):
        return False
    await host_client.permit_refusal(browser.host, refusal.refusal_id)
    carried.refusal_id = refusal.refusal_id
    return True


async def _type_secret(browser: LiveBrowser, name: str) -> TypedAnswer | AnswerError:
    """Have the host type the named secret into the focused field, on the secret's site only."""
    secret = browser.secrets.get(name)
    if secret is None:
        given_elsewhere = name in browser.record.secret_names
        return {"error": (SECRET_NOT_HELD if given_elsewhere else SECRET_UNKNOWN).format(name=name)}
    try:
        typed_on = await host_client.type_secret(browser.host, secret.value, secret.site)
    except BrowserHostConflict as exc:
        if exc.reason is ConflictReason.FIELD_NOT_FOR_SECRET:
            return {"error": SECRET_FIELD_SHOWS_IT.format(name=name)}
        return {"error": SECRET_OFF_SITE.format(name=name, site=secret.site)}
    return {"typed": typed_on}


async def _answer(browser: LiveBrowser, question: Asked) -> Answer:
    if question["type"] == Question.CHECK:
        return await _check(browser, question["refusal_id"])
    return await _type_secret(browser, question["name"])


async def _stop_said(browser: LiveBrowser, refusal_id: str) -> str:
    """Say the step the cell stopped at in the executor's terms, from the host's record of it."""
    refusal = await host_client.read_refusal(browser.host, refusal_id)
    match refusal.kind, refusal.user_only:
        case RefusalKind.USER_ONLY, UserOnlyStep() as step:
            # A user-only step holds unattended runs back: the browser notes it.
            browser.met_user_step(step, refusal.url)
            return USER_ONLY_REFUSED[step].format(summary=refusal.summary)
        case RefusalKind.NEEDS_APPROVAL, _:
            return _stopped_for_approval(browser, refusal_id, refusal)
        case _:
            return BROWSER_STEP_REFUSED.format(summary=refusal.summary)


def _step_of(refusal: RefusalInfo) -> FinalStep:
    return FinalStep(final=refusal.final, summary=refusal.summary, site=host_of(refusal.url))


def _stopped_for_approval(browser: LiveBrowser, refusal_id: str, refusal: RefusalInfo) -> str:
    """Keep the step stopped for approval."""
    record = browser.record
    record.stopped = StoppedStep(
        refusal_id=refusal_id,
        session_id=browser.host.session_id,
        step=_step_of(refusal),
        label=refusal.label if refusal.action is StepAction.CLICK else "",
    )
    submit = SUBMIT_CALL.format(
        refusal_id=refusal_id, browser=f", browser={record.name!r}" if record.name else ""
    )
    return BROWSER_STOPPED_FOR_APPROVAL.format(summary=refusal.summary, submit=submit)


def _page_said(page: Page) -> list[str]:
    """Say the tab the cell left the browser on and the other tabs open."""
    attached: Tab | None = page["attached"]
    lines: list[str] = []
    if attached is not None:
        lines = [f"Page: {attached['title'] or '(untitled)'} — {attached['url']}"]
    elif page["unread"]:
        lines = [f"Page: not read after the cell ({page['unread']})"]
    others: list[Tab] = [tab for tab in page["tabs"] if tab != attached]
    if others:
        lines.append(
            "Other tabs: " + json.dumps([{"title": t["title"], "url": t["url"]} for t in others])
        )
    return lines


async def _said(browser: LiveBrowser, result: CellResult) -> str:
    """Return the cell's answer as the executor reads it, every secret masked."""
    lines = [result.output] if result.output else []
    refusal: RefusalNote | None = result.refusal
    if refusal is not None:
        lines.append(await _stop_said(browser, refusal["refusal_id"]))
    elif result.error:
        lines.append(f"Error: {result.error}")
    lines += _page_said(result.page)
    return browser.secrets.mask("\n".join(lines))


async def _run(browser: LiveBrowser, code: str) -> CellResult:
    owner = browser.owner
    return await run_cell(
        owner.user_id,
        owner.key,
        browser.host,
        code,
        partial(_answer, browser),
        hide_memories=owner.memories_off,
    )


async def _take(browser: LiveBrowser, refusal: RefusalInfo) -> CellResult | None:
    """Take the one step a refusal stopped, as the host kept it; None when nothing of it happened."""
    await host_client.permit_refusal(browser.host, refusal.refusal_id)
    step = f"gaia_take_step({str(refusal.action)!r}, {refusal.node!r}, {refusal.code!r})"
    result = await _run(browser, step)
    if not await host_client.end_permit(browser.host, refusal.refusal_id):
        log.set_ns("browser", step_not_taken=result.error or "stopped again")
        return None
    browser.record.stopped = None
    return result


async def _settle_carried(browser: LiveBrowser) -> bool:
    """Say whether the cell took the step a carried approval let through; one it did not take stays approved."""
    record = browser.record
    carried = record.carried
    if carried is None or carried.refusal_id is None:
        return False
    if not await host_client.end_permit(browser.host, carried.refusal_id):
        carried.refusal_id = None
        return False
    record.carried = record.stopped = None
    return True


async def _press_named(browser: LiveBrowser, label: str) -> CellResult | None:
    """Press the control of that name, its step approved already; None when it was not taken."""
    if not label:
        return None
    result = await _run(browser, f"gaia_press_named({label!r})")
    return result if await _settle_carried(browser) else None


async def take_approved_step(browser: LiveBrowser, refusal_id: str) -> str:
    """Take the step the user approved and say what the page shows after it; StepNotTaken when nothing happened.

    BrowserHostConflict when the host holds no such stop, or one only the user may take.
    """
    await host_client.give_browser(browser.host, BrowserHolder.AGENT)
    reopened = browser.record.carry_approval(refusal_id)
    if reopened is not None:
        summary = reopened.step.summary
        result = await _press_named(browser, reopened.label)
    else:
        refusal = await host_client.read_refusal(browser.host, refusal_id)
        summary = refusal.summary
        if refusal.action is None:
            await host_client.permit_refusal(browser.host, refusal_id)
            return STEP_UNLOCKED
        result = await _take(browser, refusal)
        if result is None and refusal.action is StepAction.CLICK:
            # A page drawn anew since it stopped holds the same button as another element.
            browser.record.keep_approval(_step_of(refusal))
            result = await _press_named(browser, refusal.label)
    if result is None:
        raise StepNotTaken(STEP_NOT_TAKEN.format(summary=summary))
    _show(browser, result, BROWSER_TAKEN_CAPTION.format(summary=summary))
    return f"{STEP_TAKEN.format(summary=summary)}\n{await _said(browser, result)}"


def _show(browser: LiveBrowser, result: CellResult, caption: str) -> None:
    page: Page = result.page
    attached: Tab | None = page["attached"]
    show_step(
        browser,
        caption=caption,
        url=attached["url"] if attached else None,
        title=attached["title"] if attached else None,
    )


async def run_python(browser: LiveBrowser, code: str, goal: str) -> str | list[ContentBlock]:
    """Run code as one cell on the live browser and show its step; return what the executor reads."""
    await host_client.give_browser(browser.host, BrowserHolder.AGENT)
    result = await _run(browser, code)
    await _settle_carried(browser)
    stopped_before = browser.record.stopped
    said = await _said(browser, result)
    stopped = browser.record.stopped
    # A step this cell stopped at was not taken, whatever its goal says it did.
    waits = stopped is not None and stopped is not stopped_before
    _show(
        browser,
        result,
        BROWSER_STOPPED_CAPTION.format(summary=stopped.step.summary) if waits else goal,
    )
    if not result.images:
        return said
    return [
        text_content_block(said),
        *(image_content_block(image.data, image.media_type) for image in result.images),
    ]
