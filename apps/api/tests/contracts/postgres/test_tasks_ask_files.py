"""The files on what a task asks: what the user sees of them, who may open them, and what is sent once they said yes.

Gmail, the conversation log and the app that sends are pretend; the gate's own asking, the ledger,
the task and the files in the workspace are real.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
import email
from email.message import EmailMessage, MIMEPart
import email.policy
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
from pydantic import ValidationError
import pymupdf
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.ledger_world import pretend_decisions, pretend_requests
from tests.contracts.postgres.task_world import ME, MINUTE, OK, World
from tests.helpers import present

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.api.v1.endpoints import ask_link as link_endpoint
from app.config.settings import settings
from app.constants.general import EXECUTOR_THREAD_PREFIX
from app.constants.tasks import MailTrouble
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.ask_file_models import AskFile
from app.models.hil_models import ApprovalLedgerDocument
from app.models.outbox_models import ApprovalAnswer
from app.models.short_link_models import RenderMode
from app.models.task_models import RunResult
from app.models.task_record_models import RunRecord
from app.schemas.tasks import (
    LinkAnswer,
    LinkAnswerRequest,
    TaskAskResponse,
    TaskDecideRequest,
    TaskRewriteRequest,
)
from app.services.checked_call import CheckedCall
from app.services.composio import proxy_client
from app.services.composio.proxy_client import ProxyRequest
from app.services.conversation_service import get_or_create_task_conversation
from app.services.hil import call_files, gate, ledger_decide
from app.services.hil.draft_send import SentDraft
from app.services.hil.ledger_decide import RedeemResult
from app.services.hil.utils import GatedCall
from app.services.hil.when import UserClock
from app.services.mail import draft_reader
from app.services.mail.draft_reader import read_gmail_draft
from app.services.tasks import (
    allowing,
    ask_cards,
    knowing,
    made_files,
    reading,
    rewriting,
    writing,
)
from app.services.tasks.ask_link import ask_link
from app.utils.errors import AppError
from app.utils.timezone import Timezone
from app.utils.url_download import DownloadedFile, DownloadError
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

OTHER = "6812f0b3c9a14e2b7d5a9b02"
PRICES = b"Room,Price\nRiverside,2400\nThe Loft,3100\n"
PRICES_SHOWN = "Room\tPrice\nRiverside\t2400\nThe Loft\t3100"
Json = dict[str, Any]


def _pdf(*pages: str) -> bytes:
    with pymupdf.open() as document:
        for words in pages:
            document.new_page().insert_text((72, 72), words)
        return cast(bytes, document.tobytes())


OFFER = _pdf("The offer", "The terms")


@pytest.fixture
def pooled_connections() -> bool:
    return True


@dataclass
class Gmail:
    """One saved draft as Gmail keeps it, spoken to the way the real one is."""

    raw: bytes = b""
    puts: int = 0
    #: What Gmail does with the draft it is handed back, when it is not simply to keep it.
    keeps_old: bool = False

    def save(self, body: str, **files: bytes) -> None:
        mail = EmailMessage(policy=email.policy.SMTP)
        mail["To"], mail["Subject"] = "dana@northwind.example", "The offer"
        mail.set_content(body)
        mail.add_alternative(f"<p>{body}</p>", subtype="html")
        for name, data in files.items():
            stem, _, suffix = name.rpartition("_")
            subtype = "pdf" if suffix == "pdf" else "csv"
            maintype = "application" if suffix == "pdf" else "text"
            mail.add_attachment(
                data, maintype=maintype, subtype=subtype, filename=f"{stem}.{suffix}"
            )
        self.raw = mail.as_bytes()

    @property
    def mail(self) -> EmailMessage:
        return email.message_from_bytes(self.raw, policy=email.policy.SMTP)

    @property
    def files(self) -> list[str]:
        return [name for part in self.mail.walk() if (name := part.get_filename())]

    @property
    def says(self) -> str:
        body = self.mail.get_body(("plain",))
        return str(present(body).get_content()).replace("\r\n", "\n").strip()

    def answer(self, request: ProxyRequest) -> object:
        if request.method == "PUT":
            self.puts += 1
            if not self.keeps_old:
                body = cast("dict[str, dict[str, str]]", request.body)
                self.raw = base64.urlsafe_b64decode(body["message"]["raw"])
            return {"id": "r-1"}
        if "/threads/" in request.endpoint:
            return {"id": "t1", "messages": []}
        if "/attachments/" in request.endpoint:
            part = list(self.mail.walk())[int(request.endpoint.rsplit("-", 1)[-1])]
            return {"data": self._packed(part)}
        message: Json = {"id": "m1", "threadId": "t1"}
        if (request.query or {}).get("format") == "raw":
            return {"id": "r-1", "message": {**message, "raw": self._b64(self.raw)}}
        mail = self.mail
        places = {id(part): at for at, part in enumerate(mail.walk())}
        return {"id": "r-1", "message": {**message, "payload": self._part(mail, places)}}

    def _part(self, part: MIMEPart, places: Mapping[int, int]) -> Json:
        said: Json = {
            "mimeType": part.get_content_type(),
            "filename": part.get_filename() or "",
            "headers": [{"name": name, "value": str(value)} for name, value in part.items()],
        }
        if part.is_multipart():
            held = cast("list[MIMEPart]", part.get_payload())
            return {**said, "parts": [self._part(each, places) for each in held]}
        data = cast(bytes, part.get_payload(decode=True))
        if part.get_filename():
            return {**said, "body": {"size": len(data), "attachmentId": f"a-{places[id(part)]}"}}
        return {**said, "body": {"size": len(data), "data": self._b64(data)}}

    def _packed(self, part: MIMEPart) -> str:
        return self._b64(cast(bytes, part.get_payload(decode=True)))

    @staticmethod
    def _b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).decode()


@dataclass
class Desk:
    """A task whose run stops to ask, with what it then sends."""

    world: World
    mount: Path
    gmail: Gmail
    task: str
    chat: str
    sent: list[Mapping[str, object]] = field(default_factory=list)

    async def dispatch(
        self, *, tool_name: str, data: Mapping[str, object], **_: object
    ) -> ToolExecutionResult:
        self.sent.append(data)
        return ToolExecutionResult(ok=True, resolved_name=tool_name, output={"id": "m9"})

    def file(self, name: str, data: bytes) -> str:
        """Put a file where GAIA works for this task; return its path as she names it."""
        path = f"sessions/{self.chat}/artifacts/{name}"
        host = self.mount / "users" / ME / path
        host.parent.mkdir(parents=True, exist_ok=True)
        host.write_bytes(data)
        return f"/workspace/{path}"

    async def asks(self, *attachments: Mapping[str, str], to: str = "dana") -> str:
        """Have the run ask to send a mail with these files, as its gate does; return the approval."""
        args: dict[str, object] = {
            "recipient_email": f"{to}@northwind.example",
            "subject": "The offer",
            "body": "Hi,\n\nhere is the offer.",
            "attachments": [dict(each) for each in attachments],
        }
        return await self._ask(GatedCall(name="GMAIL_SEND_EMAIL", id="c1", args=args), None)

    async def asks_to_send_the_draft(self) -> str:
        draft = await read_gmail_draft(ME, "r-1", account=None)
        call = GatedCall(name="GMAIL_SEND_DRAFT", id="c1", args={"draft_id": "r-1"})
        return await self._ask(call, SentDraft(draft))

    async def _ask(self, call: GatedCall, sent: SentDraft | None) -> str:
        asked = await gate.ask_once(
            gate.LedgerCall(
                user_id=ME,
                conversation_id=self.chat,
                call=call,
                sent=sent,
                tool=AsyncMock(return_value=None),
                clock=UserClock.current(Timezone.utc()),
                owner_agent=EXECUTOR_THREAD_PREFIX,
                stream_id="stream",
                background=True,
                owner_run_type="task",
                owner_id=self.task,
            ),
            refuses=lambda _ended: False,
            work=AsyncMock(return_value="work"),
        )
        assert isinstance(asked, gate.Asked)
        return asked.approval_id

    async def ask(self) -> TaskAskResponse:
        return present((await reading.get_task(ME, self.task)).ask)

    async def files(self) -> list[AskFile]:
        ask = await self.ask()
        return [*ask.files, *(file for action in ask.actions for file in action.files)]

    async def says_yes(self, *without: str, words: str | None = None) -> None:
        """Press yes on the phone, leaving these files out, and let the moment to take it back go by."""
        request = LinkAnswerRequest(answer=LinkAnswer.YES, words=words, without_files=list(without))
        with analytics_context(worker_context(Trigger.INTERACTIVE)):
            await ask_cards.answer_card(ME, self.task, request, "UTC")
        await self.gives_the_answer()

    async def gives_the_answer(self) -> None:
        async with self.world.db.begin() as connection:
            (payload,) = await connection.scalars(
                text("SELECT payload FROM outbox WHERE effect = 'approval_answer'")
            )
        await allowing.give_held_answer(ApprovalAnswer.model_validate(payload))

    async def runs(self, approval: str) -> RedeemResult:
        """Make the call the user allowed, as the run that goes on with it does."""
        return await ledger_decide.redeem_approved(
            approval,
            user_id=ME,
            conversation_id=self.chat,
            caller=EXECUTOR_THREAD_PREFIX,
            run_config={"configurable": {"conversation_id": self.chat}},
        )

    async def row(self, approval: str) -> ApprovalLedgerDocument:
        return present(await approval_ledger_repository.get_by_approval_id(approval))


@pytest.fixture
def gmail(monkeypatch: pytest.MonkeyPatch) -> Gmail:
    here = Gmail()
    monkeypatch.setattr(proxy_client, "proxy_request_sync", here.answer)
    monkeypatch.setattr(draft_reader, "choose_account", AsyncMock(return_value=None))
    return here


@pytest.fixture
async def desk(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    gmail: Gmail,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Desk:
    for user in (ME, OTHER):
        await make_user(user)
    monkeypatch.setattr(settings, "JUICEFS_HOST_MOUNT_PATH", str(tmp_path))
    monkeypatch.setattr("app.services.storage.juicefs._is_mounted", lambda: True)
    monkeypatch.setattr(gate, "integration_name_of", AsyncMock(return_value="Gmail"))
    world = World(pg_engine, datetime.now(UTC))
    task = await world.make(title="The offer for Dana")
    chat = await get_or_create_task_conversation(ME, task, "The offer for Dana")
    here = Desk(world, tmp_path, gmail, task, chat)
    monkeypatch.setattr(ledger_decide, "dispatch_tool", here.dispatch)
    return here


@pytest.fixture(autouse=True)
def pretend_log() -> Iterator[None]:
    with pretend_decisions(), pretend_requests():
        yield


# ---- what is shown ----


async def test_a_mail_shows_what_each_of_its_files_is(desk: Desk) -> None:
    offer = {"workspace_path": desk.file("offer.pdf", OFFER)}
    prices = {"workspace_path": desk.file("p.csv", PRICES), "name": "prices.csv"}
    gone = {"workspace_path": f"/workspace/sessions/{desk.chat}/artifacts/gone.docx"}
    approval = await desk.asks(offer, prices, gone)

    first, second, third = await desk.files()

    assert (first.name, first.type, first.size_bytes) == (
        "offer.pdf",
        "application/pdf",
        len(OFFER),
    )
    assert (first.render, first.pages, first.can_open) == (RenderMode.PDF, 2, True)
    assert (second.name, second.render, second.pages) == ("prices.csv", RenderMode.TEXT, None)
    assert second.glance == PRICES_SHOWN
    # One nobody can read is still named, so nobody says yes without knowing of it.
    assert (third.name, third.can_open, third.size_bytes) == ("gone.docx", False, None)
    assert [file.can_leave_out for file in (first, second, third)] == [True] * 3
    assert len({file.id for file in (first, second, third)}) == 3
    assert all(file.id.startswith(f"{approval}.") for file in (first, second, third))


async def test_a_file_behind_a_link_is_kept_from_when_the_user_is_asked(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = "https://drive.example/download/offer.pdf?token=1"
    fetched = AsyncMock(return_value=DownloadedFile(OFFER, "application/pdf"))
    monkeypatch.setattr(call_files, "download_public_url", fetched)
    approval = await desk.asks({"url": link})
    [file] = await desk.files()
    assert (file.name, file.pages, file.can_open) == ("offer.pdf", 2, True)

    fetched.side_effect = DownloadError("the link is over")
    await desk.says_yes()
    assert (await desk.runs(approval)).ok
    [sent] = cast("list[dict[str, str]]", desk.sent[0]["attachments"])
    kept = desk.mount / "users" / ME / sent["workspace_path"].removeprefix("/workspace/")
    assert kept.read_bytes() == OFFER


async def test_a_link_that_leads_nowhere_is_named_and_left_as_it_is(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    reference = {"url": "https://drive.example/a/offer.pdf"}
    dead = AsyncMock(side_effect=DownloadError("404"))
    monkeypatch.setattr(call_files, "download_public_url", dead)
    approval = await desk.asks(reference)

    [file] = await desk.files()
    assert (file.name, file.can_open) == ("offer.pdf", False)
    assert (await desk.row(approval)).args["attachments"] == [reference]


async def test_what_is_in_the_files_is_there_to_answer_from_and_to_write_in(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: "what does the invoice come to?" was "I don't have that here" with the invoice on the mail."""
    prices = {"workspace_path": desk.file("prices.csv", PRICES)}
    gone = {"workspace_path": f"/workspace/sessions/{desk.chat}/artifacts/gone.docx"}
    approval = await desk.asks(prices, gone)
    given: list[str] = []

    async def model(_user: str, prompt: str, checked: CheckedCall) -> object:
        given.append(prompt)
        if checked.name == "rewrite":
            return checked.schema(is_change=True, text="Hi Dana, it is 2,400.")
        return checked.schema(is_known=True, reply="Riverside is 2,400.")

    is_question = AsyncMock(return_value=True)
    monkeypatch.setattr(knowing, "checked_structured_call", model)
    monkeypatch.setattr(rewriting, "checked_structured_call", model)
    monkeypatch.setattr(rewriting, "only_asks", is_question)
    change = TaskRewriteRequest(text="Hi Dana", change="How much is it?", approval_ids=[approval])

    assert (await rewriting.rewrite(ME, desk.task, change)).is_answered
    is_question.return_value = False
    assert (await rewriting.rewrite(ME, desk.task, change)).text == "Hi Dana, it is 2,400."
    assert len(given) >= 2
    for prompt in (given[0], given[-1]):
        assert PRICES.decode().strip() in prompt
        assert "gone.docx: (nothing in it could be read)" in prompt


