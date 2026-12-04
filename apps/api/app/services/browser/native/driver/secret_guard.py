"""Which secrets a Browser-Use action may type: only an input, only on the secret's own site.

Browser-Use puts a <secret>name</secret> value into the parameters of any
action. An input naming a secret it may not fill on the page, a send_keys
naming any (its keys are logged and kept in memory), or an input of a secret's
bare name is refused before it runs, and types nothing. Pinned to browser-use==0.11.13.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import TypedDict
from urllib.parse import urlsplit

from browser_use.utils import match_url_with_domain_pattern
from pydantic import TypeAdapter

from app.services.browser.native.driver.session import GaiaBrowserSession
from app.services.browser.native.driver.vocabulary import BrowserUseAction
from app.utils.sites import PLACEHOLDER

SensitiveData = dict[str, str | dict[str, str]]


def focused_url(session: GaiaBrowserSession) -> str | None:
    """Return the address of the tab an action runs on, read as Browser-Use reads it to fill secrets."""
    focus = session.agent_focus_target_id
    target = session.session_manager.get_target(focus) if focus else None
    if target is None:
        return None
    url: str = target.url
    return url


def _names(sensitive_data: SensitiveData, url: str | None = None) -> set[str]:
    """Return the secret names given, or only those Browser-Use fills on url's page."""
    return {
        name
        for pattern, values in sensitive_data.items()
        if isinstance(values, dict) and (url is None or match_url_with_domain_pattern(url, pattern))
        for name in values
    }


class _Typed(TypedDict, total=False):
    """Browser-Use's input action, read for the text it types."""

    text: str


_TYPED: TypeAdapter[_Typed] = TypeAdapter(_Typed)


def secret_refusal(
    name: str, params: Mapping[str, object], sensitive_data: SensitiveData, url: str | None
) -> str | None:
    """Return why the action may not type the secrets it names on url's page, or None when it may."""
    typed: _Typed = _TYPED.validate_python(params) if name == BrowserUseAction.INPUT else {}
    text = typed.get("text")
    if text is not None and text in _names(sensitive_data):
        return (
            f"{text} is the name of a secret, not its value: type <secret>{text}</secret>; "
            "nothing was typed."
        )
    named = sorted(set(PLACEHOLDER.findall(json.dumps(params))))
    if name == BrowserUseAction.SEND_KEYS:
        # Keys never carry a value, so a placeholder there would be typed as it is.
        refused = [f"{secret} is typed only into its field, never as keys" for secret in named]
    elif name == BrowserUseAction.INPUT:
        usable = _names(sensitive_data, url) if url is not None else set()
        host = (urlsplit(url).hostname if url else None) or "this page"
        refused = [f"{secret} is not used on {host}" for secret in named if secret not in usable]
    else:
        refused = []
    return f"{'; '.join(refused)}; nothing was typed." if refused else None
