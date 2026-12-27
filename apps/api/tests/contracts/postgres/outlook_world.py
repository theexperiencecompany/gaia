"""A pretend Outlook: one message and its attachments, answering as Microsoft Graph documents it."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from itertools import count
import re
from typing import Any, cast
from urllib.parse import unquote

from app.services.composio.proxy_client import ProxyRequest
from app.utils.errors import create_error

Json = dict[str, Any]

GRAPH = "https://graph.microsoft.com/v1.0"
#: Ids there end in padding, which has to be escaped in a path.
MESSAGE = "AAMkAGI2TAAA="
_PATH = re.compile(
    rf"{re.escape(GRAPH)}/(?P<box>me|users/[^/]+)/messages/(?P<id>[^/?]+)"
    r"(?:/attachments(?:/(?P<file>[^/?]+))?)?(?:\?skip=(?P<skip>\d+))?"
)
_NOT_ON_THE_BASE_TYPE = {"contentId", "contentBytes", "contentLocation"}


@dataclass
class Attached:
    """One attachment: a file, or with no bytes an attached mail or a link to a cloud file."""

    id: str
    name: str
    type: str | None
    data: bytes | None
    is_inline: bool = False
    content_id: str | None = None


@dataclass
class Outlook:
    """The one message this mailbox has, a draft or one that came in."""

    html: str = ""
    to: list[str] = field(default_factory=lambda: ["dana@northwind.example"])
    subject: str = "The offer"
    attached: list[Attached] = field(default_factory=list)
    #: The account's own, or a shared one by its address.
    mailbox: str = "me"
    #: What Outlook was asked to change, in order.
    changes: list[str] = field(default_factory=list)
    #: It says yes to a change and does not make it.
    keeps_old: bool = False
    is_down: bool = False
    _ids: count[int] = field(default_factory=lambda: count(1))

    def attach(self, name: str, type_: str | None, data: bytes | None, **more: Any) -> None:
        self.attached.append(Attached(f"AAMk-{next(self._ids)}=", name, type_, data, **more))

    @property
    def files(self) -> list[str]:
        return [each.name for each in self.attached]

    def answer(self, request: ProxyRequest) -> object:
        if self.is_down:
            raise create_error("OUTLOOK API error (503)", status_code=503)
        found = _PATH.fullmatch(request.endpoint)
        box = unquote(found["box"]).removeprefix("users/") if found is not None else None
        if found is None or unquote(found["id"]) != MESSAGE or box != self.mailbox:
            raise create_error("OUTLOOK API error (404)", status_code=404)
        if found["file"] is not None:
            return self._one(request, unquote(found["file"]))
        if "/attachments" in request.endpoint:
            return self._page(request, int(found["skip"] or 0))
        if request.method == "PATCH":
            self.changes.append("words")
            if not self.keeps_old:
                self.html = _as_html(cast(Json, request.body)["body"])
            return {"id": MESSAGE}
        return {
            "id": MESSAGE,
            "subject": self.subject,
            "body": {"contentType": "html", "content": self.html},
            "from": {"emailAddress": {"name": "Mira", "address": "mira@acme.example"}},
            "toRecipients": [{"emailAddress": {"address": each}} for each in self.to],
            "ccRecipients": [],
            "bccRecipients": [],
        }

    def _page(self, request: ProxyRequest, skip: int) -> Json:
        """List two at a time, with their bytes unless only some of their fields are asked for."""
        wanted = str((request.query or {}).get("$select") or "").split(",")
        if _NOT_ON_THE_BASE_TYPE & set(wanted):
            raise create_error("OUTLOOK API error (400)", status_code=400)
        page: Json = {"value": [self._said(each) for each in self.attached[skip : skip + 2]]}
        if wanted != [""]:
            page["value"] = [{key: each[key] for key in wanted} for each in page["value"]]
        if len(self.attached) > skip + 2:
            page["@odata.nextLink"] = f"{request.endpoint.partition('?')[0]}?skip={skip + 2}"
        return page

    def _one(self, request: ProxyRequest, file_id: str) -> object:
        held = next((each for each in self.attached if each.id == file_id), None)
        if held is None:
            raise create_error("OUTLOOK API error (404)", status_code=404)
        if request.method == "DELETE":
            self.changes.append(held.name)
            if not self.keeps_old:
                self.attached.remove(held)
            return None
        return self._said(held)

    @staticmethod
    def _said(each: Attached) -> Json:
        said: Json = {
            "id": each.id,
            "name": each.name,
            "contentType": each.type,
            "size": len(each.data or b"a link"),
            "isInline": each.is_inline,
        }
        if each.data is None:
            return said
        packed = base64.b64encode(each.data).decode()
        return {**said, "contentId": each.content_id, "contentBytes": packed}


def _as_html(body: Json) -> str:
    assert body["contentType"] == "text"
    return "<html><body>" + str(body["content"]).replace("\n", "<br>") + "</body></html>"