# ---- leaving one out ----


async def test_what_is_left_out_is_not_sent_and_the_task_says_so(desk: Desk) -> None:
    offer = {"workspace_path": desk.file("offer.pdf", OFFER)}
    prices = {"workspace_path": desk.file("prices.csv", PRICES)}
    approval = await desk.asks(offer, prices)
    first, _ = await desk.files()

    await desk.says_yes(first.id, words="Hi Dana, only the prices.")
    assert (await desk.runs(approval)).ok

    assert [sent["attachments"] for sent in desk.sent] == [[prices]]
    assert desk.sent[0]["body"] == "Hi Dana, only the prices."
    assert (await desk.row(approval)).summary.endswith("about “The offer”, without offer.pdf")


async def test_with_every_file_left_out_the_mail_goes_with_none(desk: Desk) -> None:
    approval = await desk.asks({"workspace_path": desk.file("offer.pdf", OFFER)})
    await desk.says_yes(*[file.id for file in await desk.files()])
    assert (await desk.runs(approval)).ok
    assert "attachments" not in desk.sent[0]


async def test_a_file_is_left_out_of_the_one_mail_it_was_crossed_out_on(desk: Desk) -> None:
    offer = {"workspace_path": desk.file("offer.pdf", OFFER)}
    dana, raj = await desk.asks(offer), await desk.asks(offer, to="raj")
    of_dana = next(file for file in await desk.files() if file.id.startswith(dana))

    await desk.says_yes(of_dana.id)
    assert [(await desk.runs(each)).ok for each in (dana, raj)] == [True, True]
    assert [sent.get("attachments") for sent in desk.sent] == [None, [offer]]


