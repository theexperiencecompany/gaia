"""Answering many people who asked the same: one reply in the user's name, or one question to the user."""

from dataclasses import dataclass

from app.agents.prompts.inbox_desk_prompts import DESK_REJECTED, DESK_UNREADABLE
from app.agents.prompts.mail_sorting_prompts import SAME_ANSWER_PROMPT
from app.constants.mail_groups import (
    SAME_ANSWER_ASK,
    SAME_ANSWER_LABEL,
    SAME_ANSWER_SEND,
    SAME_QUESTION_READ,
)
from app.constants.tasks import RunCause
from app.db.repositories.sorted_mail import sorted_mail_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.sorted_mail_models import SameAnswer, SortedMailDocument
from app.models.task_ask_models import AskDraft, AskMail, AskReply, KeptAsk
from app.models.task_models import TaskAnswer
from app.models.user_instructions_models import GLOBAL_INSTRUCTIONS_SCOPE
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.hil.utils import untrusted_fence
from app.services.mail.email_verdict import user_profile
from app.services.tasks.jobs.mail_thread.asking import ask
from app.services.tasks.jobs.mail_thread.drafts import called
from app.services.tasks.jobs.names import JobName
from app.services.tasks.jobs.shape import Job, JobRun, Nothing, Writer
from app.services.tasks.same_questions import question_of
from app.services.user_instructions_service import get_all_instructions

_ATTEMPTS = 3
_NOBODY_WAITS = "Nobody waits for this answer any more"
_GOING_OUT = "The answer is on its way"


@dataclass(frozen=True, slots=True)
class QuestionFacts:
    """Who asked what, and what GAIA was told about it."""

    question: str
    #: One mail a person, the newest first.
    asked_by: list[SortedMailDocument]
    answers: tuple[str, ...]
    instructions: tuple[str, ...]
    about_user: str


async def gather(wake: JobRun) -> QuestionFacts | Nothing:
    """Read who still waits for the answer, and what the user said of it."""
    task = wake.task
    question = await question_of(task)
    if question is None:
        return Nothing(_NOBODY_WAITS, is_over=True)
    if await task_ask_repository.is_going_out(task.user_id, task.id):
        return Nothing(_GOING_OUT)
    mails = await sorted_mail_repository.asking(task.user_id, question)
    followed = {
        each.external_ref_id for each in await task_repository.followed_threads(task.user_id)
    }
    by_person: dict[str, SortedMailDocument] = {}
    for mail in mails:
        if mail.thread_id not in followed:
            by_person.setdefault(mail.from_address, mail)
    if not by_person:
        return Nothing(_NOBODY_WAITS, is_over=True)
    saved = await get_all_instructions(task.user_id)
    said = (
        tuple(TaskAnswer.model_validate(event.payload).note for event in wake.events)
        if wake.run.cause is RunCause.RESUME
        else ()
    )
    notes = saved.get(GLOBAL_INSTRUCTIONS_SCOPE)
    return QuestionFacts(
        question=question,
        asked_by=list(by_person.values()),
        answers=said,
        instructions=(notes,) if notes else (),
        about_user=await user_profile(task.user_id),
    )


async def decide(wake: JobRun, facts: QuestionFacts) -> SameAnswer:
    """Have the one reply written from what the user said and what GAIA knows of them."""
    fence = untrusted_fence()
    written = "\n".join(
        f"- {mail.from_name} · {mail.subject} · {mail.snippet}"
        for mail in facts.asked_by[:SAME_QUESTION_READ]
    )
    before = await task_ask_repository.get(wake.task.id, user_id=wake.task.user_id)
    parts = [
        f"THE USER\n{wake.user.name or 'Unnamed'} <{wake.user.email}>",
        f"What GAIA knows of them:\n{facts.about_user}" if facts.about_user else "",
        "THEIR INSTRUCTIONS\n" + "\n".join(facts.instructions) if facts.instructions else "",
        "THE USER TOLD YOU\n" + "\n".join(facts.answers) if facts.answers else "",
        f"THE REPLY YOU WROTE BEFORE\n{before.draft.body}"
        if before is not None and before.draft is not None
        else "",
        f"THE QUESTION: {len(facts.asked_by)} people asked {facts.question}",
        f"WHAT THEY WROTE\n{fence}\n{written}\n{fence}",
    ]

    async def _held(answer: SameAnswer) -> SameAnswer | Rejected[SameAnswer]:
        if answer.is_known == bool(answer.body.strip()):
            return answer
        problems = ["is_known is true exactly when body has the reply"]
        return Rejected(problems, DESK_REJECTED.format(problems=f"- {problems[0]}"))

    return await checked_structured_call(
        wake.task.user_id,
        SAME_ANSWER_PROMPT + "\n\n".join(part for part in parts if part),
        CheckedCall(
            area="same_question",
            name="answer",
            schema=SameAnswer,
            label=SAME_ANSWER_LABEL,
            attempts=_ATTEMPTS,
            check=_held,
            unreadable=lambda problems, reply: DESK_UNREADABLE.format(
                problems="; ".join(problems), reply=reply
            ),
            salvage=None,
        ),
    )


@unit_of_work
async def act(wake: JobRun, facts: QuestionFacts, decision: SameAnswer, _writer: Writer) -> str:
    """Keep the reply for the user to say yes to, or ask them what to tell everyone."""
    task, count = wake.task, len(facts.asked_by)
    happened = f"{count} people asked {facts.question}."
    newest = facts.asked_by[0]
    draft = _to_everyone(facts, decision) if decision.is_known else None
    if draft is None:
        await ask(task, f"{happened} {SAME_ANSWER_ASK}", is_told_now=False)
    await task_ask_repository.keep(
        KeptAsk(
            user_id=task.user_id,
            task_id=task.id,
            happened=happened,
            question=SAME_ANSWER_SEND if draft is not None else SAME_ANSWER_ASK,
            because=decision.because.strip() or None if draft is not None else None,
            mail=AskMail(
                from_name=newest.from_name,
                said=newest.snippet,
                body=newest.snippet,
                at=newest.received_at,
            ),
            draft=draft,
        )
    )
    return happened


def _to_everyone(facts: QuestionFacts, decision: SameAnswer) -> AskDraft:
    count = len(facts.asked_by)
    return AskDraft(
        to_name=f"{count} people",
        call_name=f"all {count}",
        to=[mail.from_address for mail in facts.asked_by],
        subject=decision.subject.strip(),
        body=decision.body.strip(),
        replies=[
            AskReply(
                name=mail.from_name,
                call_name=called(mail.from_name),
                address=mail.from_address,
                account_id=mail.account_id,
                thread_id=mail.thread_id,
                said=mail.snippet,
            )
            for mail in facts.asked_by
        ],
    )


SAME_QUESTION_JOB: Job[QuestionFacts, SameAnswer] = Job(
    name=JobName.SAME_QUESTION, gather=gather, decide=decide, act=act
)
