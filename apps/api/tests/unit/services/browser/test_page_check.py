"""The page check asks the judge about exactly the held step the host recorded, under its own label and budget."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
import pytest

from app.agents.llm.client import silent_metered_config
from app.agents.prompts.browser_prompts import PAGE_CHANGE_CHECK
from app.browser_host.sandbox_wire import RefusalKind
from app.browser_host.wire import RefusalInfo
from app.constants.browser import (
    BROWSER_PAGE_CHECK_LABEL,
    BROWSER_PAGE_CHECK_TIMEOUT_SECONDS,
    IrreversibleKind,
)
from app.constants.llm import ModelUse
from app.services.browser import page_check
from app.services.browser.page_check import PageCheck, check_page_change

pytestmark = pytest.mark.unit


async def test_the_judge_reads_the_page_why_it_was_held_and_the_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[dict[str, Any]] = []
    verdict = PageCheck(final=IrreversibleKind.SEND, summary="Sends the message")

    async def judge(schema: type[PageCheck], messages: list[Any], **kw: Any) -> PageCheck:
        asked.append({"schema": schema, "messages": messages, **kw})
        return verdict

    monkeypatch.setattr(page_check, "ainvoke_structured", judge)
    refusal = RefusalInfo(
        refusal_id="r1",
        kind=RefusalKind.NEEDS_CHECK,
        summary="Run page JavaScript that changes the page",
        url="https://mail.test/compose",
        category="",
        code="document.forms[0].submit()",
        permittable=True,
    )

    assert await check_page_change("u1", refusal) is verdict

    (call,) = asked
    assert call["schema"] is PageCheck
    system, human = call["messages"]
    assert isinstance(system, SystemMessage)
    assert system.content == PAGE_CHANGE_CHECK
    assert isinstance(human, HumanMessage)
    # The page's and the assistant's text reach the judge fenced off, as data.
    assert "<page>https://mail.test/compose</page>" in human.content
    assert "<javascript>\ndocument.forms[0].submit()\n</javascript>" in human.content
    assert call["label"] == BROWSER_PAGE_CHECK_LABEL
    assert call["config"] == silent_metered_config("u1")
    options = call["options"]
    assert options.use is ModelUse.JUDGE
    assert options.timeout == BROWSER_PAGE_CHECK_TIMEOUT_SECONDS
    assert options.schema_held is True