async def test_a_file_that_is_not_on_the_ask_cannot_be_left_out(desk: Desk) -> None:
    approval = await desk.asks({"workspace_path": desk.file("offer.pdf", OFFER)})
    with pytest.raises(AppError):
        await desk.says_yes(f"{approval}.000000000000")
    assert (await desk.row(approval)).answer_at is None


@pytest.mark.parametrize(
    "fields", [{"answer": "no", "approval_ids": ["a"]}, {"answer": "say", "words": "Later"}]
)
def test_files_are_left_out_only_with_a_yes(fields: Json) -> None:
    with pytest.raises(ValidationError):
        LinkAnswerRequest.model_validate({**fields, "without_files": ["a.1"]})
    with pytest.raises(ValidationError):
        TaskDecideRequest(approval_ids=["a"], decision="deny", without_files=["a.1"])


# ---- the yes is for these very files ----


async def test_another_file_put_in_its_place_after_the_yes_is_not_sent(desk: Desk) -> None:
    approval = await desk.asks({"workspace_path": desk.file("offer.pdf", OFFER)})
    await desk.says_yes()
    desk.file("offer.pdf", _pdf("Another offer"))

    result = await desk.runs(approval)
    assert (result.ok, present(result.mail).why) == (False, MailTrouble.CHANGED)
    assert desk.sent == []


async def test_a_file_that_goes_along_is_held_to_the_yes_when_another_was_left_out(
    desk: Desk,
) -> None:
    offer = {"workspace_path": desk.file("offer.pdf", OFFER)}
    prices = {"workspace_path": desk.file("prices.csv", PRICES)}
    approval = await desk.asks(offer, prices)
    first, _ = await desk.files()
    await desk.says_yes(first.id)
    desk.file("prices.csv", b"Room,Price\nRiverside,9900\n")

    result = await desk.runs(approval)
    assert (result.ok, desk.sent) == (False, [])


async def test_the_same_file_twice_on_a_mail_is_two_files(desk: Desk) -> None:
    offer = {"workspace_path": desk.file("offer.pdf", OFFER)}
    approval = await desk.asks(offer, offer)
    first, second = await desk.files()
    assert first.id != second.id
    await desk.says_yes(second.id)
    assert (await desk.runs(approval)).ok
    assert desk.sent[0]["attachments"] == [offer]


async def test_the_same_mail_with_another_file_is_asked_again(desk: Desk) -> None:
    path = desk.file("offer.pdf", OFFER)
    first = await desk.asks({"workspace_path": path})
    desk.file("offer.pdf", _pdf("Another offer"))
    assert await desk.asks({"workspace_path": path}) != first


# ---- a draft saved in Gmail ----


async def test_a_file_is_taken_off_a_saved_draft_and_the_rest_of_it_stays(desk: Desk) -> None:
    desk.gmail.save("Here is the offer.", offer_pdf=OFFER, prices_csv=PRICES)
    approval = await desk.asks_to_send_the_draft()
    offer, prices = await desk.files()
    assert (offer.name, offer.pages, prices.glance) == ("offer.pdf", 2, PRICES_SHOWN)

    await desk.says_yes(offer.id)
    assert (desk.gmail.files, desk.gmail.says) == (["prices.csv"], "Here is the offer.")
    assert (await desk.runs(approval)).ok
    assert desk.sent == [{"draft_id": "r-1"}]
    # The answer is given again when the try before broke off.
    await desk.gives_the_answer()
    assert desk.gmail.puts == 1


async def test_a_draft_with_files_goes_out_in_the_users_own_words(desk: Desk) -> None:
    desk.gmail.save("Here is the offer.", offer_pdf=OFFER)
    approval = await desk.asks_to_send_the_draft()
    await desk.says_yes(words="Dana, here it is.\n\nMira")
    assert (desk.gmail.files, desk.gmail.says) == (["offer.pdf"], "Dana, here it is.\n\nMira")
    assert desk.gmail.mail["To"] == "dana@northwind.example"
    assert (await desk.runs(approval)).ok


async def test_a_draft_changed_in_gmail_since_is_neither_touched_nor_sent(desk: Desk) -> None:
    desk.gmail.save("Here is the offer.", offer_pdf=OFFER, prices_csv=PRICES)
    approval = await desk.asks_to_send_the_draft()
    offer, _ = await desk.files()
    # The words are the same; only a file was added.
    desk.gmail.save("Here is the offer.", offer_pdf=OFFER, prices_csv=PRICES, terms_pdf=OFFER)

    await desk.says_yes(offer.id)
    assert (desk.gmail.puts, len(desk.gmail.files)) == (0, 3)
    result = await desk.runs(approval)
    assert (result.ok, present(result.mail).why, desk.sent) == (False, MailTrouble.CHANGED, [])


async def test_a_yes_does_not_count_while_gmail_still_holds_the_file(desk: Desk) -> None:
    desk.gmail.save("Here is the offer.", offer_pdf=OFFER)
    approval = await desk.asks_to_send_the_draft()
    [offer] = await desk.files()
    desk.gmail.keeps_old = True
    with pytest.raises(allowing.AnswerNotGivenError):
        await desk.says_yes(offer.id)
    assert (await desk.row(approval)).outcome is None


# ---- what GAIA made ----


async def _finishes(desk: Desk, *cards: Json) -> None:
    made = await made_files.files_made(ME, desk.chat, cast(Any, cards), None)
    record = RunRecord.model_validate(
        {
            "log": "Compared them",
            "now_true": "Compared.",
            "done": "All five are in it",
            "leaves": "reading",
            "ready": "The venues are compared.",
        }
    )
    result: RunResult = OK.model_copy(
        update={"record": record, "told": "Riverside is the cheapest.", "made": made}
    )
    await desk.world.play(desk.task, result)


def _card(desk: Desk, path: str, event: str = "upsert") -> Json:
    data = {"event": event, "session_id": desk.chat, "path": path}
    return {"tool_name": "artifact_data", "data": data}


async def test_what_a_run_made_is_looked_at_with_its_result_until_it_was_read(desk: Desk) -> None:
    world = desk.world
    desk.task = await world.make({"kind": "at", "run_at": (world.now + MINUTE).isoformat()})
    desk.chat = await get_or_create_task_conversation(ME, desk.task, "Venues")
    world.now += 2 * MINUTE
    await world.tick()
    desk.file("venues.csv", PRICES)
    await _finishes(
        desk,
        _card(desk, "notes.md"),
        _card(desk, "venues.csv"),
        _card(desk, "notes.md", "remove"),
        _card(desk, "never-written.md"),
    )

    [file] = await desk.files()
    assert (file.name, file.can_open, file.can_leave_out) == ("venues.csv", True, False)
    assert file.glance == PRICES_SHOWN


# ---- who may open them ----


class Phone:
    """A phone that holds a link from one of GAIA's messages, and nothing else."""

    def __init__(self, client: AsyncClient, user: str) -> None:
        self._client = client
        self.token = ask_link(user).url.partition("#")[2]

    async def get(self, task: str, file: str, more: str = "") -> tuple[int, bytes]:
        answer = await self._client.get(
            f"/api/v1/asks/link/{task}/files/{file}{more}",
            headers={"x-gaia-ask-link": self.token},
        )
        return answer.status_code, answer.content


@pytest.fixture
def signed_links(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SHARE_GRANT_SECRET", "a secret for these tests")
    monkeypatch.setattr(link_endpoint, "require_active_subscription", AsyncMock())


@pytest.mark.usefixtures("signed_links")
async def test_a_link_opens_the_files_of_its_own_asks_and_only_while_they_wait(
    desk: Desk, client: AsyncClient
) -> None:
    await desk.asks({"workspace_path": desk.file("offer.pdf", OFFER)})
    [file] = await desk.files()
    mine, theirs = Phone(client, ME), Phone(client, OTHER)

    assert await mine.get(desk.task, file.id) == (200, OFFER)
    status, pages = await mine.get(desk.task, file.id, "/pages?most=1")
    assert (status, pages.count(b"data:image/webp;base64,")) == (200, 1)

    # Somebody else's link, another task of mine, a file no ask carries, and no link at all.
    another_task = await desk.world.make(title="Another")
    assert (await theirs.get(desk.task, file.id))[0] == 404
    assert (await mine.get(another_task, file.id))[0] == 404
    assert (await mine.get(desk.task, f"{file.id}0"))[0] == 404
    mine.token = "made-up"
    assert (await mine.get(desk.task, file.id))[0] == 401

    # It is over with the answer, even while that can still be taken back.
    mine = Phone(client, ME)
    with analytics_context(worker_context(Trigger.INTERACTIVE)):
        yes = LinkAnswerRequest(answer=LinkAnswer.YES)
        await ask_cards.answer_card(ME, desk.task, yes, "UTC")
    assert (await mine.get(desk.task, file.id))[0] == 404
    await desk.gives_the_answer()
    assert (await mine.get(desk.task, file.id, "/pages"))[0] == 404


@pytest.mark.usefixtures("signed_links")
async def test_a_link_reaches_no_file_that_was_only_worked_on(
    desk: Desk, client: AsyncClient
) -> None:
    """Another file of the same mail's folder, and the file of a mail that was already sent."""
    first = await desk.asks({"workspace_path": desk.file("offer.pdf", OFFER)})
    [sent] = await desk.files()
    await desk.says_yes()
    await desk.asks({"workspace_path": desk.file("prices.csv", PRICES)})
    phone = Phone(client, ME)
    [waiting] = await desk.files()
    assert (await phone.get(desk.task, waiting.id))[0] == 200
    assert (await phone.get(desk.task, sent.id))[0] == 404
    swapped = waiting.id.replace(waiting.id.partition(".")[0], first)
    assert (await phone.get(desk.task, swapped))[0] == 404


@pytest.mark.usefixtures("signed_links")
async def test_a_result_shows_its_files_no_more_once_it_was_read(
    desk: Desk, client: AsyncClient
) -> None:
    await test_what_a_run_made_is_looked_at_with_its_result_until_it_was_read(desk)
    [file] = await desk.files()
    phone = Phone(client, ME)
    assert await phone.get(desk.task, file.id) == (200, PRICES)
    await writing.mark_read(ME, desk.task)
    assert (await phone.get(desk.task, file.id))[0] == 404


async def test_a_page_in_a_file_never_runs_on_our_own_address(
    desk: Desk, client: AsyncClient
) -> None:
    html = b"<script>alert(1)</script>"
    await desk.asks({"workspace_path": desk.file("page.html", html)})
    [file] = await desk.files()
    opened = AsyncMock(return_value=MagicMock(data=html, file=file))
    with patch("app.api.v1.endpoints.ask_files.open_file", opened):
        answer = await client.get(f"/api/v1/tasks/{desk.task}/ask/files/{file.id}")
    assert answer.headers["content-security-policy"] == "sandbox"
    assert answer.headers["content-disposition"] == "attachment"
    assert answer.headers["x-content-type-options"] == "nosniff"
